"""清偿台规则测试：每个断言对应题面一条约束或一个叙述变体。"""

from __future__ import annotations

import unittest
from fractions import Fraction

from clearinghouse.dock import (
    BillOfLading,
    Shelf,
    fulfill_bill,
    fulfill_sequence,
    pack_basket,
)
from clearinghouse.engine import max_packages, ranked_vaults, settle
from clearinghouse.loader import fresh_world
from clearinghouse.model import (
    AssetSpec,
    LotState,
    Order,
    PriceBoard,
    RedemptionRequest,
    Vault,
)


def deliveries_of(result, request_id):
    return [(d.vault_id, d.lot_id, d.units) for d in result.deliveries
            if d.request_id == request_id]


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.world = fresh_world("fixtures")
        self.w = self.world

    def test_ratio_ranking_and_tiebreak(self):
        # a: 16/12 = 4/3 ≈ 1.333；b: 14/10 = 1.4 -> a 在前
        order = ranked_vaults(self.w["vaults"], self.w["assets"],
                              self.w["board"], 0)
        self.assertEqual([v.id for v in order], ["a", "b"])

    def test_tie_ratio_breaks_by_vault_id(self):
        # 两个同 ratio 仓（各 4 单位 amber、债 12，价值/债 = 12/12=1）
        va = Vault("z", 12, {"x": LotState("x", "amber", 4, 1, True)})
        vb = Vault("a", 12, {"y": LotState("y", "amber", 4, 1, True)})
        ranked = ranked_vaults([va, vb], self.w["assets"], self.w["board"], 0)
        self.assertEqual([v.id for v in ranked], ["a", "z"])  # 同分按仓号

    def test_baseline_custody_full_redemption(self):
        r = settle(self.w["vaults"], self.w["assets"], self.w["board"],
                   self.w["requests"], height=0, cap=self.w["cap"], mode="custody")
        # K: a 仓 amber-A 最大整份 3（9/3），W: b 仓 amber-B 整包 2
        self.assertEqual(deliveries_of(r, "K"), [("a", "amber-A", 3)])
        self.assertEqual(deliveries_of(r, "W"), [("b", "amber-B", 2)])
        self.assertEqual(r.burned_by_request, {"K": 9, "W": 6})
        self.assertEqual(r.refunded_by_request, {"K": 0, "W": 0})
        self.assertEqual(r.rejected, [])
        self.assertEqual(r.debt_repaid, {"a": 9, "b": 6})
        self.assertEqual(r.debt_remaining, {"a": 3, "b": 4})
        self.assertEqual(r.burned, 15)  # 恰好打满窗口上限

    def test_lot_id_order_within_vault(self):
        # a 仓 lot 序：amber-A < jade-A；K 许可只含 amber-A 与 jade-B，
        # 即使允许 jade-A，也应先吃 lot ID 更小的 amber-A
        world = fresh_world("fixtures")
        world["requests"][0] = RedemptionRequest(
            "K", 9, Order("K", frozenset(["amber-A", "jade-A"]), 0))
        r = settle(world["vaults"], world["assets"], world["board"],
                   world["requests"], height=0, cap=15, mode="custody")
        self.assertEqual(deliveries_of(r, "K"), [("a", "amber-A", 3)])

    def test_package_size_and_dust_left_in_vault(self):
        # jade unit=2，jade-A 整包 2 单位=4 面值；3 应还额下取 0 包，余量留仓
        lot = LotState("jade-A", "jade", 2, 2, False)
        spec = self.w["assets"]["jade"]
        self.assertEqual(max_packages(lot, spec, 3), 0)
        self.assertEqual(max_packages(lot, spec, 4), 1)
        self.assertEqual(max_packages(lot, spec, 9), 1)  # 库存 2 单位只够 1 包
        # 不足最小单位的尘额
        dust = LotState("amber-A", "amber", 0, 1, True)
        self.assertEqual(max_packages(dust, self.w["assets"]["amber"], 99), 0)


