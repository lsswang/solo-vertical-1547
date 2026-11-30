"""离线抵押锚定币清偿台 —— 领域模型。

所有数量（债务、币、lot 单位数、面值）都是非负整数；估值用 Fraction，
避免浮点误差。lot 是抵押物的最小批号实体：实际交割按批号逐份取，
每份的单位数取 asset unit 与整包规格中的较大步长（见 engine）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Mapping


@dataclass(frozen=True)
class AssetSpec:
    """一种抵押品类型：面值单价（每单位多少币）与最小交付单位。"""

    name: str
    unit: int
    price: Fraction

    def __post_init__(self) -> None:
        if self.unit <= 0:
            raise ValueError(f"{self.name}: unit 必须为正整数")
        if self.price < 0:
            raise ValueError(f"{self.name}: 价格不能为负")


@dataclass(frozen=True)
class PriceBoard:
    """离散高度上更新的价格板。

    结算时使用 settlement_height 当时有效的一版（最后一个不高于该高度
    的更新）。某仓某资产可被停牌（halt_overrides），停牌价对该仓单独
    生效，不影响其他仓。
    """

    updates: Mapping[int, Mapping[str, Fraction]]
    halt_overrides: Mapping[str, Mapping[str, Fraction]] = field(default_factory=dict)

    def effective(self, height: int, asset: str, vault_id: str | None = None) -> Fraction:
        if vault_id is not None:
            halted = self.halt_overrides.get(vault_id, {})
            if asset in halted:
                return halted[asset]
        board: Mapping[str, Fraction] | None = None
        for h in sorted(self.updates):
            if h <= height:
                board = self.updates[h]
            else:
                break
        if board is None or asset not in board:
            raise KeyError(f"高度 {height} 没有 asset {asset} 的有效报价")
        return board[asset]


@dataclass
class LotState:
    """一个批号在仓内的余量与货架整包规格。

    package_size 为不可拆整包的单位数（packing.json 的 unbreakable）；
    未列入整包表的批号按 asset 最小单位交付。
    """

    lot_id: str
    asset: str
    quantity: int
    package_size: int  # 单位数；等于 asset unit 时等于没有整包约束
    splittable: bool = True

    def step(self, asset_unit: int) -> int:
        """实际一份的单位数：整包批号按整包，其余按最小交付单位。"""
        if not self.splittable:
            return max(self.package_size, asset_unit)
        return asset_unit


@dataclass
class Vault:
    """债仓：一笔实铸负债 + 若干不同种批号的抵押物。"""

    id: str
    debt: int
    lots: dict[str, LotState]

    def collateral_value(
        self,
        assets: Mapping[str, AssetSpec],
        board: PriceBoard,
        height: int,
    ) -> Fraction:
        total = Fraction(0)
        for lot in self.lots.values():
            price = board.effective(height, lot.asset, self.id)
            total += lot.quantity * price
        return total

    def ratio(
        self,
        assets: Mapping[str, AssetSpec],
        board: PriceBoard,
        height: int,
    ) -> Fraction:
        """抵押价值 / 债务；零债务仓排在最后（实际不会参与兑付）。"""
        if self.debt <= 0:
            return Fraction(10**30)
        return self.collateral_value(assets, board, height) / self.debt


@dataclass(frozen=True)
class Order:
    """收件席条件：客户最低可接受的实物组合。

    allowed 为空表示接受所有批号；min_value 为已实分配抵押物面值的下限，
    低于下限时客户可在销毁生效前拒收（整笔退回，不销任何账）。
    """

    holder: str
    allowed: frozenset[str]
    min_value: int
    whole_packages_only: bool = False

    def accepts_lot(self, lot_id: str) -> bool:
        return not self.allowed or lot_id in self.allowed


@dataclass(frozen=True)
class RedemptionRequest:
    """客户销毁练习币、请求实际赎回的申请。"""

    id: str
    coins: int
    order: Order | None = None


@dataclass(frozen=True)
class Delivery:
    """从某仓某批号实付出去的一份（或多份合并）抵押物。"""

    request_id: str
    vault_id: str
    lot_id: str
    asset: str
    units: int

@dataclass
class SettlementResult:
    """一次清偿窗的完整台账。"""

    height: int
    cap: int
    burned: int = 0
    # request_id -> 销毁（实际兑出面值）的币
    burned_by_request: dict[str, int] = field(default_factory=dict)
    # request_id -> 未兑出、退回原户的币
    refunded_by_request: dict[str, int] = field(default_factory=dict)
    deliveries: list[Delivery] = field(default_factory=list)
    # 仓号 -> 本期销掉的债务
    debt_repaid: dict[str, int] = field(default_factory=dict)
    # 仓号 -> 兑付后剩余债务
    debt_remaining: dict[str, int] = field(default_factory=dict)
    # 被客户拒收的申请（销毁未生效）
    rejected: list[str] = field(default_factory=list)
    # 已全清仓由仓主凭还债凭据取回的剩余批号
    owner_claims: dict[str, dict[str, int]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
