"""收件席：货架包装、装箱与提单（Bill of Lading）履约。

- 货架上有可拆包装（splittable，按 asset 最小单位拆零）与不可拆整包
  （unbreakable，整包取件、不足整包的余量是仓内尘额）。
- 客户凭实际分到的抵押物组合装箱；未实付的币退回原户，再由债仓人按
  还债凭据取回剩下的抵押（见 engine 的 owner_claims）。
- 提单按批号核对：面值相同但批号不同的一对材料不能互相替代。
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import AssetSpec, Delivery, LotState, Order


@dataclass(frozen=True)
class BillOfLading:
    """一份提单：要求某批号、某单位数（面值由该资产单价推出）。"""

    bl_id: str
    lot_id: str
    units: int

    def face_value(self, unit_price: dict[str, int]) -> int:
        return self.units * unit_price[self.lot_id]


@dataclass
class Shelf:
    """收件席货架：按批号登记可拆/整包与库存单位数。"""

    lots: dict[str, LotState]

    def take(self, lot_id: str, units: int) -> bool:
        lot = self.lots.get(lot_id)
        if lot is None or lot.quantity < units:
            return False
        lot.quantity -= units
        return True


def pack_basket(
    deliveries: list[Delivery],
    shelf: Shelf,
    order: Order | None,
    assets: dict[str, AssetSpec],
) -> dict[str, int]:
    """凭实际分到的抵押物组合装箱。

    返回 {lot_id: 装出单位数}。整包批号按整包核对库存，可拆批号按
    最小单位核对；许可批号之外的材料不装（引擎层面已不会分到）。
    """
    basket: dict[str, int] = {}
    for d in sorted(deliveries, key=lambda x: x.lot_id):
        if order is not None and not order.accepts_lot(d.lot_id):
            continue
        lot = shelf.lots[d.lot_id]
        step = lot.step(assets[d.asset].unit)
        if not lot.splittable:
            assert d.units % step == 0, "引擎对整包批号只按整包出件"
        if not shelf.take(d.lot_id, d.units):
            raise RuntimeError(f"货架 {d.lot_id} 库存不足以装出 {d.units}")
        basket[d.lot_id] = basket.get(d.lot_id, 0) + d.units
    return basket


def fulfill_bill(
    bill: BillOfLading,
    basket: dict[str, int],
    unit_price: dict[str, int],
) -> bool:
    """提单能否凭已装箱组合履约：批号必须完全一致、数量足够。

    面值相同但批号不同的一对材料不能履约对方的提单。
    """
    return basket.get(bill.lot_id, 0) >= bill.units


def fulfill_sequence(
    bills: list[BillOfLading],
    basket: dict[str, int],
) -> list[tuple[str, bool, dict[str, int]]]:
    """两份前后相接的提单：前单履约后从箱中扣件，再判后单。"""
    stock = dict(basket)
    out: list[tuple[str, bool, dict[str, int]]] = []
    for bill in bills:
        ok = stock.get(bill.lot_id, 0) >= bill.units
        if ok:
            stock[bill.lot_id] -= bill.units
        out.append((bill.bl_id, ok, dict(stock)))
    return out
