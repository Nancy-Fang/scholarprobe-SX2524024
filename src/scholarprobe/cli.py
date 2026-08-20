"""命令行入口 —— 供打包产物做冒烟测试用。

CI 在打出 wheel 之后会装到干净环境里跑一次 `scholarprobe --selftest`，
以验证"打包产物真的能用"。只跑单元测试是发现不了打包问题的
（比如漏了 package_data、包目录写错），这一步是刻意加的。
"""

from __future__ import annotations

import argparse
import json
import sys

from . import __student_id__, __student_name__, __version__
from .errors import ScholarProbeError
from .parsing import reconstruct_abstract
from .query import build_filter, normalize_work_id


def _selftest() -> int:
    """不联网的自检：验证纯函数在已安装状态下可正常工作。"""
    checks = [
        ("normalize_work_id", normalize_work_id("w2741809807"), "W2741809807"),
        ("build_filter", build_filter(publication_year=2021, is_oa=True),
         "is_oa:true,publication_year:2021"),
        ("reconstruct_abstract", reconstruct_abstract({"Hello": [0], "world": [1]}),
         "Hello world"),
        ("reconstruct_abstract_none", reconstruct_abstract(None), None),
    ]
    failed = 0
    for name, actual, expected in checks:
        ok = actual == expected
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {actual!r}")
        if not ok:
            print(f"         期望 {expected!r}")
            failed += 1
    print(f"\n自检结果: {len(checks) - failed}/{len(checks)} 通过")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="scholarprobe",
        description=f"ScholarProbe {__version__} | 学号 {__student_id__} 姓名 {__student_name__}",
    )
    parser.add_argument("--version", action="version",
                        version=f"scholarprobe {__version__} ({__student_id__} {__student_name__})")
    parser.add_argument("--selftest", action="store_true",
                        help="运行离线自检（CI 中用于验证打包产物可用）")
    parser.add_argument("--search", metavar="TERM", help="联网检索文献")
    parser.add_argument("--per-page", type=int, default=5)
    parser.add_argument("--mailto", default=None, help="进入 polite pool 的联系邮箱")
    args = parser.parse_args(argv)

    print(f"ScholarProbe {__version__} | 学号 {__student_id__} | 姓名 {__student_name__}")

    if args.selftest:
        return _selftest()

    if args.search:
        from .client import OpenAlexClient
        client = OpenAlexClient(mailto=args.mailto)
        try:
            page = client.search_works(
                search=args.search, per_page=args.per_page,
                select=["id", "display_name", "publication_year", "cited_by_count"],
            )
        except ScholarProbeError as exc:
            print(f"检索失败: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
        print(json.dumps({
            "total_count": page["total_count"],
            "latency_ms": client.last_latency_ms,
            "titles": page["titles"],
        }, ensure_ascii=False, indent=2))
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
