#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only EPUB triage report.

Usage:
    python3 diagnose_epub.py book.epub
    python3 diagnose_epub.py book.epub --profile footnote
    python3 diagnose_epub.py book.epub --deep --json report.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from epub_lib import Analyzer, EpubBook, EpubError, Report  # noqa: E402


PROFILES = ["auto", "open", "footnote", "encoding", "toc", "layout", "deep"]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="只读检查 EPUB，按症状输出精简报告。"
    )
    parser.add_argument("epub", help="输入 .epub 文件")
    parser.add_argument(
        "--profile",
        choices=PROFILES,
        default="auto",
        help="按症状选择检查剖面（默认 auto）",
    )
    parser.add_argument(
        "--deep", action="store_true", help="等价于 --profile deep"
    )
    parser.add_argument("--json", dest="json_path", help="写出 JSON 报告")
    parser.add_argument("--md", dest="md_path", help="写出 Markdown 报告")
    parser.add_argument("--verbose", action="store_true", help="展开全部文件与证据")
    args = parser.parse_args(argv)

    if not os.path.isfile(args.epub):
        print("错误：文件不存在：%s" % args.epub, file=sys.stderr)
        return 2

    profile = "deep" if args.deep else args.profile
    try:
        with EpubBook(args.epub) as book:
            analyzer = Analyzer(book)
            chosen = analyzer.choose_profile(profile)
            findings = analyzer.visible_findings(chosen)
            report = Report(book, analyzer, findings, chosen, profile)
            markdown = report.to_markdown(verbose=args.verbose)
            print(markdown)

            if args.json_path:
                with open(args.json_path, "w", encoding="utf-8") as fh:
                    json.dump(report.to_dict(), fh, ensure_ascii=False, indent=2)
                print("JSON：%s" % args.json_path)
            if args.md_path:
                with open(args.md_path, "w", encoding="utf-8") as fh:
                    fh.write(markdown)
                print("Markdown：%s" % args.md_path)
            return 0
    except EpubError as exc:
        print("# EPUB 体检报告：%s\n" % os.path.basename(args.epub))
        print("**无法打开这个 EPUB。**")
        print("")
        print("- 原因：%s" % exc)
        print("- 建议：先确认文件是否完整、是否受 DRM 保护；如需要，用 EPUBCheck 做规范检查。")
        if args.json_path:
            with open(args.json_path, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "stats": {"file": os.path.basename(args.epub)},
                        "findings": [
                            {
                                "code": "PKG-ZIP",
                                "severity": "error",
                                "message": str(exc),
                                "count": 1,
                                "files": [],
                                "repair": "",
                                "evidence": "",
                            }
                        ],
                    },
                    fh,
                    ensure_ascii=False,
                    indent=2,
                )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