class CustodyTests(unittest.TestCase):
    def test_frozen_lot_not_repromised_same_window(self):
        world = fresh_world("fixtures")
        reqs = [
            RedemptionRequest("K", 9, world["orders"]["K"]),
            RedemptionRequest("R2", 9, Order("R2", frozenset({"amber-A"}), 0)),
        ]
        r = settle(world["vaults"], world["assets"], world["board"],
                   reqs, height=0, cap=30, mode="custody")
        # K 封走 3，amber-A 只剩 1 -> R2 只能拿 1 份（3 面值），退 6
        self.assertEqual(deliveries_of(r, "R2"), [("a", "amber-A", 1)])
        self.assertEqual(r.refunded_by_request["R2"], 6)
        self.assertEqual(world["vaults"][0].lots["amber-A"].quantity, 0)

    def test_frozen_lot_survives_price_improvement(self):
        world = fresh_world("fixtures")
        world["board"] = PriceBoard(updates={
            0: {"amber": Fraction(3), "jade": Fraction(2)},
            100: {"amber": Fraction(4), "jade": Fraction(2)},
        })
        r1 = settle(world["vaults"], world["assets"], world["board"],
                    [world["requests"][0]], height=0, cap=15, mode="custody")
        self.assertEqual(deliveries_of(r1, "K"), [("a", "amber-A", 3)])
        # 第二窗口给 a 仓补一笔同批号库存与债务空间，模拟新窗口入金，
        # 但 K 封走的 3 单位不会回到货架
        world["vaults"][0].lots["amber-A"].quantity += 3
        world["vaults"][0].debt += 12
        r2 = settle(world["vaults"], world["assets"], world["board"],
                    [RedemptionRequest("R2", 12,
                     Order("R2", frozenset({"amber-A"}), 0))],
                    height=100, cap=15, mode="custody")
        # 估价变好（amber=4），R2 只能拿到新补的 3 单位；K 封走的 3 单位不可重许
        self.assertEqual(deliveries_of(r2, "R2"), [("a", "amber-A", 3)])
        self.assertEqual(r2.burned_by_request["R2"], 12)
        self.assertEqual(r2.refunded_by_request["R2"], 0)
        self.assertEqual(world["vaults"][0].lots["amber-A"].quantity, 1)  # 原余 1 + 新 3 - 3


class QueueTests(unittest.TestCase):
    def _reprice_world(self):
        world = fresh_world("fixtures")
        world["board"] = PriceBoard(updates={
            0: {"amber": Fraction(3), "jade": Fraction(2)},
            100: {"amber": Fraction(4), "jade": Fraction(2)},
        })
        return world

    def test_rerank_at_close_height(self):
        world = self._reprice_world()
        # 高度 100：a=20/12=5/3≈1.667，b=16/10=1.6 -> b 排前
        self.assertEqual(
            [v.id for v in ranked_vaults(world["vaults"], world["assets"],
                                         world["board"], 100)],
            ["b", "a"],
        )

    def test_queue_partial_execution_and_refund(self):
        world = self._reprice_world()
        r = settle(world["vaults"], world["assets"], world["board"],
                   world["requests"], height=100, cap=15, mode="queue")
        # K 先吃 b 仓 jade-B 两包=8，退 1；W 吃 a 仓 jade-A 一包=4，退 2
        self.assertEqual(deliveries_of(r, "K"), [("b", "jade-B", 4)])
        self.assertEqual(deliveries_of(r, "W"), [("a", "jade-A", 2)])
        self.assertEqual(r.refunded_by_request, {"K": 1, "W": 2})
        self.assertEqual(r.debt_repaid, {"b": 8, "a": 4})
        # 未烧掉的锁币从排队池领回：销毁+退回=原锁币
        self.assertEqual(r.burned_by_request["K"] + r.refunded_by_request["K"], 9)
        self.assertEqual(r.burned_by_request["W"] + r.refunded_by_request["W"], 6)

    def test_price_board_uses_last_effective_update(self):
        board = PriceBoard(updates={
            0: {"amber": Fraction(3)},
            50: {"amber": Fraction(9)},
        })
        self.assertEqual(board.effective(10, "amber"), Fraction(3))
        self.assertEqual(board.effective(50, "amber"), Fraction(9))
        self.assertEqual(board.effective(999, "amber"), Fraction(9))


