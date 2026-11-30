# 离线抵押锚定币清偿台

纯标准库（Python 3.11+）的离线清偿沙盘，回答“兑付窗口只够接下一篮资产时，
哪些债仓可以真正销账”。币与物品均为练习资产，无外部依赖、无网络。

## 领域规则落地

| 题面要素 | 实现位置 |
| --- | --- |
| 离散高度更新的价格板，结算用当时有效一版 | `model.PriceBoard.effective`（取最后一个 ≤ 结算高度的更新） |
| 仅对某仓生效的停牌价 | `PriceBoard.halt_overrides[仓号][资产]` |
| 仓按 抵押价值/债务 排序，同分按仓号 | `engine.ranked_vaults`，估值全程 `Fraction` |
| 仓内按 lot ID 顺序，试付不超应还额的最大整份，凑不出转下一个 lot/仓 | `engine.settle` + `max_packages` |
| 最小交付单位 / 不可拆整包 / 仓内尘额 | `model.LotState.step`、`packing.json#unbreakable` |
| 窗口可兑上限、部分还债、末单部分执行 | `settle(cap=...)`，headroom = min(申请余量, 窗口余量, 仓债务) |
| 未兑出的币退回原户 | `SettlementResult.refunded_by_request` |
| 客户销毁生效前按最低实物组合拒收，整笔回滚不销账 | `Order.min_value` + `_Tentative.rollback`（lot 余量与仓债务都回滚） |
| 托管制：先封批号再销毁，封出不重复许诺 | `mode="custody"`，批号扣减跨申请持续生效 |
| 排队制：锁币等窗关，按截止价重排，未烧锁币领回 | `mode="queue"`，同一引擎换截止高度的价格板 |
| 全清仓仓主凭还债凭据取回剩余抵押 | `SettlementResult.owner_claims` |
| 可拆包装 / 整包要求 / 两份相接提单 | `dock.Shelf`、`Order.whole_packages_only`、`fulfill_bill/fulfill_sequence` |

### 关键不变量（`tests/test_clearinghouse.py::ConservationTests`）

- 销毁面值 = 实付抵押物面值 = 各仓销账额之和，且不超过窗口上限；
- 每笔申请：销毁 + 退回 = 原锁币；
- 拒收申请：零交付、零销毁，仓内 lot 余量与债务原样。

## 夹具基线（`fixtures/`）

- amber 单价 3、最小单位 1；jade 单价 2、最小单位 2；窗口上限 15。
- 仓 a：债 12，amber-A×4 + jade-A×2，价值 16，ratio = 4/3；
  仓 b：债 10，amber-B×2 + jade-B×4，价值 14，ratio = 7/5。**a 先处理**。
- 整包规格：jade-A/jade-B 各 2 单位/包，amber-A 1 单位/包，amber-B 2 单位/包。
- 基线结果：K 销毁 9 取 a 仓 amber-A×3；W 销毁 6 取 b 仓 amber-B×2（整包）。
  两仓均部分还债：a 余债 3、b 余债 4，窗口恰好打满。

## 叙述变体（`python -m clearinghouse [场景]`，无参数跑全部）

| 场景 | 查的是哪笔债 |
| --- | --- |
| `baseline` | 托管制基线：a 销 9、b 销 6 |
| `double_promise` | K 封走 amber-A×3 后，R2 只拿到剩余 1 份，a 全清 12、b 不动 |
| `cross_height` | 高度 100 amber 涨到 4，K 在高度 0 封的 3 单位不回架、不许给 R2 |
| `queue` | 截止价重排（b 反超在前）：b 销 8、a 销 4，K/W 各退 1/2 锁币 |
| `halt` | 仅 a 仓 amber 停牌在 6：a 的 amber 件付不出，改由 b 销 8、a 仅 jade 销 4 |
| `package` | W 改收整包且 amber-B 变可拆：W 整笔拒收，b 一分未销（余债 10） |
| `cap` | 上限 12：K 销 9 后窗口余量不足，W 拒收全退 |
| `dust` | 1 币申请：最小整份都超过应还额，零销账全退，尘额留仓 |
| `reclaim` | a 全清后仓主凭凭据取回 jade-A×2 |
| `bl` | 同面值 6 的 amber-A / amber-B 提单：批号对不上不可替代；相接两单前单提走后后单拒收 |

## 测试

```bash
python3 -m unittest discover -s tests -v   # 20 个用例
```

## 模块

- `model.py`：AssetSpec / PriceBoard / LotState / Vault / Order / SettlementResult
- `engine.py`：排序、逐仓逐 lot 试付、拒收回滚、托管/排队两路
- `dock.py`：货架、装箱、提单履约
- `loader.py`：夹具装载（每场景深拷贝一套新世界）
- `scenarios.py` / `cli.py`：叙述变体演示与命令行
