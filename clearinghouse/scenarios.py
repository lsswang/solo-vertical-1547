"""叙述中各条变体的场景构造与台账打印。"""

from __future__ import annotations

import copy
from fractions import Fraction

from .dock import BillOfLading, Shelf, fulfill_sequence, pack_basket
from .engine import ranked_vaults, settle
from .loader import fresh_world
from .model import Order, PriceBoard, RedemptionRequest

FIXTURES = "fixtures"


def _rerank(world, height: int) -> list[tuple[str, object]]:
    return [(v.id, v.ratio(world["assets"], world["board"], height)) for v in
            ranked_vaults(world["vaults"], world["assets"], world["board"], height)]


def print_result(title: str, world, result, pre_rank: list[str] | None = None) -> None:
    print(f"\n=== {title} ===")
    for note in result.notes:
        print("  " + note)
    if pre_rank is not None:
        print("  兑付前仓排序:", pre_rank)
    print("  各申请销毁:", dict(result.burned_by_request))
    print("  各申请退回:", {k: v for k, v in result.refunded_by_request.items() if v})
    print("  实付件:", [(d.request_id, d.vault_id, d.lot_id, d.units)
                       for d in result.deliveries])
    print("  仓销账:", dict(result.debt_repaid))
    print("  仓余债:", dict(result.debt_remaining))
    if result.rejected:
        print("  拒收申请:", result.rejected)
    if result.owner_claims:
        print("  仓主取回:", result.owner_claims)


def scenario_baseline():
    world = fresh_world(FIXTURES)
    pre = [v.id for v in ranked_vaults(world["vaults"], world["assets"], world["board"], 0)]
    result = settle(world["vaults"], world["assets"], world["board"],
                    world["requests"], height=0, cap=world["cap"], mode="custody")
    print_result("基线 · 托管制（申请高度 0 冻结批号）", world, result, pre)
    return world, result


def scenario_custody_no_double_promise():
    """封给甲客户的批件，不能因下一笔估价变好再许给乙。"""
    world = fresh_world(FIXTURES)
    amber_only = Order("R2", frozenset({"amber-A"}), min_value=0)
    reqs = [
        RedemptionRequest("K", 9, world["orders"]["K"]),
        RedemptionRequest("R2", 9, amber_only),
    ]
    pre = [v.id for v in ranked_vaults(world["vaults"], world["assets"], world["board"], 0)]
    result = settle(world["vaults"], world["assets"], world["board"],
                    reqs, height=0, cap=30, mode="custody")
    print_result("托管制 · 批号封出后不得重复许诺", world, result, pre)
    return world, result


def scenario_custody_cross_height():
    """托管跨高度：K 在高度 0 封件，高度 100 估价变好，R2 拿不到已封批件。"""
    world = fresh_world(FIXTURES)
    world["board"] = PriceBoard(updates={
        0: {"amber": Fraction(3), "jade": Fraction(2)},
        100: {"amber": Fraction(4), "jade": Fraction(2)},
    })
    # 第一窗口（高度 0）：K 的申请按 0 价冻结 amber-A
    r1 = settle(world["vaults"], world["assets"], world["board"],
                [world["requests"][0]], height=0, cap=15, mode="custody")
    # 第二窗口前，仓内补入新的同批号库存与债务空间；K 封走的 3 单位不回架
    world["vaults"][0].lots["amber-A"].quantity += 3
    world["vaults"][0].debt += 12
    r2_order = Order("R2", frozenset({"amber-A"}), min_value=0)
    r2 = settle(world["vaults"], world["assets"], world["board"],
                [RedemptionRequest("R2", 12, r2_order)], height=100, cap=15,
                mode="custody")
    print("\n=== 托管制 · 跨高度估价变好 ===")
    print("  第一窗口 K 封件:", [(d.lot_id, d.units) for d in r1.deliveries])
    print("  高度 100 amber 单价:", world["board"].effective(100, "amber", "a"),
          "；K 封走的 3 单位不在货架，R2 只能取新补的 3 单位")
    print("  第二窗口 R2 实付:", [(d.lot_id, d.units) for d in r2.deliveries],
          "退回:", r2.refunded_by_request)
    return r1, r2


def scenario_queue_reprice():
    """排队制：锁币等窗关，按截止高度有效价实际重排。"""
    world = fresh_world(FIXTURES)
    # 高度 100：amber 3 -> 4，jade 不变；ratio 排序随之翻转
    world["board"] = PriceBoard(updates={
        0: {"amber": Fraction(3), "jade": Fraction(2)},
        100: {"amber": Fraction(4), "jade": Fraction(2)},
    })
    print("  申请高度排序:", _rerank(fresh_world(FIXTURES), 0))
    pre = [v.id for v in ranked_vaults(world["vaults"], world["assets"], world["board"], 100)]
    result = settle(world["vaults"], world["assets"], world["board"],
                    world["requests"], height=100, cap=world["cap"], mode="queue")
    print_result("排队制 · 截止高度 100 重排（amber 涨到 4）", world, result, pre)
    return world, result


def scenario_halt_single_vault():
    """仅改变一仓的停牌价：只对 a 仓把 amber 停牌在 6。"""
    world = fresh_world(FIXTURES)
    world["board"] = PriceBoard(
        updates={0: {"amber": Fraction(3), "jade": Fraction(2)}},
        halt_overrides={"a": {"amber": Fraction(6)}},
    )
    pre = [v.id for v in ranked_vaults(world["vaults"], world["assets"], world["board"], 0)]
    result = settle(world["vaults"], world["assets"], world["board"],
                    world["requests"], height=0, cap=world["cap"], mode="custody")
    print_result("停牌变体 · 仅 a 仓 amber 停牌价 6", world, result, pre)
    return world, result


