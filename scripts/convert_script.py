#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Convert an EPUB between Simplified and Traditional Chinese.

This is an optional companion to repair_epub.py. The core repair skill stays
stdlib-only; this script needs OpenCC:

    pip install opencc-python-reimplemented
    # or, without changing the environment:
    uv run --with opencc-python-reimplemented python convert_script.py ...

Unlike an EbookLib/BeautifulSoup round-trip, this script keeps tags, attributes,
ids, hrefs, CSS, and file names untouched. It converts only visible text nodes,
OPF metadata text, NCX labels, and the html/package language tags.

Usage:
    python3 convert_script.py book.epub --to s2t
    python3 convert_script.py book.epub --to t2s -o book-simplified.epub
    python3 convert_script.py book.epub --to s2tw --dry-run
"""

from __future__ import annotations

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from epub_lib import Analyzer, EpubBook, EpubError  # noqa: E402
from repair_epub import update_encoding_decls, write_epub  # noqa: E402

CONFIGS = [
    "s2t",
    "t2s",
    "s2tw",
    "s2twp",
    "tw2s",
    "tw2sp",
    "s2hk",
    "hk2s",
    "t2tw",
    "t2hk",
]

TRADITIONAL = {"s2t", "s2tw", "s2twp", "s2hk", "t2tw", "t2hk"}
TW = {"s2tw", "s2twp", "t2tw"}
HK = {"s2hk", "t2hk"}

TAG_SPLIT_RE = re.compile(r"(<!--.*?-->|<[^>]+>)", re.S)
TAG_NAME_RE = re.compile(r"<\s*(/?)\s*([A-Za-z][A-Za-z0-9:-]*)")
SKIP_TAGS = {"script", "style"}
CODE_TAGS = {"code", "pre"}

DC_TEXT_TAGS = (
    "title",
    "creator",
    "contributor",
    "description",
    "subject",
    "publisher",
)


def target_language(mode: str) -> str:
    if mode in TW:
        return "zh-TW"
    if mode in HK:
        return "zh-HK"
    if mode in TRADITIONAL:
        return "zh-Hant"
    return "zh-Hans"


def default_output(input_path: str, mode: str) -> str:
    stem, ext = os.path.splitext(input_path)
    label = "繁体版" if mode in TRADITIONAL else "简体版"
    return "%s（%s）%s" % (stem, label, ext)


def _set_html_lang(tag: str, language: str) -> str:
    tag = re.sub(
        r"\s+(?:xml:)?lang\s*=\s*(?:\"[^\"]*\"|'[^']*')",
        "",
        tag,
        flags=re.I,
    )
    if tag.rstrip().endswith("/>"):
        return (
            tag.rstrip()[:-2].rstrip()
            + ' lang="%s" xml:lang="%s"/>' % (language, language)
        )
    return (
        tag.rstrip()[:-1].rstrip()
        + ' lang="%s" xml:lang="%s">' % (language, language)
    )


def convert_html_text(
    markup: str, converter, language: str, include_code: bool = False
) -> str:
    """Convert text nodes only; tags, attributes, ids, and hrefs stay as-is."""
    parts = TAG_SPLIT_RE.split(markup)
    out = []
    skip_depth = 0
    skip_tags = set(SKIP_TAGS)
    if not include_code:
        skip_tags |= CODE_TAGS

    for part in parts:
        if not part:
            continue
        if part.startswith("<!--"):
            out.append(part)
            continue
        if part.startswith("<"):
            match = TAG_NAME_RE.match(part)
            if match:
                closing = bool(match.group(1))
                name = match.group(2).lower()
                if name in skip_tags:
                    if closing:
                        skip_depth = max(0, skip_depth - 1)
                    elif not part.rstrip().endswith("/>"):
                        skip_depth += 1
                if name == "html" and not closing:
                    part = _set_html_lang(part, language)
            out.append(part)
            continue
        if skip_depth:
            out.append(part)
        else:
            out.append(converter.convert(part))
    return "".join(out)


def convert_opf(text: str, converter, language: str) -> str:
    for tag in DC_TEXT_TAGS:
        text = re.sub(
            r"(<dc:%s\b[^>]*>)(.*?)(</dc:%s\s*>)" % (tag, tag),
            lambda m: m.group(1) + converter.convert(m.group(2)) + m.group(3),
            text,
            flags=re.S | re.I,
        )
    # EPUB3 refinement metadata: <meta ...>text</meta>, not self-closing meta.
    text = re.sub(
        r"(<meta\b[^>]*>)(.*?)(</meta\s*>)",
        lambda m: m.group(1) + converter.convert(m.group(2)) + m.group(3),
        text,
        flags=re.S | re.I,
    )
    if re.search(r"<dc:language\b", text, re.I):
        text = re.sub(
            r"(<dc:language\b[^>]*>).*?(</dc:language\s*>)",
            lambda m: m.group(1) + language + m.group(2),
            text,
            count=1,
            flags=re.S | re.I,
        )
    else:
        text = re.sub(
            r"</metadata>",
            "<dc:language>%s</dc:language></metadata>" % language,
            text,
            count=1,
            flags=re.I,
        )
    text = re.sub(
        r"(<package\b[^>]*\bxml:lang\s*=\s*[\"'])[^\"']*([\"'])",
        r"\g<1>%s\2" % language,
        text,
        count=1,
        flags=re.I,
    )
    return text


def convert_ncx(text: str, converter, language: str) -> str:
    text = re.sub(
        r"(<text\b[^>]*>)(.*?)(</text\s*>)",
        lambda m: m.group(1) + converter.convert(m.group(2)) + m.group(3),
        text,
        flags=re.S | re.I,
    )
    text = re.sub(
        r"(<ncx\b[^>]*\bxml:lang\s*=\s*[\"'])[^\"']*([\"'])",
        r"\g<1>%s\2" % language,
        text,
        count=1,
        flags=re.I,
    )
    return text


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="EPUB 简繁转换（只转换可见文本，保留标签/链接/id）。"
    )
    parser.add_argument("epub", help="输入 .epub 文件（只读）")
    parser.add_argument(
        "--to",
        required=True,
        choices=CONFIGS,
        help="OpenCC 配置：s2t/t2s，以及 s2tw/tw2s/s2hk/hk2s 等",
    )
    parser.add_argument("-o", "--output", help="输出文件")
    parser.add_argument("--dry-run", action="store_true", help="只转换并报告，不写文件")
    parser.add_argument("--force", action="store_true", help="允许覆盖输出文件")
    parser.add_argument(
        "--include-code",
        action="store_true",
        help="同时转换 <code>/<pre> 里的文本（默认跳过）",
    )
    args = parser.parse_args(argv)

    if not os.path.isfile(args.epub):
        print("错误：文件不存在：%s" % args.epub, file=sys.stderr)
        return 2

    try:
        import opencc  # type: ignore
    except ImportError:
        print(
            "错误：需要 OpenCC。\n"
            "  pip install opencc-python-reimplemented\n"
            "或临时运行：\n"
            "  uv run --with opencc-python-reimplemented python convert_script.py ...",
            file=sys.stderr,
        )
        return 2

    try:
        converter = opencc.OpenCC(args.to)
    except Exception as exc:  # noqa: BLE001 - opencc raises varied errors
        print("错误：无法加载 OpenCC 配置 %r：%s" % (args.to, exc), file=sys.stderr)
        return 2

    output_path = os.path.abspath(
        args.output or default_output(args.epub, args.to)
    )
    input_path = os.path.abspath(args.epub)
    if output_path == input_path:
        print("错误：输出路径不能与输入相同。", file=sys.stderr)
        return 2
    if os.path.exists(output_path) and not args.force:
        print(
            "错误：输出文件已存在：%s\n使用 --force 覆盖，或用 -o 指定其他路径。"
            % output_path,
            file=sys.stderr,
        )
        return 2

    language = target_language(args.to)
    try:
        with EpubBook(input_path) as book:
            if book.encryption:
                print(
                    "错误：检测到 META-INF/encryption.xml，文件可能受 DRM 保护。\n"
                    "本技能不会破解 DRM，已停止。",
                    file=sys.stderr,
                )
                return 2

            before_errors = sum(
                1
                for finding in Analyzer(book).issues.values()
                if finding.severity == "error"
            )
            changed_docs = 0
            changed_other = 0

            for doc in book.ordered_docs():
                new_text = convert_html_text(
                    doc.text, converter, language, args.include_code
                )
                if new_text != doc.text:
                    book.write_text(doc.rel, update_encoding_decls(new_text))
                    changed_docs += 1

            new_opf = convert_opf(book.opf_text, converter, language)
            if new_opf != book.opf_text:
                book.write_text(book.opf_path, update_encoding_decls(new_opf))
                book._parse_opf()
                changed_other += 1

            for item in book.manifest_by_type("application/x-dtbncx+xml"):
                resolved = book.resolve(
                    book.opf_path, str(item.get("href") or "")
                )
                if not resolved or not book.exists(resolved[0]):
                    continue
                text = book.read_text(resolved[0])
                new_text = convert_ncx(text, converter, language)
                if new_text != text:
                    book.write_text(
                        resolved[0], update_encoding_decls(new_text)
                    )
                    changed_other += 1

            for item in book.manifest:
                href = str(item.get("href") or "")
                media_type = str(item.get("media_type") or "")
                if media_type not in ("text/plain",) and not href.lower().endswith(
                    ".txt"
                ):
                    continue
                resolved = book.resolve(book.opf_path, href)
                if not resolved or not book.exists(resolved[0]):
                    continue
                text = book.read_text(resolved[0])
                new_text = converter.convert(text)
                if new_text != text:
                    book.write_text(resolved[0], new_text)
                    changed_other += 1

            print("# EPUB 简繁转换：%s" % os.path.basename(input_path))
            print("")
            print("- 模式：%s（目标语言 %s）" % (args.to, language))
            print("- 内容文档：%d 个改动" % changed_docs)
            print("- 其他文件：%d 个改动" % changed_other)

            if args.dry_run:
                print("")
                print("--dry-run：未写出文件。")
                return 0

            write_epub(book, output_path)
            print("")
            print("- 输出：%s" % output_path)
            print("- 大小：%s" % _human_size(os.path.getsize(output_path)))

        # Re-open the result for a structural check.
        with EpubBook(output_path) as result:
            analyzer = Analyzer(result)
            after_errors = sum(
                1
                for finding in analyzer.issues.values()
                if finding.severity == "error"
            )
            print(
                "- 校验：%d error（转换前 %d）"
                % (after_errors, before_errors)
            )
        return 1 if after_errors > before_errors else 0
    except EpubError as exc:
        print("错误：%s" % exc, file=sys.stderr)
        return 2


def _human_size(num: int) -> str:
    if num >= 1024 * 1024:
        return "%.1f MB" % (num / 1024 / 1024)
    if num >= 1024:
        return "%.0f KB" % (num / 1024)
    return "%d B" % num


if __name__ == "__main__":
    raise SystemExit(main())
