"""清偿引擎：按 抵押价值/债务 排序、仓内按 lot ID 顺序试付。

规则（fixtures/README.md + 题面）：
- 抵押价格在离散高度更新，合同用结算高度有效的一版；停牌价按仓单独覆盖。
- 仓按 ratio = 抵押价值/债务 升序处理，同分按仓号（字典序）。
- 每仓先按 lot ID 顺序，试付不超过“当前应还额（= 窗口余量、仓债务、
  申请剩余三者的最小值）”的最大整份；一个 lot 凑不出就转下一个 lot，
  整仓凑不出就转下一仓。
- 抵押物按最小交付单位（或不可拆整包）取件，取整留下的尘额留在仓内；
  未兑出的币退回申请客户。
- 客户可依已公布接收条件在销毁生效前拒收：面值低于 min_value 的整笔
  退回、该申请不销任何账。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

from .model import (
    AssetSpec,
    Delivery,
    LotState,
    Order,
    PriceBoard,
    RedemptionRequest,
    SettlementResult,
    Vault,
)


def max_packages(lot: LotState, spec: AssetSpec, headroom_value: int) -> int:
    """该 lot 在不超过 headroom_value 面值时最多能取几份。"""
    step = lot.step(spec.unit)
    if lot.quantity < step:
        return 0  # 不足一个交付单位 -> 尘额留在仓内
    package_value = step * spec.price
    if package_value <= 0 or package_value > headroom_value:
        return 0
    # 整包规格不是最小单位整数倍时，按份数取整（夹具中均为整数倍）
    n_by_value = int(headroom_value // package_value)
    n_by_stock = lot.quantity // step
    return min(n_by_value, n_by_stock)


def ranked_vaults(
    vaults: list[Vault],
    assets: Mapping[str, AssetSpec],
    board: PriceBoard,
    height: int,
) -> list[Vault]:
    return sorted(vaults, key=lambda v: (v.ratio(assets, board, height), v.id))


@dataclass
class _Tentative:
    """一笔申请在确认前的临时动作，拒收时可整体回滚。"""

    deliveries: list[Delivery] = field(default_factory=list)
    burned: int = 0
    vault_debt: dict[str, int] = field(default_factory=dict)
    lot_moves: list[tuple[LotState, int]] = field(default_factory=list)  # (lot, 扣减量)
    vault_moves: list[tuple[Vault, int]] = field(default_factory=list)   # (仓, 销账额)

    def rollback(self) -> None:
        for lot, taken in self.lot_moves:
            lot.quantity += taken
        for vault, paid in self.vault_moves:
            vault.debt += paid


def settle(
    vaults: list[Vault],
    assets: Mapping[str, AssetSpec],
    board: PriceBoard,
    requests: list[RedemptionRequest],
    *,
    height: int,
    cap: int,
    mode: str = "custody",
) -> SettlementResult:
    """清偿一个窗口。

    mode:
      custody 托管制 —— 申请高度即冻结批号，估价即本函数所用 height；
                        封出的批号不会再许给后一个客户。
      queue   排队制 —— 锁币等清算窗关闭，按截止高度的有效价/停牌价
                        实际重排，末单未烧掉的锁币从池中领回。
    两路共用同一套逐仓逐 lot 试付逻辑，区别只在调用方传入的 height
    （托管=申请高度，排队=截止高度）与价格板版本。
    """
    if mode not in ("custody", "queue"):
        raise ValueError("mode 只能是 custody 或 queue")

    result = SettlementResult(height=height, cap=cap)
    window_left = cap
    # 托管制的批号占用在申请之间持续生效：lot.quantity 已被扣减，
    # 后一笔申请天然看不到已封给前一客户的批件（不会重复许诺）。

    for req in requests:
        tent = _Tentative()
        coins_left = req.coins
        order: Order | None = req.order

        for vault in ranked_vaults(vaults, assets, board, height):
            if coins_left <= 0 or window_left <= 0:
                break
            if vault.debt <= 0:
                continue
            # 仓内按 lot ID 顺序试付
            for lot_id in sorted(vault.lots):
                lot = vault.lots[lot_id]
                if lot.quantity <= 0:
                    continue
                if order is not None and not order.accepts_lot(lot_id):
                    continue  # 不在客户许可批号内，转下一个 lot
                if order is not None and order.whole_packages_only and lot.splittable:
                    continue  # 整包要求：不收可拆包装
                spec = assets[lot.asset]
                price = board.effective(height, lot.asset, vault.id)
                if price != spec.price:
                    # 停牌/换版价：以有效价现场构造一份同单位规格
                    spec = AssetSpec(spec.name, spec.unit, price)

                while coins_left > 0 and window_left > 0 and vault.debt > 0:
                    headroom = min(coins_left, window_left, vault.debt)
                    n = max_packages(lot, spec, headroom)
                    if n <= 0:
                        break  # 该 lot 凑不出不超应还额的整份 -> 下一个 lot
                    step = lot.step(spec.unit)
                    units = n * step
                    value = units * spec.price
                    assert int(value) == value, "夹具面值均为整数；非整数面值需另行取整"
                    value = int(value)

                    lot.quantity -= units
                    vault.debt -= value
                    coins_left -= value
                    window_left -= value
                    tent.burned += value
                    tent.vault_debt[vault.id] = tent.vault_debt.get(vault.id, 0) + value
                    tent.lot_moves.append((lot, units))
                    tent.vault_moves.append((vault, value))
                    tent.deliveries.append(
                        Delivery(req.id, vault.id, lot_id, lot.asset, units)
                    )

        # 客户接收席：销毁生效前检查最低实物组合
        delivered_face = 0
        for d in tent.deliveries:
            p = board.effective(height, d.asset, d.vault_id)
            delivered_face += int(d.units * p)
        if order is not None and delivered_face < order.min_value:
            tent.rollback()
            window_left += tent.burned
            result.rejected.append(req.id)
            result.refunded_by_request[req.id] = req.coins
            result.notes.append(
                f"{req.id} 拒收：实分配面值 {delivered_face} < 最低 {order.min_value}，"
                f"{req.coins} 币整笔退回，不销账"
            )
            continue

        # 确认销毁
        for d in tent.deliveries:
            result.deliveries.append(d)
        result.burned += tent.burned
        result.burned_by_request[req.id] = tent.burned
        refund = req.coins - tent.burned
        result.refunded_by_request[req.id] = refund
        for vid, paid in tent.vault_debt.items():
            result.debt_repaid[vid] = result.debt_repaid.get(vid, 0) + paid
        if refund:
            result.notes.append(
                f"{req.id} 末单部分执行：销毁 {tent.burned}，退回 {refund} 币"
                + ("（排队池未烧锁币领回）" if mode == "queue" else "")
            )

    # 兑付后台账
    for vault in vaults:
        result.debt_remaining[vault.id] = vault.debt

    # 全清仓：仓主凭还债凭据取回剩下的抵押（未实付部分）
    for vault in vaults:
        if vault.debt == 0:
            leftovers = {lid: lot.quantity for lid, lot in vault.lots.items() if lot.quantity > 0}
            if leftovers:
                result.owner_claims[vault.id] = leftovers
                result.notes.append(
                    f"仓 {vault.id} 债务全清，仓主取回余值: {leftovers}"
                )

    result.notes.insert(0, f"模式={mode} 结算高度={height} 窗口上限={cap}")
    return result