def scenario_whole_package_only():
    """仅改变收件人的整包要求：amber-B 改为可拆，W 改收整包。"""
    world = fresh_world(FIXTURES)
    lot = world["vaults"][1].lots["amber-B"]  # b 仓
    lot.splittable = True                      # 货架可拆包装
    orders = copy.deepcopy(world["orders"])
    orders["W"] = Order("W", frozenset({"amber-B", "jade-A"}),
                        min_value=3, whole_packages_only=True)
    reqs = [
        RedemptionRequest("K", 9, orders["K"]),
        RedemptionRequest("W", 6, orders["W"]),
    ]
    pre = [v.id for v in ranked_vaults(world["vaults"], world["assets"], world["board"], 0)]
    result = settle(world["vaults"], world["assets"], world["board"],
                    reqs, height=0, cap=world["cap"], mode="custody")
    print_result("整包变体 · W 只收不可拆整包（amber-B 已可拆）", world, result, pre)
    return world, result


def scenario_cap_blocks():
    """窗口上限收紧到 12：末单整笔付不出。"""
    world = fresh_world(FIXTURES)
    pre = [v.id for v in ranked_vaults(world["vaults"], world["assets"], world["board"], 0)]
    result = settle(world["vaults"], world["assets"], world["board"],
                    world["requests"], height=0, cap=12, mode="custody")
    print_result("上限变体 · cap=12", world, result, pre)
    return world, result


def scenario_dust():
    """小笔申请：任何整份都超过应还额，尘额留仓、币全退。"""
    world = fresh_world(FIXTURES)
    reqs = [RedemptionRequest("Z", 1, Order("Z", frozenset(), min_value=0))]
    pre = [v.id for v in ranked_vaults(world["vaults"], world["assets"], world["board"], 0)]
    result = settle(world["vaults"], world["assets"], world["board"],
                    reqs, height=0, cap=15, mode="custody")
    print_result("尘额变体 · 1 币申请", world, result, pre)
    return world, result


def scenario_owner_reclaim():
    """足额仓全清后，仓主凭还债凭据取回剩余抵押。"""
    world = fresh_world(FIXTURES)
    reqs = [RedemptionRequest("K", 20, Order("K", frozenset({"amber-A"}), 0))]
    pre = [v.id for v in ranked_vaults(world["vaults"], world["assets"], world["board"], 0)]
    result = settle(world["vaults"], world["assets"], world["board"],
                    reqs, height=0, cap=30, mode="custody")
    print_result("全清取件 · K 只收 amber-A、申请 20 币", world, result, pre)
    return world, result


def scenario_bills_of_lading():
    """面值相同批号不同的一对材料，看哪张提单可履约；前后两单相接。"""
    world, result = scenario_baseline()
    k_items = [d for d in result.deliveries if d.request_id == "K"]
    # 收件席货架按 K 实分到的抵押物组合上架（非仓内兑付后余量）
    shelf_lots = {}
    for d in k_items:
        ref = _lot_of(world, d.vault_id, d.lot_id)
        shelf_lots[d.lot_id] = type(ref)(d.lot_id, ref.asset, d.units,
                                         ref.package_size, ref.splittable)
    shelf = Shelf(lots=shelf_lots)
    basket = pack_basket(k_items, shelf, world["orders"]["K"], world["assets"])
    print("\n=== 提单 · K 的装箱 ===")
    print("  装箱:", basket)

    unit_price = {"amber-A": 3, "amber-B": 3}
    # 同面值（2 单位 amber = 6）不同批号的一对提单
    bl_same_lot = BillOfLading("BL-1 要 amber-A×2", "amber-A", 2)
    bl_other_lot = BillOfLading("BL-2 要 amber-B×2", "amber-B", 2)
    from .dock import fulfill_bill
    print("  BL-1 可履约:", fulfill_bill(bl_same_lot, basket, unit_price),
          "（面值", bl_same_lot.face_value(unit_price), "）")
    print("  BL-2 可履约:", fulfill_bill(bl_other_lot, basket, unit_price),
          "（面值", bl_other_lot.face_value(unit_price), "批号不对不能替代）")

    # 前后相接的两张提单：前单扣件后后单库存不足
    seq = [
        BillOfLading("BL-3 先提 amber-A×2", "amber-A", 2),
        BillOfLading("BL-4 再提 amber-A×2", "amber-A", 2),
    ]
    for bl_id, ok, stock in fulfill_sequence(seq, basket):
        print(f"  {bl_id}: {'履约' if ok else '库存不足拒收'}，余箱 {stock}")
    return basket


def _lot_of(world, vault_id: str, lot_id: str):
    for v in world["vaults"]:
        if v.id == vault_id:
            return v.lots[lot_id]
    raise KeyError(lot_id)


def main() -> None:
    scenario_baseline()
    scenario_custody_no_double_promise()
    scenario_custody_cross_height()
    scenario_queue_reprice()
    scenario_halt_single_vault()
    scenario_whole_package_only()
    scenario_cap_blocks()
    scenario_dust()
    scenario_owner_reclaim()
    scenario_bills_of_lading()


if __name__ == "__main__":
    main()
