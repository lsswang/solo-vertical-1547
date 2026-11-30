"""夹具装载：把 book.json / packing.json 构造成清偿台对象。

每个场景都从夹具深拷贝一份，避免互相污染仓内余量。
"""

from __future__ import annotations

import copy
import json
from fractions import Fraction
from pathlib import Path

from .model import (
    AssetSpec,
    LotState,
    Order,
    PriceBoard,
    RedemptionRequest,
    Vault,
)


def load_book(path: str | Path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))

    assets: dict[str, AssetSpec] = {}
    initial_prices: dict[str, Fraction] = {}
    for name, spec in data["assets"].items():
        price = Fraction(spec["price"])
        assets[name] = AssetSpec(name, unit=spec["unit"], price=price)
        initial_prices[name] = price

    board = PriceBoard(updates={0: initial_prices})
    lot_types: dict[str, str] = data["lot_types"]

    return data, assets, board, lot_types


def build_vaults(data: dict, lot_types: dict[str, str],
                 unbreakable: dict[str, int]) -> list[Vault]:
    vaults: list[Vault] = []
    for v in data["vaults"]:
        lots: dict[str, LotState] = {}
        for lot_id, qty in v["lots"].items():
            pkg = unbreakable.get(lot_id)
            if pkg is None:
                # 未列入整包表：可拆，按 asset 最小单位交付
                asset = lot_types[lot_id]
                pkg = 1  # 占位，engine 取 step 时 splittable 走 asset unit
                splittable = True
            else:
                splittable = False
            lots[lot_id] = LotState(
                lot_id=lot_id,
                asset=lot_types[lot_id],
                quantity=qty,
                package_size=pkg,
                splittable=splittable,
            )
        vaults.append(Vault(id=v["id"], debt=v["debt"], lots=lots))
    return vaults


def build_requests(data: dict, orders: dict[str, Order]) -> list[RedemptionRequest]:
    out: list[RedemptionRequest] = []
    for r in data["request"]:
        out.append(
            RedemptionRequest(
                id=r["id"],
                coins=r["coins"],
                order=orders.get(r["id"]),
            )
        )
    return out


def load_packing(path: str | Path) -> tuple[dict[str, int], dict[str, Order]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    unbreakable: dict[str, int] = data["unbreakable"]
    orders: dict[str, Order] = {}
    for o in data["orders"]:
        orders[o["holder"]] = Order(
            holder=o["holder"],
            allowed=frozenset(o["allowed"]),
            min_value=o["min_value"],
        )
    return unbreakable, orders


def fresh_world(fixtures_dir: str | Path):
    """每次调用返回一套全新的 (vaults, assets, board, requests, cap, ...)。"""
    fixtures_dir = Path(fixtures_dir)
    data, assets, board, lot_types = load_book(fixtures_dir / "vaults" / "book.json")
    unbreakable, orders = load_packing(fixtures_dir / "dock" / "packing.json")
    vaults = build_vaults(copy.deepcopy(data), lot_types, unbreakable)
    requests = build_requests(copy.deepcopy(data), orders)
    return {
        "vaults": vaults,
        "assets": assets,
        "board": board,
        "requests": requests,
        "orders": orders,
        "cap": data["cap_per_window"],
        "lot_types": lot_types,
        "unbreakable": unbreakable,
    }
