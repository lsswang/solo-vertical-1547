"""命令行入口：python -m clearinghouse [场景 ...]

不带参数时跑全部演示；可指定一个或多个场景名：
  baseline custody double_promise cross_height queue halt package cap dust reclaim bl
"""

from __future__ import annotations

import sys

from . import scenarios

SCENARIOS = {
    "baseline": scenarios.scenario_baseline,
    "custody": scenarios.scenario_custody_no_double_promise,
    "double_promise": scenarios.scenario_custody_no_double_promise,
    "cross_height": scenarios.scenario_custody_cross_height,
    "queue": scenarios.scenario_queue_reprice,
    "halt": scenarios.scenario_halt_single_vault,
    "package": scenarios.scenario_whole_package_only,
    "cap": scenarios.scenario_cap_blocks,
    "dust": scenarios.scenario_dust,
    "reclaim": scenarios.scenario_owner_reclaim,
    "bl": scenarios.scenario_bills_of_lading,
}


def main(argv: list[str]) -> int:
    names = argv[1:]
    if not names:
        scenarios.main()
        return 0
    for name in names:
        fn = SCENARIOS.get(name)
        if fn is None:
            print(f"未知场景 {name}；可选: {', '.join(SCENARIOS)}")
            return 2
        fn()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