class HaltTests(unittest.TestCase):
    def test_halt_overrides_single_vault_only(self):
        world = fresh_world("fixtures")
        world["board"] = PriceBoard(
            updates={0: {"amber": Fraction(3), "jade": Fraction(2)}},
            halt_overrides={"a": {"amber": Fraction(6)}},
        )
        # a 的 amber 按 6 计：a 价值 6*4+4=28，ratio=28/12=7/3；b 仍 1.4 -> b 前
        self.assertEqual(
            [v.id for v in ranked_vaults(world["vaults"], world["assets"],
                                         world["board"], 0)],
            ["b", "a"],
        )
        r = settle(world["vaults"], world["assets"], world["board"],
                   world["requests"], height=0, cap=15, mode="custody")
        # b 仓 jade-B 4 面值给 K（退 1）；a 仓 jade-A 4 面值给 W（退 2）
        self.assertEqual(deliveries_of(r, "K"), [("b", "jade-B", 4)])
        self.assertEqual(deliveries_of(r, "W"), [("a", "jade-A", 2)])
        self.assertEqual(r.debt_repaid, {"b": 8, "a": 4})
        # b 仓的 amber 不受 a 停牌影响，单价仍 3
        self.assertEqual(world["board"].effective(0, "amber", "b"), Fraction(3))
        self.assertEqual(world["board"].effective(0, "amber", "a"), Fraction(6))


class OrderAndCapTests(unittest.TestCase):
    def test_whole_package_only_rejection(self):
        world = fresh_world("fixtures")
        world["vaults"][1].lots["amber-B"].splittable = True
        orders = {
            "K": world["orders"]["K"],
            "W": Order("W", frozenset({"amber-B", "jade-A"}), 3,
                       whole_packages_only=True),
        }
        reqs = [RedemptionRequest("K", 9, orders["K"]),
                RedemptionRequest("W", 6, orders["W"])]
        r = settle(world["vaults"], world["assets"], world["board"],
                   reqs, height=0, cap=15, mode="custody")
        self.assertEqual(r.rejected, ["W"])
        self.assertEqual(r.refunded_by_request["W"], 6)
        self.assertNotIn("W", r.burned_by_request)
        self.assertEqual(r.debt_remaining, {"a": 3, "b": 10})  # b 一分未销

    def test_min_value_rejection_rolls_back_everything(self):
        world = fresh_world("fixtures")
        # 把 K 的最低面值抬到不可能满足
        reqs = [RedemptionRequest("K", 9,
                Order("K", frozenset(["amber-A", "jade-B"]), 100))]
        r = settle(world["vaults"], world["assets"], world["board"],
                   reqs, height=0, cap=15, mode="custody")
        self.assertEqual(r.rejected, ["K"])
        self.assertEqual(r.deliveries, [])
        self.assertEqual(r.burned, 0)
        # 回滚后仓内余量与债务原样
        self.assertEqual(world["vaults"][0].lots["amber-A"].quantity, 4)
        self.assertEqual(world["vaults"][0].debt, 12)

    def test_cap_blocks_last_order(self):
        world = fresh_world("fixtures")
        r = settle(world["vaults"], world["assets"], world["board"],
                   world["requests"], height=0, cap=12, mode="custody")
        self.assertEqual(r.burned, 9)
        self.assertIn("W", r.rejected)
        self.assertEqual(r.refunded_by_request["W"], 6)
        self.assertEqual(r.debt_remaining, {"a": 3, "b": 10})

    def test_tiny_order_pays_nothing_refunds_all(self):
        world = fresh_world("fixtures")
        reqs = [RedemptionRequest("Z", 1, Order("Z", frozenset(), 0))]
        r = settle(world["vaults"], world["assets"], world["board"],
                   reqs, height=0, cap=15, mode="custody")
        self.assertEqual(r.deliveries, [])
        self.assertEqual(r.refunded_by_request["Z"], 1)
        self.assertEqual(r.debt_remaining, {"a": 12, "b": 10})


