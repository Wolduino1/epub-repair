#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Structural and semantic validation for a repaired EPUB.

Built-in checks always run. EPUBCheck runs when a local installation is found
(or when --epubcheck PATH is given); it is never downloaded or uploaded.

Usage:
    python3 validate_epub.py fixed.epub
    python3 validate_epub.py fixed.epub --require-epub3
    python3 validate_epub.py fixed.epub --epubcheck /path/to/epubcheck
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from epub_lib import Analyzer, EpubBook, EpubError, Finding, declared_cover_item  # noqa: E402
from epubcheck_runner import format_summary, run_epubcheck  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="校验 EPUB 的结构与注释完整性。")
    parser.add_argument("epub", help="待校验的 .epub 文件")
    parser.add_argument("--json", dest="json_path", help="写出 JSON 结果")
    parser.add_argument("--verbose", action="store_true", help="列出全部问题")
    parser.add_argument(
        "--require-epub3",
        action="store_true",
        help="要求文件必须是 EPUB 3.x",
    )
    parser.add_argument(
        "--epubcheck",
        default="auto",
        help="auto（默认，探测本地）、off，或 epubcheck 可执行文件/jar 的路径",
    )
    args = parser.parse_args(argv)

    if not os.path.isfile(args.epub):
        print("FAIL：文件不存在：%s" % args.epub)
        return 2

    findings = []
    book = None
    stats = {}
    open_error = ""
    try:
        book = EpubBook(args.epub).open()
        analyzer = Analyzer(book)
        findings = analyzer.visible_findings("deep")
        stats = {
            "file": os.path.basename(args.epub),
            "epub_version": book.version or "unknown",
            "package": book.opf_path,
            "documents": len(book.docs),
            "noterefs": analyzer.counts["noterefs"],
            "footnotes": analyzer.counts["footnotes"],
            "private_notes": analyzer.counts["private_notes"],
            "endnote_links": analyzer.counts.get("endnote_links", 0),
            "endnote_paragraphs": analyzer.counts.get("endnote_paragraphs", 0),
            "note_icons": analyzer.counts.get("note_icons", 0),
            "inline_notes": analyzer.counts.get("inline_notes", 0),
            "ad_pages": analyzer.counts.get("ad_pages", 0),
            "cjk_spaces": analyzer.counts.get("cjk_spaces", 0),
            "pdf_artifacts": analyzer.counts.get("pdf_artifacts", 0),
            "cover_declared": declared_cover_item(book) is not None,
        }
        if args.require_epub3 and not (book.version or "").startswith("3"):
            findings.append(
                Finding(
                    code="VALIDATE-EPUB3",
                    severity="error",
                    message="要求 EPUB 3.x，但文件版本是 %s。" % (book.version or "unknown"),
                    repair="epub3",
                )
            )
    except EpubError as exc:
        open_error = str(exc)

    errors = [f for f in findings if f.severity == "error"]
    warnings = [f for f in findings if f.severity == "warning"]

    print("# EPUB 校验：%s" % os.path.basename(args.epub))
    print("")
    if open_error:
        print("**FAIL**：%s" % open_error)
    else:
        print("- 版本：EPUB %s" % stats.get("epub_version"))
        print("- 包路径：`%s`" % stats.get("package"))
        print(
            "- 文档：%s；noteref：%s；footnote：%s；私有注释残留：%s"
            % (
                stats.get("documents"),
                stats.get("noterefs"),
                stats.get("footnotes"),
                stats.get("private_notes"),
            )
        )
        print(
            "- 内置检查：%d error / %d warning"
            % (len(errors), len(warnings))
        )
        if stats.get("cjk_spaces"):
            print("- 中文词间多余空格：%s 处" % stats.get("cjk_spaces"))
        if stats.get("pdf_artifacts"):
            print("- 其他 PDF 转换痕迹：%s 处" % stats.get("pdf_artifacts"))
        if not stats.get("cover_declared"):
            print("- 封面：缺少封面元数据")

    if findings:
        print("")
        print("## 内置检查问题")
        shown = findings if args.verbose else (
            errors + [f for f in warnings if f.code != "NOTE-ORPHAN"]
        )
        if not shown:
            print("")
            print("- 未发现 error/warning（仅有 info）。")
        for finding in shown:
            location = ""
            if finding.files:
                location = " (%s)" % ", ".join(finding.files[:3])
            print(
                "- [%s] `%s` ×%d：%s%s"
                % (
                    finding.severity,
                    finding.code,
                    finding.count,
                    finding.message,
                    location,
                )
            )
        if not args.verbose and len(shown) < len(findings):
            print("- …另有 %d 条 info，用 --verbose 查看。" % (len(findings) - len(shown)))

    epubcheck_result = run_epubcheck(args.epub, args.epubcheck)
    print("")
    print("## EPUBCheck")
    print("")
    print(format_summary(epubcheck_result, limit=50 if args.verbose else 10))
    if not epubcheck_result.get("available") and not epubcheck_result.get("skipped"):
        print("")
        print(
            "提示：运行 `scripts/setup_epubcheck.py --check` 查看本机"
            "（macOS/Windows/Linux）的 EPUBCheck 安装建议。"
        )

    epubcheck_failed = False
    if epubcheck_result.get("available"):
        counts = epubcheck_result.get("counts") or {}
        epubcheck_failed = bool(counts.get("ERROR", 0) + counts.get("FATAL", 0))

    passed = not open_error and not errors and not epubcheck_failed
    print("")
    print("## 结果")
    print("")
    if passed:
        if epubcheck_result.get("available"):
            print("**PASS**：内置语义检查通过，EPUBCheck 无错误。")
        else:
            print("**PASS**：内置语义检查通过；EPUBCheck 未运行（见上）。")
    else:
        reasons = []
        if open_error:
            reasons.append("文件无法打开")
        if errors:
            reasons.append("%d 个内置 error" % len(errors))
        if epubcheck_failed:
            reasons.append("EPUBCheck 报告 error")
        print("**FAIL**：%s。" % "；".join(reasons))

    if args.json_path:
        payload = {
            "passed": passed,
            "stats": stats,
            "findings": [f.to_dict() for f in findings],
            "epubcheck": epubcheck_result,
            "open_error": open_error,
        }
        with open(args.json_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        print("JSON：%s" % args.json_path)

    if book is not None:
        book.close()
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