class OwnerClaimTests(unittest.TestCase):
    def test_full_repay_vault_owner_claims_remaining_collateral(self):
        world = fresh_world("fixtures")
        reqs = [RedemptionRequest("K", 20,
                Order("K", frozenset({"amber-A"}), 0))]
        r = settle(world["vaults"], world["assets"], world["board"],
                   reqs, height=0, cap=30, mode="custody")
        self.assertEqual(r.debt_remaining["a"], 0)
        self.assertEqual(r.owner_claims["a"], {"jade-A": 2})
        self.assertEqual(r.refunded_by_request["K"], 8)
        # b 仓未全清，无可取回项
        self.assertNotIn("b", r.owner_claims)


class BillOfLadingTests(unittest.TestCase):
    def test_same_face_different_lot_not_substitutable(self):
        basket = {"amber-A": 3}
        price = {"amber-A": 3, "amber-B": 3}
        bl_a = BillOfLading("BL-A", "amber-A", 2)
        bl_b = BillOfLading("BL-B", "amber-B", 2)
        self.assertEqual(bl_a.face_value(price), bl_b.face_value(price))  # 同面值 6
        self.assertTrue(fulfill_bill(bl_a, basket, price))
        self.assertFalse(fulfill_bill(bl_b, basket, price))

    def test_two_consecutive_bills_deduct_in_sequence(self):
        basket = {"amber-A": 3}
        seq = [BillOfLading("BL-1", "amber-A", 2),
               BillOfLading("BL-2", "amber-A", 2)]
        outcomes = fulfill_sequence(seq, basket)
        self.assertTrue(outcomes[0][1])
        self.assertFalse(outcomes[1][1])  # 前单提走 2 后只剩 1
        self.assertEqual(outcomes[1][2], {"amber-A": 1})

    def test_pack_basket_uses_actual_deliveries(self):
        world = fresh_world("fixtures")
        r = settle(world["vaults"], world["assets"], world["board"],
                   world["requests"], height=0, cap=15, mode="custody")
        k_items = [d for d in r.deliveries if d.request_id == "K"]
        shelf = Shelf(lots={
            d.lot_id: LotState(d.lot_id, d.asset, d.units,
                               world["unbreakable"].get(d.lot_id, 1),
                               d.lot_id not in world["unbreakable"])
            for d in k_items
        })
        basket = pack_basket(k_items, shelf, world["orders"]["K"],
                             world["assets"])
        self.assertEqual(basket, {"amber-A": 3})


class ConservationTests(unittest.TestCase):
    def test_burn_equals_delivered_value_and_debt_repaid(self):
        world = fresh_world("fixtures")
        r = settle(world["vaults"], world["assets"], world["board"],
                   world["requests"], height=0, cap=15, mode="custody")
        delivered_value = sum(
            d.units * world["assets"][d.asset].price for d in r.deliveries)
        self.assertEqual(delivered_value, r.burned)
        self.assertEqual(sum(r.debt_repaid.values()), r.burned)
        self.assertLessEqual(r.burned, r.cap)
        # 每申请：销毁 + 退回 = 原申请币
        for req in world["requests"]:
            self.assertEqual(
                r.burned_by_request.get(req.id, 0)
                + r.refunded_by_request.get(req.id, 0),
                req.coins,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
