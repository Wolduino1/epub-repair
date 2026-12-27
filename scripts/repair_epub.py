#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Conservative, targeted EPUB repair.

Default behaviour:
  * the source file is never modified;
  * only high-confidence fixes run (private footnotes, EPUB3 semantics, dead
    tooltip CSS, obviously wrong titles, encoding/entity/case repairs);
  * the output is `<name>（修复版）.epub` next to the input unless -o is given;
  * an existing output is never overwritten without --force.

Usage:
    python3 repair_epub.py book.epub
    python3 repair_epub.py book.epub -o fixed.epub --fix safe
    python3 repair_epub.py book.epub --fix footnotes,epub3,css --dry-run
"""

from __future__ import annotations

import argparse
import html.entities
import os
import posixpath
import re
import sys
import uuid
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import epub_lib as L  # noqa: E402

ALL_FIXES = [
    "footnotes",
    "endnotes",
    "note-icons",
    "epub3",
    "nav",
    "css",
    "titles",
    "language",
    "entities",
    "encoding",
    "resources",
    "metadata",
    "cover",
    "packaging",
    "cjk-spaces",
    "pdf-artifacts",
    "split",
]
SAFE_FIXES = [
    "footnotes",
    "endnotes",
    "note-icons",
    "epub3",
    "nav",
    "css",
    "titles",
    "language",
    "entities",
    "encoding",
    "resources",
    "packaging",
]

FOOTNOTE_CSS = """
/* epub-repair: footnotes */
.noteref {
  text-decoration: none;
  color: #1a4f8a;
  font-size: 0.75em;
  line-height: 0;
  vertical-align: super;
  padding: 0 0.1em;
}
.noteref sup {
  font-size: 1em;
  line-height: 0;
  vertical-align: super;
}
.footnotes {
  display: block;
  margin: 2em 0 1em;
}
.fn-sep {
  display: block;
  width: 32%;
  border: 0;
  border-top: 1px solid #b5b5b5;
  margin: 0 0 1em 0;
}
.fn-title {
  display: block;
  font-size: 1.05em;
  font-weight: bold;
  text-align: left;
  text-indent: 0;
  margin: 0 0 0.9em 0;
}
.footnote {
  display: block;
  font-size: 0.85em;
  line-height: 1.55;
  text-align: justify;
  text-indent: -1.8em;
  padding-left: 1.8em;
  margin: 0 0 0.7em 0;
  overflow-wrap: break-word;
  word-wrap: break-word;
}
.footnote p {
  text-indent: 0;
  margin: 0;
  font-size: 1em;
}
.fn-num {
  text-decoration: none;
  color: #1a4f8a;
  font-weight: bold;
  margin-right: 0.6em;
}
"""

# Keep assets/footnote.css as the canonical copy when the skill is installed.
_ASSET_CSS = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "assets", "footnote.css"
)
if os.path.exists(_ASSET_CSS):
    with open(_ASSET_CSS, "r", encoding="utf-8") as _fh:
        FOOTNOTE_CSS = _fh.read()


# --- small utilities ---------------------------------------------------------


def log_add(log, message: str) -> None:
    log.append(message)


def rel_href(base_rel: str, target_rel: str, fragment: str = "") -> str:
    base_dir = posixpath.dirname(base_rel) or "."
    rel = posixpath.relpath(target_rel, base_dir)
    if rel == ".":
        rel = posixpath.basename(target_rel)
    if fragment:
        rel += "#" + fragment
    return rel


def rel_href_from_dir(base_dir: str, target_rel: str, fragment: str = "") -> str:
    rel = posixpath.relpath(target_rel, base_dir or ".")
    if fragment:
        rel += "#" + fragment
    return rel


def replace_attr_value(text: str, old: str, new: str):
    pattern = re.compile(
        r"((?:xlink:)?(?:href|src)\s*=\s*)([\"'])%s\2" % re.escape(old), re.I
    )
    return pattern.subn(lambda m: m.group(1) + m.group(2) + new + m.group(2), text, count=1)


def first_language(book: L.EpubBook) -> str:
    languages = (book.metadata or {}).get("languages") or []
    for value in languages:
        if value:
            return str(value)
    return ""


def detect_book_script(book: L.EpubBook) -> str:
    totals = {"cjk": 0, "kana": 0, "hangul": 0, "latin": 0}
    for doc in book.docs.values():
        stats = L.script_stats(L.strip_tags(doc.text))
        for key in totals:
            totals[key] += stats[key]
    if totals["kana"] >= 20 and totals["kana"] > totals["cjk"] * 0.15:
        return "ja"
    if totals["hangul"] >= 20:
        return "ko"
    cjk_latin = totals["cjk"] + totals["latin"]
    if cjk_latin and totals["cjk"] / cjk_latin >= 0.15:
        return "zh"
    return ""


def first_heading(text: str) -> str:
    m = re.search(r"<h[12]\b[^>]*>(.*?)</h[12]\s*>", text, re.S | re.I)
    return L.strip_tags(m.group(1)) if m else ""


def update_encoding_decls(text: str) -> str:
    text = re.sub(
        r"(<\?xml[^>]*\bencoding\s*=\s*[\"'])[^\"']+([\"'])",
        r"\1utf-8\2",
        text,
        count=1,
        flags=re.I,
    )
    text = re.sub(
        r"(<meta[^>]*\bcharset\s*=\s*[\"']?)[A-Za-z0-9._-]+",
        r"\1utf-8",
        text,
        count=1,
        flags=re.I,
    )
    text = re.sub(
        r"(<meta[^>]*\bcontent\s*=\s*[\"'][^\"']*?\bcharset\s*=\s*)[A-Za-z0-9._-]+",
        r"\1utf-8",
        text,
        count=1,
        flags=re.I,
    )
    return text


def replace_named_entities(text: str):
    count = [0]

    def repl(match):
        name = match.group(1)
        if name in ("amp", "lt", "gt", "quot", "apos"):
            return match.group(0)
        char = html.entities.html5.get(name + ";")
        if char is None:
            return match.group(0)
        count[0] += 1
        return "".join("&#%d;" % ord(ch) for ch in char)

    return re.sub(r"&([A-Za-z][A-Za-z0-9]+);", repl, text), count[0]


def set_html_lang(text: str, language: str) -> str:
    match = L.HTML_TAG_RE.search(text)
    if not match:
        return text
    attrs = match.group(1)
    attrs = re.sub(
        r"\s+(?:xml:)?lang\s*=\s*(?:\"[^\"]*\"|'[^']*')", "", attrs, flags=re.I
    )
    attrs += ' lang="%s" xml:lang="%s"' % (
        L.escape_attr(language),
        L.escape_attr(language),
    )
    return text[: match.start()] + "<html" + attrs + ">" + text[match.end() :]


# --- encoding / entities / resources ----------------------------------------


def fix_encoding(book: L.EpubBook, log) -> int:
    changed = []
    for rel, doc in list(book.docs.items()):
        encoding = doc.encoding.lower().replace("_", "-")
        if encoding in ("utf-8", "utf8", "ascii", "us-ascii"):
            continue
        if encoding == "utf-8-replace":
            log_add(log, "[encoding] 跳过 %s：无法可靠解码" % rel)
            continue
        book.write_text(rel, update_encoding_decls(doc.text))
        changed.append((rel, doc.encoding))
    for rel, encoding in changed:
        log_add(log, "[encoding] %s：%s → UTF-8" % (rel, encoding))
    if changed:
        book.reload_docs()
    return len(changed)


def fix_entities(book: L.EpubBook, log) -> int:
    total = 0
    for rel, doc in list(book.docs.items()):
        if "<script" in doc.text.lower():
            continue
        new_text, count = replace_named_entities(doc.text)
        if count:
            book.write_text(rel, new_text)
            total += count
            log_add(log, "[entities] %s：替换 %d 个命名实体" % (rel, count))
    if total:
        book.reload_docs()
    return total


# --- single-document chapter split ------------------------------------------

PAGE_BREAK_END_RE = re.compile(
    r"\s*<br\b[^>]*\bstyle\s*=\s*([\"'])[^\"']*\bpage-break-after\s*:\s*always\b"
    r"[^\"']*\1[^>]*/?>\s*(?:<div\b[^>]*>\s*</div\s*>)?\s*$",
    re.I,
)
REF_ATTR_RE = re.compile(
    r"(?<![\w:.-])((?:xlink:)?(?:href|src)\s*=\s*)([\"'])([^\"']*)\2",
    re.I,
)


def _line_indent(text: str, pos: int) -> str:
    start = text.rfind("\n", 0, pos) + 1
    prefix = text[start:pos]
    return prefix if not prefix.strip() else ""


def _replace_tag_attr(tag: str, name: str, value: str) -> str:
    pattern = re.compile(
        r"(\b%s\s*=\s*)([\"'])[^\"']*\2" % re.escape(name), re.I
    )
    escaped = L.escape_attr(value)
    if pattern.search(tag):
        return pattern.sub(
            lambda m: m.group(1) + '"' + escaped + '"', tag, count=1
        )
    return re.sub(
        r"(\s*/?>)$", ' %s="%s"\\1' % (name, escaped), tag, flags=re.I
    )


def _split_unique_path(base_rel: str, index: int, used_lower: set) -> str:
    directory, filename = posixpath.split(base_rel)
    stem, ext = posixpath.splitext(filename)
    number = index
    while True:
        name = "%s_part%02d%s" % (stem, number, ext)
        candidate = posixpath.join(directory, name) if directory else name
        if candidate.lower() not in used_lower:
            used_lower.add(candidate.lower())
            return candidate
        number += 1


def _split_unique_id(base: str, index: int, used: set) -> str:
    number = index
    while True:
        candidate = "%s_s%02d" % (base, number)
        if candidate not in used:
            used.add(candidate)
            return candidate
        number += 1


def _set_document_title(prefix: str, label: str) -> str:
    title = L.escape_text(label or "")
    if re.search(r"<title\b[^>]*>.*?</title\s*>", prefix, re.S | re.I):
        return re.sub(
            r"<title\b[^>]*>.*?</title\s*>",
            lambda _m: "<title>%s</title>" % title,
            prefix,
            count=1,
            flags=re.S | re.I,
        )
    if re.search(r"</head\s*>", prefix, re.I):
        return re.sub(
            r"</head\s*>",
            lambda _m: "<title>%s</title>\n</head>" % title,
            prefix,
            count=1,
            flags=re.I,
        )
    return prefix


def _rewrite_ref_attrs(text: str, resolver):
    count = 0

    def repl(match):
        nonlocal count
        prefix, quote, value = match.group(1), match.group(2), match.group(3)
        new_value = resolver(value)
        if new_value is None or new_value == value:
            return match.group(0)
        count += 1
        return prefix + quote + L.escape_attr(new_value) + quote

    return REF_ATTR_RE.sub(repl, text), count


def _part_for_pos(starts, pos: int) -> int:
    low, high = 0, len(starts) - 1
    while low < high:
        mid = (low + high + 1) // 2
        if starts[mid] <= pos:
            low = mid
        else:
            high = mid - 1
    return low


def fix_split(book: L.EpubBook, log) -> int:
    """Split a single-file book at its top-level TOC anchors (opt-in)."""
    plan = L.split_plan(book)
    if not plan.get("detected"):
        return 0
    doc_rel = str(plan.get("doc") or "")
    if not plan.get("safe"):
        log_add(
            log,
            "[split] 无法自动拆分 %s：%s"
            % (doc_rel, plan.get("reason") or "结构不安全"),
        )
        return 0
    text = book.read_text(doc_rel)
    try:
        ET.fromstring(text)
    except ET.ParseError as exc:
        log_add(log, "[split] 跳过 %s：不是良构 XML（%s）" % (doc_rel, exc))
        return 0

    entries = list(plan.get("entries") or [])
    body_start = int(plan.get("body_start") or 0)
    body_end = int(plan.get("body_end") or 0)
    if not entries or body_end <= body_start:
        return 0

    original_title = ""
    title_match = re.search(
        r"<title\b[^>]*>(.*?)</title\s*>", text, re.S | re.I
    )
    if title_match:
        original_title = L.strip_tags(title_match.group(1))

    segments = []
    front_end = int(entries[0]["tag_start"])
    front_text = text[body_start:front_end]
    if front_text.strip():
        front_label = (
            original_title or first_heading(front_text) or "卷首"
        )
        segments.append(
            {
                "start": body_start,
                "end": front_end,
                "label": front_label,
                "body": front_text,
            }
        )
    for idx, entry in enumerate(entries):
        start = int(entry["tag_start"])
        end = (
            int(entries[idx + 1]["tag_start"])
            if idx + 1 < len(entries)
            else body_end
        )
        segments.append(
            {
                "start": start,
                "end": end,
                "label": str(entry.get("label") or "未命名章节"),
                "body": text[start:end],
            }
        )
    if len(segments) < 2:
        return 0

    # Remove only a page-break separator that sits exactly at a segment end.
    page_breaks = 0
    for segment in segments:
        match = PAGE_BREAK_END_RE.search(segment["body"])
        if match:
            segment["body"] = segment["body"][: match.start()]
            page_breaks += 1

    prefix = text[:body_start]
    suffix = text[body_end:]

    original_item = book.manifest_item_for_path(doc_rel)
    if not original_item or not original_item.get("id"):
        log_add(log, "[split] 跳过：找不到正文文档的 manifest 项")
        return 0
    original_id = str(original_item.get("id"))

    used_lower = {path.lower() for path in book.file_set}
    for item in book.manifest:
        resolved = book.resolve(
            book.opf_path, str(item.get("href") or "")
        )
        if resolved:
            used_lower.add(resolved[0].lower())
    part_paths = [doc_rel]
    for idx in range(1, len(segments)):
        part_paths.append(
            _split_unique_path(doc_rel, idx + 1, used_lower)
        )
    used_ids = {str(item.get("id") or "") for item in book.manifest}
    part_ids = [original_id]
    for idx in range(1, len(segments)):
        part_ids.append(
            _split_unique_id(original_id, idx + 1, used_ids)
        )

    starts = [int(segment["start"]) for segment in segments]
    id_parts = {}
    for match in L.ID_RE.finditer(text, body_start, body_end):
        value = (
            match.group(2) if match.group(2) is not None else match.group(3)
        )
        id_parts.setdefault(value, _part_for_pos(starts, match.start()))

    new_texts = []
    content_links = 0
    for idx, segment in enumerate(segments):
        part_prefix = _set_document_title(prefix, segment["label"])
        doc_text = part_prefix + segment["body"] + suffix

        def body_resolver(value, current=idx):
            stripped = value.strip()
            if not stripped or L.is_external_href(stripped):
                return None
            target = book.resolve(doc_rel, value)
            if target is None:
                return None
            path, fragment = target
            if path != doc_rel or not fragment:
                return None
            target_idx = id_parts.get(fragment)
            if target_idx is None:
                return None
            if target_idx == current:
                return "#" + fragment
            return rel_href_from_dir(
                posixpath.dirname(part_paths[current]),
                part_paths[target_idx],
                fragment,
            )

        doc_text, links = _rewrite_ref_attrs(doc_text, body_resolver)
        content_links += links
        try:
            ET.fromstring(doc_text)
        except ET.ParseError as exc:
            log_add(
                log,
                "[split] 无法安全拆分：拆出的文档不是良构 XML（%s）" % exc,
            )
            return 0
        new_texts.append(doc_text)

    opf = book.opf_text
    item_match = None
    for match in re.finditer(r"<item\b([^>]*?)/?>", opf, re.I):
        attrs = L.parse_attrs(match.group(1))
        if attrs.get("id") == original_id:
            item_match = match
            break
    if item_match is None:
        log_add(log, "[split] 跳过：OPF manifest 中找不到原正文项")
        return 0
    item_indent = _line_indent(opf, item_match.start())
    item_tags = [item_match.group(0)]
    for idx in range(1, len(part_paths)):
        tag = _replace_tag_attr(
            item_match.group(0), "id", part_ids[idx]
        )
        tag = _replace_tag_attr(
            tag, "href", rel_href(book.opf_path, part_paths[idx])
        )
        item_tags.append(tag)
    item_sep = "\n" + item_indent if item_indent else "\n"
    opf = (
        opf[: item_match.start()]
        + item_sep.join(item_tags)
        + opf[item_match.end() :]
    )

    ref_matches = []
    for match in re.finditer(r"<itemref\b([^>]*?)/?>", opf, re.I):
        attrs = L.parse_attrs(match.group(1))
        if attrs.get("idref") == original_id:
            ref_matches.append(match)
    if len(ref_matches) != 1:
        log_add(
            log,
            "[split] 跳过：spine 中正文项引用次数为 %d，无法安全替换"
            % len(ref_matches),
        )
        return 0
    ref_match = ref_matches[0]
    ref_indent = _line_indent(opf, ref_match.start())
    ref_tags = [ref_match.group(0)]
    for idx in range(1, len(part_ids)):
        ref_tags.append(
            '<itemref idref="%s"/>' % L.escape_attr(part_ids[idx])
        )
    ref_sep = "\n" + ref_indent if ref_indent else "\n"
    opf = (
        opf[: ref_match.start()]
        + ref_sep.join(ref_tags)
        + opf[ref_match.end() :]
    )

    def toc_resolver(value, base_rel):
        stripped = value.strip()
        if not stripped or L.is_external_href(stripped):
            return None
        target = book.resolve(base_rel, value)
        if target is None:
            return None
        path, fragment = target
        if path != doc_rel or not fragment:
            return None
        idx = id_parts.get(fragment)
        if idx is None:
            return None
        return rel_href_from_dir(
            posixpath.dirname(base_rel),
            part_paths[idx],
            fragment,
        )

    opf, opf_links = _rewrite_ref_attrs(
        opf, lambda value: toc_resolver(value, book.opf_path)
    )
    try:
        ET.fromstring(opf)
    except ET.ParseError as exc:
        log_add(log, "[split] 跳过：改写后的 OPF 不是良构 XML（%s）" % exc)
        return 0

    ref_rels = set()
    for item in book.manifest_by_type("application/x-dtbncx+xml"):
        resolved = book.resolve(
            book.opf_path, str(item.get("href") or "")
        )
        if resolved and book.exists(resolved[0]) and resolved[0] != doc_rel:
            ref_rels.add(resolved[0])
    nav = book.nav_item()
    if nav:
        resolved = book.resolve(
            book.opf_path, str(nav.get("href") or "")
        )
        if resolved and book.exists(resolved[0]) and resolved[0] != doc_rel:
            ref_rels.add(resolved[0])
    for rel in book.docs:
        if rel != doc_rel:
            ref_rels.add(rel)

    toc_updates = {}
    toc_links = 0
    for rel in sorted(ref_rels):
        new_toc, count = _rewrite_ref_attrs(
            book.read_text(rel),
            lambda value, base=rel: toc_resolver(value, base),
        )
        if count:
            toc_updates[rel] = new_toc
            toc_links += count

    for path, doc_text in zip(part_paths, new_texts):
        book.write_text(path, doc_text)
    book.write_text(book.opf_path, opf)
    for rel, new_toc in toc_updates.items():
        book.write_text(rel, new_toc)
    book.manifest = []
    book.spine = []
    book.spine_toc = ""
    book._parse_opf()
    book.reload_docs()

    log_add(
        log,
        "[split] %s：按 %d 个顶层目录项拆为 %d 个文档（新增 %d 个）"
        % (doc_rel, len(entries), len(part_paths), len(part_paths) - 1),
    )
    log_add(
        log,
        "[split] OPF manifest/spine 更新；改写正文链接 %d 条、其他文档/目录/导航链接 %d 条、"
        "OPF 链接 %d 条；移除段尾分页符 %d 处"
        % (content_links, toc_links, opf_links, page_breaks),
    )
    return len(part_paths) - 1


def fix_cjk_spaces(book: L.EpubBook, log) -> int:
    """Clean PDF-wrap spaces inside Chinese text (opt-in: --fix cjk-spaces)."""
    total = 0
    for rel, doc in list(book.docs.items()):
        new_text, changed_nodes = L.clean_cjk_spaces_markup(doc.text)
        if new_text == doc.text:
            continue
        removed = len(doc.text) - len(new_text)
        book.write_text(rel, new_text)
        total += max(removed, changed_nodes)
        log_add(
            log,
            "[cjk-spaces] %s：清理 %d 个文本节点（约 %d 处空格）"
            % (rel, changed_nodes, removed),
        )

    ncx_re = re.compile(r"(<text\b[^>]*>)(.*?)(</text\s*>)", re.S | re.I)
    for item in book.manifest_by_type("application/x-dtbncx+xml"):
        resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
        if not resolved or not book.exists(resolved[0]):
            continue
        text = book.read_text(resolved[0])
        changed = [0]

        def repl(match):
            cleaned = L.clean_cjk_spaces(match.group(2))
            if cleaned != match.group(2):
                changed[0] += 1
            return match.group(1) + cleaned + match.group(3)

        new_text = ncx_re.sub(repl, text)
        if new_text != text:
            book.write_text(resolved[0], new_text)
            total += changed[0]
            log_add(
                log,
                "[cjk-spaces] %s：清理 %d 个目录条目"
                % (resolved[0], changed[0]),
            )

    if total:
        book.reload_docs()
    return total


def fix_pdf_artifacts(book: L.EpubBook, log) -> int:
    """Full PDF-conversion cleanup (opt-in: --fix pdf-artifacts)."""
    total = 0
    for rel, doc in list(book.docs.items()):
        new_text, changed_nodes = L.clean_pdf_artifacts_markup(doc.text)
        if new_text == doc.text:
            continue
        removed = len(doc.text) - len(new_text)
        book.write_text(rel, new_text)
        total += changed_nodes
        log_add(
            log,
            "[pdf-artifacts] %s：清理 %d 个文本节点（净变化 %+d 字符）"
            % (rel, changed_nodes, -removed),
        )

    ncx_re = re.compile(r"(<text\b[^>]*>)(.*?)(</text\s*>)", re.S | re.I)
    for item in book.manifest_by_type("application/x-dtbncx+xml"):
        resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
        if not resolved or not book.exists(resolved[0]):
            continue
        text = book.read_text(resolved[0])
        changed = [0]

        def repl(match):
            cleaned, nodes = L.clean_pdf_artifacts_markup(match.group(2))
            if cleaned != match.group(2):
                changed[0] += 1
            return match.group(1) + cleaned + match.group(3)

        new_text = ncx_re.sub(repl, text)
        if new_text != text:
            book.write_text(resolved[0], new_text)
            total += changed[0]
            log_add(
                log,
                "[pdf-artifacts] %s：清理 %d 个目录条目"
                % (resolved[0], changed[0]),
            )

    if total:
        book.reload_docs()
    return total


def fix_resources(book: L.EpubBook, log) -> int:
    total = 0
    for rel, doc in list(book.docs.items()):
        text = doc.text
        new_text = text
        for link in doc.links:
            value = link.get("value") or ""
            if not value or L.is_external_href(value) or value.startswith("#"):
                continue
            target = book.resolve(rel, value)
            if not target:
                continue
            target_rel, fragment = target
            if book.exists(target_rel):
                continue
            actual = book.lower_map.get(target_rel.lower())
            if not actual:
                continue
            new_value = rel_href(rel, actual, fragment)
            new_text, count = replace_attr_value(new_text, value, new_value)
            if count:
                total += count
                log_add(log, "[resources] %s：%s → %s" % (rel, value, new_value))
        if new_text != text:
            book.write_text(rel, new_text)

    opf = book.opf_text
    new_opf = opf
    for item in book.manifest:
        href = str(item.get("href") or "")
        if not href:
            continue
        resolved = book.resolve(book.opf_path, href)
        if not resolved:
            continue
        target_rel, fragment = resolved
        if book.exists(target_rel):
            continue
        actual = book.lower_map.get(target_rel.lower())
        if not actual:
            continue
        new_value = rel_href(book.opf_path, actual, fragment)
        new_opf, count = replace_attr_value(new_opf, href, new_value)
        if count:
            total += count
            log_add(log, "[resources] OPF：%s → %s" % (href, new_value))
    if new_opf != opf:
        book.write_text(book.opf_path, new_opf)
        book._parse_opf()
    if total:
        book.reload_docs()
    return total


# --- footnotes ---------------------------------------------------------------


def _unique_manifest_id(book: L.EpubBook, base: str) -> str:
    existing = {str(item.get("id") or "") for item in book.manifest}
    candidate = base
    index = 1
    while candidate in existing:
        index += 1
        candidate = "%s%d" % (base, index)
    return candidate


def _unique_package_path(book: L.EpubBook, filename: str) -> str:
    opf_dir = book.opf_dir
    used = set(book.file_set)
    for item in book.manifest:
        resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
        if resolved:
            used.add(resolved[0])
    lower_used = {path.lower() for path in used}
    stem, ext = posixpath.splitext(filename)
    index = 1
    while True:
        name = filename if index == 1 else "%s-%d%s" % (stem, index, ext)
        candidate = posixpath.join(opf_dir, name) if opf_dir else name
        if candidate not in used and candidate.lower() not in lower_used:
            return candidate
        index += 1


def _cover_page_xhtml(language: str, title: str, image_href: str) -> str:
    return """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">
<html xmlns="http://www.w3.org/1999/xhtml" lang="%s" xml:lang="%s">
<head>
  <title>%s</title>
  <style type="text/css">
    html, body { height: 100%%; margin: 0; padding: 0; text-align: center; }
    div { height: 100%%; text-align: center; }
    img { max-height: 100%%; max-width: 100%%; }
  </style>
</head>
<body>
  <div><img src="%s" alt="%s" /></div>
</body>
</html>
""" % (
        L.escape_attr(language),
        L.escape_attr(language),
        L.escape_text(title),
        L.escape_attr(image_href),
        L.escape_attr(title),
    )


def _existing_cover_page(book: L.EpubBook, image_rel: str) -> str:
    """Return an existing cover XHTML page, if the guide or first spine has one."""
    for ref in L.guide_references(book):
        if ref.get("type") != "cover" or not ref.get("href"):
            continue
        resolved = book.resolve(book.opf_path, ref["href"])
        if (
            resolved is not None
            and book.exists(resolved[0])
            and resolved[0].lower().endswith((".xhtml", ".html", ".htm"))
        ):
            return resolved[0]
    for idref in book.spine[:1]:
        item = book.manifest_item(idref)
        if item is None:
            continue
        resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
        if resolved is None:
            continue
        rel = resolved[0]
        doc = book.docs.get(rel)
        if doc is None:
            continue
        refs = L._doc_image_refs(book, rel, doc.text)
        if refs and refs[0][0] == image_rel:
            return rel
    return ""


def fix_cover(book: L.EpubBook, log) -> int:
    """Declare a cover image, add a cover page, and set meta/guide metadata."""
    if book.opf_parse_error:
        log_add(log, "[cover] 跳过：OPF 不是良构 XML")
        return 0
    declared = L.declared_cover_item(book)
    existing_page = ""
    if declared is not None:
        if L.has_legacy_cover_meta(book):
            return 0
        image_id = str(declared.get("id") or "")
        resolved = book.resolve(book.opf_path, str(declared.get("href") or ""))
        if not image_id or resolved is None:
            log_add(log, "[cover] 跳过：已声明的封面图片无法解析")
            return 0
        image_rel = resolved[0]
        candidate = {
            "rel": image_rel,
            "item_id": image_id,
            "source": "declared",
        }
        existing_page = _existing_cover_page(book, image_rel)
    else:
        candidate = L.find_cover_image(book)
        if candidate is None:
            log_add(log, "[cover] 未找到可自动识别的封面图片，跳过")
            return 0
        image_rel = str(candidate["rel"])
        image_id = str(candidate.get("item_id") or "")
    opf = book.opf_text

    if not image_id:
        image_id = _unique_manifest_id(book, "cover-image")
        image_href = rel_href_from_dir(book.opf_dir, image_rel)
        opf = re.sub(
            r"</manifest\s*>",
            '    <item id="%s" href="%s" media-type="%s"/>\n  </manifest>'
            % (
                L.escape_attr(image_id),
                L.escape_attr(image_href),
                L.escape_attr(L.image_media_type(image_rel)),
            ),
            opf,
            count=1,
            flags=re.I,
        )

    # Cover image metadata (works for both EPUB2 and EPUB3 readers).
    meta_re = re.compile(
        r"<meta\b[^>]*\bname\s*=\s*[\"']cover[\"'][^>]*/?>", re.I
    )
    cover_meta = '<meta name="cover" content="%s"/>' % L.escape_attr(image_id)
    if meta_re.search(opf):
        opf = meta_re.sub(cover_meta, opf, count=1)
    else:
        opf = re.sub(
            r"</metadata\s*>",
            "    %s\n  </metadata>" % cover_meta,
            opf,
            count=1,
            flags=re.I,
        )

    if (book.version or "").startswith("3"):
        opf, _ = ensure_item_property(opf, image_id, "cover-image")

    if existing_page:
        book.write_text(book.opf_path, opf)
        book._parse_opf()
        log_add(
            log,
            "[cover] 兼容封面：已有封面页 %s，补充 <meta name=\"cover\" "
            "content=\"%s\"/>（图片 %s）" % (existing_page, image_id, image_rel),
        )
        return 1

    cover_rel = _unique_package_path(book, "cover.xhtml")
    cover_href = rel_href_from_dir(book.opf_dir, cover_rel)
    page_id = _unique_manifest_id(book, "cover-page")
    opf = re.sub(
        r"</manifest\s*>",
        '    <item id="%s" href="%s" media-type="application/xhtml+xml"/>\n  </manifest>'
        % (L.escape_attr(page_id), L.escape_attr(cover_href)),
        opf,
        count=1,
        flags=re.I,
    )

    spine_match = re.search(r"<spine\b([^>]*?)(/?)>", opf, re.I | re.S)
    if spine_match:
        if spine_match.group(2) == "/":
            replacement = '<spine%s><itemref idref="%s"/></spine>' % (
                spine_match.group(1),
                L.escape_attr(page_id),
            )
            opf = opf[: spine_match.start()] + replacement + opf[spine_match.end() :]
        else:
            insert = '\n    <itemref idref="%s"/>' % L.escape_attr(page_id)
            pos = spine_match.end()
            opf = opf[:pos] + insert + opf[pos:]

    language = (
        first_language(book)
        or L.canonical_lang(detect_book_script(book))
        or "en"
    )
    if language.lower().startswith("zh"):
        cover_title = "封面"
    elif language.lower().startswith("ja"):
        cover_title = "表紙"
    else:
        cover_title = "Cover"

    guide_ref = '<reference type="cover" href="%s" title="%s"/>' % (
        L.escape_attr(cover_href),
        L.escape_attr(cover_title),
    )
    guide_ref_re = re.compile(
        r"<reference\b[^>]*\btype\s*=\s*[\"']cover[\"'][^>]*/?>", re.I
    )
    if guide_ref_re.search(opf):
        opf = guide_ref_re.sub(guide_ref, opf, count=1)
    elif re.search(r"</guide\s*>", opf, re.I):
        opf = re.sub(
            r"</guide\s*>",
            "    %s\n  </guide>" % guide_ref,
            opf,
            count=1,
            flags=re.I,
        )
    else:
        guide_block = "  <guide>\n    %s\n  </guide>\n" % guide_ref
        opf = re.sub(
            r"</package\s*>",
            guide_block + "</package>",
            opf,
            count=1,
            flags=re.I,
        )

    image_href_from_cover = rel_href_from_dir(
        posixpath.dirname(cover_rel), image_rel
    )
    book.write_text(
        cover_rel,
        _cover_page_xhtml(language, cover_title, image_href_from_cover),
    )
    book.write_text(book.opf_path, opf)
    book._parse_opf()
    book.reload_docs()
    log_add(
        log,
        "[cover] 添加封面：图片 %s（id=%s，来源 %s）→ 封面页 %s；写入 cover 元数据与 guide 引用"
        % (image_rel, image_id, candidate.get("source", ""), cover_rel),
    )
    return 1


def _anchor_html(fn_id: str, ref_id: str, number: int) -> str:
    return (
        '<a class="noteref" epub:type="noteref" role="doc-noteref" '
        'href="#%s" id="%s"><sup>%d</sup></a>' % (fn_id, ref_id, number)
    )


def _notes_section(title: str, entries) -> str:
    parts = [
        '  <section class="footnotes" epub:type="footnotes" role="doc-endnotes">',
        '    <hr class="fn-sep"/>',
        '    <h2 class="fn-title">%s</h2>' % L.escape_text(title),
    ]
    for number, text, fn_id, ref_id in entries:
        parts.append(
            '    <aside class="footnote" epub:type="footnote" '
            'role="doc-footnote" id="%s">' % fn_id
        )
        parts.append(
            '      <p><a class="fn-num" href="#%s">%d.</a>%s</p>'
            % (ref_id, number, text)
        )
        parts.append("    </aside>")
    parts.append("  </section>")
    return "\n".join(parts)


def fix_footnotes(book: L.EpubBook, log, notes_title: str = "") -> list:
    total = 0
    docs_with_notes = []
    for doc in book.ordered_docs():
        entries = []
        existing_ids = set(doc.ids)
        stem = L.sanitize_xml_id(
            posixpath.splitext(posixpath.basename(doc.rel))[0]
        )

        def allocate(number: int):
            fn_id = "fn_%s_%d" % (stem, number)
            ref_id = "fnref_%s_%d" % (stem, number)
            while fn_id in existing_ids or ref_id in existing_ids:
                fn_id = "x" + fn_id
                ref_id = "x" + ref_id
            existing_ids.add(fn_id)
            existing_ids.add(ref_id)
            return fn_id, ref_id

        def collect_empty(match):
            attrs = L.parse_attrs(match.group(2))
            key, value = L._note_attr(attrs)
            if not key:
                return match.group(0)
            number = len(entries) + 1
            fn_id, ref_id = allocate(number)
            entries.append((number, value, fn_id, ref_id))
            return _anchor_html(fn_id, ref_id, number)

        text, _count = L.EMPTY_PRIVATE_RE.subn(collect_empty, doc.text)

        def collect_label(match):
            attrs = L.parse_attrs(match.group(2))
            key, value = L._note_attr(attrs)
            if not key:
                return match.group(0)
            inner = L.strip_tags(match.group(3) or "")
            if not inner or len(inner) > 2:
                return match.group(0)
            number = len(entries) + 1
            fn_id, ref_id = allocate(number)
            entries.append((number, value, fn_id, ref_id))
            return _anchor_html(fn_id, ref_id, number)

        new_text = L.NONEMPTY_PRIVATE_RE.sub(collect_label, text)
        if not entries:
            continue

        # The document's lang attribute is often wrong in exactly this kind of
        # book (lang="en" on Chinese text), so prefer the script of the content.
        book_script = detect_book_script(book)
        language = (
            L.canonical_lang(book_script, doc.lang)
            if book_script
            else (doc.lang or "en")
        )
        if notes_title:
            title = notes_title
        elif language.lower().startswith(("zh", "zho")):
            title = "本节注释"
        elif language.lower().startswith("ja"):
            title = "本章の注"
        else:
            title = "Notes"

        section = _notes_section(title, entries)
        index = new_text.rfind("</body>")
        if index == -1:
            new_text = new_text.rstrip() + "\n" + section + "\n"
            log_add(log, "[footnotes] %s：找不到 </body>，注释追加到文件末尾" % doc.rel)
        else:
            new_text = new_text[:index] + "\n" + section + "\n" + new_text[index:]

        book.write_text(doc.rel, new_text)
        docs_with_notes.append(doc.rel)
        total += len(entries)
        log_add(log, "[footnotes] %s：%d 条" % (doc.rel, len(entries)))

    if total:
        book.reload_docs()
    return docs_with_notes


# --- numbered endnotes and inline note icons --------------------------------

NOTE_HEADING_RE = re.compile(r">\s*注释\s*<")
NOTE_P_RE = re.compile(r"<p\b([^>]*)>(.*?)</p\s*>", re.S | re.I)
NOTE_LEAD_RE = re.compile(
    r"^\s*(?:<a\b[^>]*>\s*</a>\s*)*"
    r"<a\b([^>]*)>\s*<span\b[^>]*>\s*\[(\d+)\]\s*</span>\s*</a>",
    re.S | re.I,
)
NOTE_LINK_RE = re.compile(
    r"<a\b([^>]*)>\s*<span\b[^>]*>\s*\[(\d+)\]\s*</span>\s*</a>",
    re.S | re.I,
)
OL_NOTE_RE = re.compile(
    r"<ol\b([^>]*)>\s*<li\b([^>]*)>(.*?)</li\s*>\s*</ol\s*>",
    re.S | re.I,
)
SUP_ICON_RE = re.compile(
    r"<sup\b([^>]*)>\s*<small\b[^>]*>\s*<img\b([^>]*?)/?>\s*</small>\s*</sup\s*>",
    re.S | re.I,
)


def _link_inner(fragment: str) -> str:
    inner = re.sub(r"^<a\b[^>]*>", "", fragment, count=1, flags=re.I)
    inner = re.sub(r"</a\s*>$", "", inner, flags=re.I)
    return inner.strip()


def _build_tag(tag, attrs_text, remove=(), add=None, class_add=""):
    """Rebuild an opening tag, preserving unknown attributes."""
    attrs = L.parse_attrs(attrs_text)
    parts = []
    classes = attrs.get("class", "").split()
    if class_add and class_add not in classes:
        classes.insert(0, class_add)
    if classes:
        parts.append('class="%s"' % " ".join(classes))
    for key, value in attrs.items():
        if key in ("class", "id", "epub:type", "role") or key in remove:
            continue
        parts.append('%s="%s"' % (key, value))
    if add:
        for key, value in add.items():
            parts.append('%s="%s"' % (key, value))
    return "<%s%s>" % (tag, (" " + " ".join(parts)) if parts else "")


def _inside_anchor(text: str, pos: int) -> bool:
    segment = text[max(0, pos - 2000) : pos]
    return len(re.findall(r"<a\b", segment, re.I)) > len(
        re.findall(r"</a\s*>", segment, re.I)
    )


def _collect_note_sections(book: L.EpubBook):
    """Return {file: {number: [note paragraph records]}} for '注释' sections."""
    sections = {}
    for doc in book.ordered_docs():
        heading = None
        for match in NOTE_HEADING_RE.finditer(doc.text):
            heading = match
        if heading is None:
            continue
        notes = {}
        for match in NOTE_P_RE.finditer(doc.text, heading.end()):
            lead = NOTE_LEAD_RE.match(match.group(2))
            if not lead:
                continue
            number = int(lead.group(2))
            notes.setdefault(number, []).append(
                {
                    "file": doc.rel,
                    "number": number,
                    "start": match.start(),
                    "open_end": match.start(2),
                    "close_start": match.end(2),
                    "end": match.end(),
                    "p_attrs": match.group(1),
                    "inner": match.group(2),
                    "lead_start": match.start(2) + lead.start(),
                    "lead_end": match.start(2) + lead.end(),
                }
            )
        if notes:
            sections[doc.rel] = notes
    return sections


def _collect_body_links(book: L.EpubBook, sections):
    note_positions = set()
    for notes in sections.values():
        for items in notes.values():
            for item in items:
                note_positions.add((item["file"], item["lead_start"]))

    by_file = {}
    for doc in book.ordered_docs():
        links = []
        for match in NOTE_LINK_RE.finditer(doc.text):
            if (doc.rel, match.start()) in note_positions:
                continue
            attrs = L.parse_attrs(match.group(1))
            href = attrs.get("href", "")
            if "filepos" not in href:
                continue
            if "noteref" in attrs.get("epub:type", ""):
                continue
            links.append(
                {
                    "file": doc.rel,
                    "number": int(match.group(2)),
                    "start": match.start(),
                    "end": match.end(),
                    "href": href,
                    "attrs": attrs,
                }
            )
        if links:
            by_file[doc.rel] = links
    return by_file


def _spine_index(book: L.EpubBook):
    id_to_href = {str(item.get("id")): str(item.get("href")) for item in book.manifest}
    index = {}
    for position, idref in enumerate(book.spine):
        href = id_to_href.get(idref)
        if not href:
            continue
        resolved = book.resolve(book.opf_path, href)
        if resolved:
            index[resolved[0]] = position
    return index


def _choose_note_file(body_file, links, sections, spine_index):
    numbers = [link["number"] for link in links]
    best = None
    for note_file, notes in sections.items():
        coverage = sum(1 for number in numbers if number in notes)
        if not coverage:
            continue
        same_file = 1 if note_file == body_file else 0
        after = 1 if spine_index.get(note_file, 10**6) >= spine_index.get(body_file, 10**6) else 0
        distance = abs(
            spine_index.get(note_file, 10**6) - spine_index.get(body_file, 10**6)
        )
        score = (coverage, same_file, after, -distance)
        if best is None or score > best[0]:
            best = (score, note_file)
    return best[1] if best else ""


def fix_endnotes(book: L.EpubBook, log) -> list:
    """Turn numbered [n] links that point at a chapter top into real note links.

    The source pattern looks like:

        <p>...<a href="#filepos11458"><span>[3]</span></a></p>
        ...
        <p class="..."><a href="#filepos11458"><span>[3]</span></a>NOTE TEXT</p>

    The note paragraphs live after a "注释" heading and are identified by a
    leading [n] link. We match body links to note paragraphs by number, choosing
    the note section that covers the most numbers for that body file (this
    handles chapters split across files, and chapters whose note numbers repeat
    in a later chapter).
    """
    sections = _collect_note_sections(book)
    if not sections:
        return []
    links_by_file = _collect_body_links(book, sections)
    if not links_by_file:
        return []
    spine_index = _spine_index(book)

    mapped = defaultdict(list)
    matched = 0
    for body_file, links in links_by_file.items():
        note_file = _choose_note_file(body_file, links, sections, spine_index)
        if not note_file:
            log_add(log, "[endnotes] %s：找不到对应的注释区" % body_file)
            continue
        notes = sections[note_file]
        coverage = sum(1 for link in links if link["number"] in notes)
        if coverage < len(links):
            log_add(
                log,
                "[endnotes] %s：%d/%d 条能匹配到 %s 的注释，其余保留"
                % (body_file, coverage, len(links), note_file),
            )
        for link in links:
            candidates = notes.get(link["number"], [])
            if not candidates:
                continue
            if len(candidates) > 1:
                log_add(
                    log,
                    "[endnotes] %s：编号 %d 有多个注释段落，取第一个"
                    % (note_file, link["number"]),
                )
            note = candidates[0]
            mapped[id(note)].append((body_file, link))
            matched += 1

    if not matched:
        return []

    used_ids = set()
    used_refs = set()
    for note_file, notes in sections.items():
        for number, candidates in notes.items():
            for note in candidates:
                attrs = L.parse_attrs(note["p_attrs"])
                existing = attrs.get("id", "")
                if existing and existing not in used_ids:
                    note_id = existing
                else:
                    stem = L.sanitize_xml_id(
                        posixpath.splitext(posixpath.basename(note_file))[0]
                    )
                    base = "en_%s_%d" % (stem, number)
                    note_id = base
                    suffix = 2
                    while note_id in used_ids:
                        note_id = "%s_%d" % (base, suffix)
                        suffix += 1
                used_ids.add(note_id)
                note["id"] = note_id
                refs = mapped.get(id(note), [])
                for body_file, link in refs:
                    stem = L.sanitize_xml_id(
                        posixpath.splitext(posixpath.basename(body_file))[0]
                    )
                    base = "enref_%s_%d" % (stem, link["number"])
                    ref_id = base
                    suffix = 2
                    while ref_id in used_refs:
                        ref_id = "%s_%d" % (base, suffix)
                        suffix += 1
                    used_refs.add(ref_id)
                    link["ref_id"] = ref_id
                    link["target_file"] = note_file
                    link["target_id"] = note_id
                note["refs"] = refs

    edits = defaultdict(list)
    changed_files = set()
    for note_file, notes in sections.items():
        text = book.docs[note_file].text
        for number, candidates in notes.items():
            for note in candidates:
                refs = note.get("refs") or []
                new_open = _build_tag(
                    "aside",
                    note["p_attrs"],
                    remove=("class", "id", "epub:type", "role"),
                    add={
                        "id": note["id"],
                        "epub:type": "footnote",
                        "role": "doc-footnote",
                    },
                    class_add="footnote",
                )
                edits[note_file].append((note["start"], note["open_end"], new_open))
                edits[note_file].append((note["close_start"], note["end"], "</aside>"))
                if refs:
                    body_file, link = refs[0]
                    href = rel_href(note_file, body_file, link["ref_id"])
                    inner = _link_inner(text[note["lead_start"] : note["lead_end"]])
                    new_link = '<a class="fn-num" href="%s">%s</a>' % (
                        L.escape_attr(href),
                        inner,
                    )
                    edits[note_file].append(
                        (note["lead_start"], note["lead_end"], new_link)
                    )
                changed_files.add(note_file)

    for body_file, links in links_by_file.items():
        text = book.docs[body_file].text
        for link in links:
            ref_id = link.get("ref_id")
            target_file = link.get("target_file")
            target_id = link.get("target_id")
            if not ref_id or not target_file or not target_id:
                continue
            href = rel_href(body_file, target_file, target_id)
            inner = _link_inner(text[link["start"] : link["end"]])
            if "<sup" not in inner.lower():
                inner = "<sup>%s</sup>" % inner
            new_link = (
                '<a class="noteref" epub:type="noteref" role="doc-noteref" '
                'href="%s" id="%s">%s</a>'
                % (L.escape_attr(href), ref_id, inner)
            )
            edits[body_file].append((link["start"], link["end"], new_link))
            changed_files.add(body_file)

    for rel in sorted(changed_files):
        text = book.docs[rel].text
        for start, end, replacement in sorted(edits[rel], reverse=True):
            text = text[:start] + replacement + text[end:]
        book.write_text(rel, text)
    book.reload_docs()
    log_add(
        log,
        "[endnotes] 编号注释 %d 条已重定向；共处理 %d 个注释段落"
        % (matched, sum(len(items) for items in sections.values())),
    )
    return sorted(changed_files)


def fix_note_icons(book: L.EpubBook, log) -> list:
    """Turn standalone <sup><img> '注' icons into links to inline notes.

    This source layout puts each inline note in a single-item <ol> and a
    matching <sup><img> marker in the text. The counts match in every affected
    document, so we map them in document order and refuse to guess when the
    counts differ.
    """
    changed = []
    for doc in book.ordered_docs():
        text = doc.text
        lists = list(OL_NOTE_RE.finditer(text))
        icons = [
            match
            for match in SUP_ICON_RE.finditer(text)
            if not _inside_anchor(text, match.start())
        ]
        # No icons means either this file never had them, or it is already
        # repaired. Do not treat ordinary TOC/nav lists as inline notes.
        if not icons:
            continue
        if len(lists) != len(icons):
            log_add(
                log,
                "[note-icons] %s：内联注释 %d 个、注图标 %d 个，数量不一致，跳过"
                % (doc.rel, len(lists), len(icons)),
            )
            continue

        stem = L.sanitize_xml_id(
            posixpath.splitext(posixpath.basename(doc.rel))[0]
        )
        edits = []
        for index, (note_list, icon) in enumerate(zip(lists, icons), 1):
            li_start = text.find("<li", note_list.start(), note_list.end())
            if li_start == -1:
                continue
            li_end = text.find(">", li_start)
            if li_end == -1:
                continue
            li_end += 1
            attrs_text = text[li_start + 3 : li_end - 1]
            attrs = L.parse_attrs(attrs_text)
            existing = attrs.get("id", "")
            note_id = existing or "in_%s_%d" % (stem, index)
            new_li = _build_tag(
                "li",
                attrs_text,
                remove=("class", "id", "epub:type", "role"),
                add={
                    "id": note_id,
                    "epub:type": "footnote",
                    "role": "doc-footnote",
                },
                class_add="footnote",
            )
            ref_id = "inref_%s_%d" % (stem, index)
            new_icon = (
                '<a class="noteref" epub:type="noteref" role="doc-noteref" '
                'href="#%s" id="%s"><sup>注</sup></a>' % (note_id, ref_id)
            )
            edits.append((li_start, li_end, new_li))
            edits.append((icon.start(), icon.end(), new_icon))

        for start, end, replacement in sorted(edits, reverse=True):
            text = text[:start] + replacement + text[end:]
        book.write_text(doc.rel, text)
        changed.append(doc.rel)
        log_add(
            log,
            "[note-icons] %s：%d 个“注”图标改为内联注释链接"
            % (doc.rel, len(icons)),
        )
    if changed:
        book.reload_docs()
    return changed


def remove_pages(book: L.EpubBook, pages, log) -> list:
    """Remove explicitly named manifest/spine pages (for example an ad page)."""
    if not pages:
        return []
    opf = book.opf_text
    removed = []
    for page in pages:
        href = page.strip().replace("\\", "/")
        if not href:
            continue
        resolved = book.resolve(book.opf_path, href)
        target = resolved[0] if resolved else href
        ids = [
            str(item.get("id"))
            for item in book.manifest
            if str(item.get("href")) == href
        ]
        if not ids:
            actual = book.lower_map.get(target.lower()) or book.lower_map.get(
                href.lower()
            )
            if actual:
                target = actual
                ids = [
                    str(item.get("id"))
                    for item in book.manifest
                    if str(item.get("href")) == actual
                ]
        for item_id in ids:
            opf = re.sub(
                r'<item\b[^>]*\bid\s*=\s*"%s"[^>]*?/>' % re.escape(item_id),
                "",
                opf,
                flags=re.I,
            )
            opf = re.sub(
                r'<itemref\b[^>]*\bidref\s*=\s*"%s"[^>]*?/>' % re.escape(item_id),
                "",
                opf,
                flags=re.I,
            )
        if book.exists(target):
            os.remove(book.full_path(target))
            book.file_set.discard(target)
            book.lower_map.pop(target.lower(), None)
            removed.append(target)
        for doc in list(book.docs.values()):
            if href in doc.text:
                new_text = re.sub(
                    r'<a\b[^>]*href\s*=\s*"%s"[^>]*>(.*?)</a\s*>'
                    % re.escape(href),
                    r"\1",
                    doc.text,
                    flags=re.S | re.I,
                )
                if new_text != doc.text:
                    book.write_text(doc.rel, new_text)

    if opf != book.opf_text:
        book.write_text(book.opf_path, opf)
        book._parse_opf()

    for item in book.manifest_by_type("application/x-dtbncx+xml"):
        resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
        if not resolved or not book.exists(resolved[0]):
            continue
        ncx = book.read_text(resolved[0])
        original = ncx
        for page in pages:
            href = page.strip().replace("\\", "/")
            if not href:
                continue
            ncx = re.sub(
                r"<navPoint\b[^>]*>.*?<content\b[^>]*src\s*=\s*\"%s(?:#[^\"]*)?\"[^>]*/>.*?</navPoint>"
                % re.escape(href),
                "",
                ncx,
                flags=re.S | re.I,
            )
        if ncx != original:
            book.write_text(resolved[0], ncx)

    book.reload_docs()
    if removed:
        log_add(log, "[remove-pages] 删除 %d 个页面：%s" % (len(removed), ", ".join(removed)))
    return removed


def ensure_epub_namespace(book: L.EpubBook, log) -> int:
    changed = 0
    for rel, doc in list(book.docs.items()):
        if "epub:type" not in doc.text:
            continue
        match = L.HTML_TAG_RE.search(doc.text)
        if not match:
            continue
        attrs = match.group(1)
        if "xmlns:epub" in attrs.lower():
            continue
        new_text = (
            doc.text[: match.start()]
            + '<html xmlns:epub="%s"' % L.EPUB_NS
            + attrs
            + ">"
            + doc.text[match.end() :]
        )
        book.write_text(rel, new_text)
        changed += 1
        log_add(log, "[epub3] %s：补 xmlns:epub" % rel)
    if changed:
        book.reload_docs()
    return changed


# --- OPF / nav ---------------------------------------------------------------


def convert_legacy_attrs(opf: str) -> tuple:
    count = [0]
    used_ids = set(
        re.findall(r"(?<![\w:.-])id\s*=\s*[\"']([^\"']+)", opf, re.I)
    )

    def creator_repl(match):
        name = match.group(1).lower()
        attrs_text = match.group(2)
        body = match.group(3)
        attrs = L.parse_attrs(attrs_text)
        role = attrs.get("opf:role", "")
        file_as = attrs.get("opf:file-as", "")
        if not role and not file_as:
            return match.group(0)
        item_id = attrs.get("id", "")
        if not item_id:
            item_id = name
            base = item_id
            suffix = 2
            while item_id in used_ids:
                item_id = "%s%d" % (base, suffix)
                suffix += 1
            used_ids.add(item_id)
            attrs_text = attrs_text + ' id="%s"' % item_id
        attrs_text = re.sub(
            r"\s+opf:role\s*=\s*(?:\"[^\"]*\"|'[^']*')", "", attrs_text, flags=re.I
        )
        attrs_text = re.sub(
            r"\s+opf:file-as\s*=\s*(?:\"[^\"]*\"|'[^']*')", "", attrs_text, flags=re.I
        )
        tag = "<dc:%s%s>%s</dc:%s>" % (name, attrs_text, body, name)
        metas = []
        if role:
            metas.append(
                '<meta refines="#%s" property="role" scheme="marc:relators">%s</meta>'
                % (item_id, role)
            )
        if file_as:
            metas.append(
                '<meta refines="#%s" property="file-as">%s</meta>'
                % (item_id, file_as)
            )
        count[0] += 1
        return tag + "".join(metas)

    opf = re.sub(
        r"<dc:(creator|contributor)\b([^>]*)>(.*?)</dc:\1>",
        creator_repl,
        opf,
        flags=re.S | re.I,
    )

    def identifier_repl(match):
        attrs_text = match.group(1)
        body = match.group(2)
        attrs = L.parse_attrs(attrs_text)
        if "opf:scheme" not in attrs:
            return match.group(0)
        scheme = attrs.get("opf:scheme", "").strip().lower()
        attrs_text = re.sub(
            r"\s+opf:scheme\s*=\s*(?:\"[^\"]*\"|'[^']*')", "", attrs_text, flags=re.I
        )
        value = body.strip()
        if scheme == "uuid" and value and not value.lower().startswith("urn:"):
            body = "urn:uuid:" + value
        count[0] += 1
        return "<dc:identifier%s>%s</dc:identifier>" % (attrs_text, body)

    opf = re.sub(
        r"<dc:identifier\b([^>]*)>(.*?)</dc:identifier>",
        identifier_repl,
        opf,
        flags=re.S | re.I,
    )
    return opf, count[0]


def ensure_item_property(opf: str, item_id: str, prop: str) -> tuple:
    count = [0]

    def repl(match):
        attrs_text = match.group(1)
        ending = match.group(2)
        attrs = L.parse_attrs(attrs_text)
        if attrs.get("id") != item_id:
            return match.group(0)
        props = attrs.get("properties", "").split()
        if prop in props:
            return match.group(0)
        props.append(prop)
        if "properties" in attrs:
            attrs_text = re.sub(
                r"\bproperties\s*=\s*(?:\"[^\"]*\"|'[^']*')",
                'properties="%s"' % " ".join(props),
                attrs_text,
                flags=re.I,
            )
        else:
            attrs_text = attrs_text + ' properties="%s"' % prop
        count[0] += 1
        return "<item%s%s" % (attrs_text, ending)

    opf = re.sub(r"<item\b([^>]*?)(/>|>\s*</item>)", repl, opf, flags=re.I)
    return opf, count[0]


def upgrade_opf(book: L.EpubBook, log) -> int:
    if book.opf_parse_error:
        log_add(log, "[epub3] 跳过 OPF 升级：OPF 不是良构 XML")
        return 0
    version = book.version or ""
    if not (version.startswith("2") or version.startswith("3")):
        return 0

    opf = book.opf_text
    original = opf
    upgraded = version.startswith("2")

    if upgraded:
        opf = re.sub(
            r"(<package\b[^>]*\bversion\s*=\s*[\"'])2\.0([\"'])",
            r"\g<1>3.0\2",
            opf,
            count=1,
            flags=re.I,
        )

    package = re.search(r"<package\b([^>]*)>", opf, re.I)
    if package and "xml:lang" not in package.group(1).lower():
        language = first_language(book) or L.canonical_lang(detect_book_script(book))
        opf = (
            opf[: package.end(1)]
            + ' xml:lang="%s"' % L.escape_attr(language)
            + opf[package.end(1) :]
        )

    if version.startswith("3") and not re.search(
        r"property\s*=\s*[\"']dcterms:modified", opf, re.I
    ):
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        opf = re.sub(
            r"</metadata>",
            '    <meta property="dcterms:modified">%s</meta>\n  </metadata>' % now,
            opf,
            count=1,
            flags=re.I,
        )
    elif upgraded and not re.search(
        r"property\s*=\s*[\"']dcterms:modified", opf, re.I
    ):
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        opf = re.sub(
            r"</metadata>",
            '    <meta property="dcterms:modified">%s</meta>\n  </metadata>' % now,
            opf,
            count=1,
            flags=re.I,
        )

    opf, legacy_count = convert_legacy_attrs(opf)

    cover_id = str((book.metadata or {}).get("cover_id") or "")
    if cover_id:
        opf, cover_count = ensure_item_property(opf, cover_id, "cover-image")
    else:
        cover_count = 0

    if opf != original:
        book.write_text(book.opf_path, opf)
        book._parse_opf()
        log_add(
            log,
            "[epub3] %s；转换 legacy 属性 %d 个，cover-image %d 个"
            % (
                "OPF 2.0 → 3.0" if upgraded else "补齐 EPUB3 必需元数据",
                legacy_count,
                cover_count,
            ),
        )
        return 1
    return 0


def _convert_nav_entries(book, entries, source_rel, nav_dir):
    out = []
    for entry in entries:
        src = str(entry.get("src") or "")
        href = ""
        if src:
            resolved = book.resolve(source_rel, src)
            if resolved:
                href = rel_href_from_dir(nav_dir, resolved[0], resolved[1])
        out.append(
            {
                "label": str(entry.get("label") or ""),
                "href": href,
                "children": _convert_nav_entries(
                    book, entry.get("children") or [], source_rel, nav_dir
                ),
            }
        )
    return out


def _nav_entries(book, nav_dir):
    ncx_items = book.manifest_by_type("application/x-dtbncx+xml")
    for item in ncx_items:
        resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
        if not resolved or not book.exists(resolved[0]):
            continue
        try:
            entries = L.parse_ncx(book.read_text(resolved[0]))
        except ET.ParseError:
            continue
        if entries:
            return _convert_nav_entries(book, entries, resolved[0], nav_dir)
    entries = []
    for doc in book.ordered_docs():
        entries.append(
            {
                "label": doc.title or first_heading(doc.text)
                or posixpath.basename(doc.rel),
                "href": rel_href_from_dir(nav_dir, doc.rel, ""),
                "children": [],
            }
        )
    return entries


def _render_nav_list(entries, indent=2):
    pad = " " * indent
    lines = [pad + "<ol>"]
    for entry in entries:
        label = L.escape_text(entry.get("label") or "…")
        href = entry.get("href") or ""
        if href:
            lines.append(
                '%s  <li><a href="%s">%s</a>'
                % (pad, L.escape_attr(href), label)
            )
        else:
            lines.append("%s  <li><span>%s</span>" % (pad, label))
        children = entry.get("children") or []
        if children:
            lines.append(_render_nav_list(children, indent + 4))
        lines.append("%s  </li>" % pad)
    lines.append(pad + "</ol>")
    return "\n".join(lines)


def _build_nav_xhtml(book, nav_rel) -> str:
    nav_dir = posixpath.dirname(nav_rel) or "."
    entries = _nav_entries(book, nav_dir)
    language = first_language(book) or L.canonical_lang(detect_book_script(book))
    if language.lower().startswith("zh"):
        title = "目录"
        guide = "导航"
    elif language.lower().startswith("ja"):
        title = "目次"
        guide = "ナビゲーション"
    else:
        title = "Contents"
        guide = "Guide"

    toc = _render_nav_list(entries) if entries else "    <ol></ol>"
    landmarks = []
    for doc in book.ordered_docs()[:1]:
        landmarks.append(
            '      <li><a epub:type="bodymatter" href="%s">%s</a></li>'
            % (L.escape_attr(rel_href_from_dir(nav_dir, doc.rel, "")), title)
        )
    landmarks_html = (
        "\n".join(landmarks) if landmarks else "      <li><span>%s</span></li>" % title
    )

    return """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="%s" lang="%s" xml:lang="%s">
<head>
  <meta charset="utf-8"/>
  <title>%s</title>
</head>
<body>
  <nav epub:type="toc" id="toc" role="doc-toc">
    <h1>%s</h1>
%s
  </nav>
  <nav epub:type="landmarks" id="landmarks" hidden="hidden">
    <h2>%s</h2>
    <ol>
%s
    </ol>
  </nav>
</body>
</html>
""" % (
        L.EPUB_NS,
        L.escape_attr(language),
        L.escape_attr(language),
        L.escape_text(title),
        L.escape_text(title),
        toc,
        L.escape_text(guide),
        landmarks_html,
    )


def ensure_nav(book: L.EpubBook, log) -> int:
    if book.opf_parse_error:
        log_add(log, "[nav] 跳过：OPF 不是良构 XML")
        return 0

    nav_item = book.nav_item()
    nav_rel = ""
    if nav_item:
        resolved = book.resolve(book.opf_path, str(nav_item.get("href") or ""))
        if resolved:
            nav_rel = resolved[0]
    if not nav_rel:
        nav_rel = (
            posixpath.join(book.opf_dir, "nav.xhtml")
            if book.opf_dir
            else "nav.xhtml"
        )

    need_generate = True
    if book.exists(nav_rel):
        try:
            text = book.read_text(nav_rel)
            ET.fromstring(text)
            normalized = text.replace("'", '"').lower()
            # Trust any existing navigation document; only rebuild a missing,
            # unparseable, or clearly non-navigation file.
            if "<nav" in normalized and (
                "toc" in normalized or "doc-toc" in normalized
            ):
                need_generate = False
        except (ET.ParseError, OSError):
            need_generate = True

    if need_generate:
        book.write_text(nav_rel, _build_nav_xhtml(book, nav_rel))
        log_add(log, "[nav] 生成 %s" % nav_rel)

    opf = book.opf_text
    original = opf
    href = rel_href(book.opf_path, nav_rel, "")
    if nav_item is None:
        ids = {str(item.get("id") or "") for item in book.manifest}
        item_id = "nav" if "nav" not in ids else "nav_epub"
        opf = re.sub(
            r"</manifest>",
            '    <item id="%s" href="%s" media-type="application/xhtml+xml" '
            'properties="nav"/>\n  </manifest>' % (item_id, L.escape_attr(href)),
            opf,
            count=1,
            flags=re.I,
        )
    else:
        props = str(nav_item.get("properties") or "").split()
        if "nav" not in props:
            opf, _count = ensure_item_property(
                opf, str(nav_item.get("id") or ""), "nav"
            )
    if opf != original:
        book.write_text(book.opf_path, opf)
        book._parse_opf()
        log_add(log, "[nav] 更新 manifest：%s" % href)
    if need_generate:
        book.reload_docs()
    return 1 if need_generate or opf != original else 0


# --- CSS ---------------------------------------------------------------------


def _css_files(book: L.EpubBook) -> list:
    files = []
    for item in book.manifest_by_type("text/css"):
        resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
        if resolved and book.exists(resolved[0]):
            files.append(resolved[0])
    for doc in book.docs.values():
        for link in doc.links:
            if link.get("attr") != "href":
                continue
            value = link.get("value") or ""
            if not value.lower().split("?")[0].endswith(".css"):
                continue
            target = book.resolve(doc.rel, value)
            if target and book.exists(target[0]) and target[0] not in files:
                files.append(target[0])
    return files


def _remove_css_rules(css: str, predicate):
    out = []
    removed = []
    index = 0
    length = len(css)
    while index < length:
        brace = css.find("{", index)
        if brace == -1:
            out.append(css[index:])
            break
        selector = css[index:brace]
        depth = 1
        cursor = brace + 1
        while cursor < length and depth:
            char = css[cursor]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
            cursor += 1
        body = css[brace + 1 : cursor - 1] if depth == 0 else css[brace + 1 :]
        if not selector.lstrip().startswith("@") and predicate(selector, body):
            removed.append(L.normalize_space(selector)[:120])
            index = cursor
        else:
            out.append(css[index:cursor])
            index = cursor
    return "".join(out), removed


def fix_css(book: L.EpubBook, log, docs_with_notes) -> int:
    pcalibre_used = any(
        'class="pcalibre' in doc.text or "class='pcalibre" in doc.text
        for doc in book.docs.values()
    )

    total_removed = 0
    for rel in _css_files(book):
        try:
            css = book.read_text(rel)
        except OSError:
            continue

        def bad(selector, body):
            selector_l = selector.lower()
            body_l = body.lower()
            if "attr(data-wr-footernote" in body_l:
                return True
            if "content" in body_l and "attr(data-" in body_l and (
                "footnote" in body_l or "footernote" in body_l
            ):
                return True
            if ".pcalibre1:hover" in selector_l:
                return True
            if ".pcalibre" in selector_l and not pcalibre_used:
                return True
            return False

        new_css, removed = _remove_css_rules(css, bad)
        if removed:
            book.write_text(rel, new_css)
            total_removed += len(removed)
            log_add(
                log,
                "[css] %s：删除 %d 条失效规则（%s）"
                % (rel, len(removed), "; ".join(removed[:3])),
            )

    if not docs_with_notes:
        return total_removed

    target = ""
    for rel in docs_with_notes:
        doc = book.docs.get(rel)
        if not doc:
            continue
        for link in doc.links:
            if link.get("attr") != "href":
                continue
            value = link.get("value") or ""
            if not value.lower().split("?")[0].endswith(".css"):
                continue
            resolved = book.resolve(rel, value)
            if resolved and book.exists(resolved[0]):
                target = resolved[0]
                break
        if target:
            break
    if not target:
        for item in book.manifest_by_type("text/css"):
            resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
            if resolved and book.exists(resolved[0]):
                target = resolved[0]
                break

    if target:
        css = book.read_text(target)
        if "epub-repair: footnotes" not in css:
            book.write_text(target, css.rstrip() + "\n\n" + FOOTNOTE_CSS)
            log_add(log, "[css] 追加注释样式：%s" % target)
        return total_removed + 1

    # No stylesheet at all: create one and link it from the documents.
    rel = (
        posixpath.join(book.opf_dir, "epub-repair.css")
        if book.opf_dir
        else "epub-repair.css"
    )
    book.write_text(rel, FOOTNOTE_CSS)
    opf = book.opf_text
    ids = {str(item.get("id") or "") for item in book.manifest}
    item_id = "epub_repair_css"
    suffix = 2
    while item_id in ids:
        item_id = "epub_repair_css%d" % suffix
        suffix += 1
    href = rel_href(book.opf_path, rel, "")
    opf = re.sub(
        r"</manifest>",
        '    <item id="%s" href="%s" media-type="text/css"/>\n  </manifest>'
        % (item_id, L.escape_attr(href)),
        opf,
        count=1,
        flags=re.I,
    )
    book.write_text(book.opf_path, opf)
    book._parse_opf()

    for doc_rel in docs_with_notes:
        doc = book.docs.get(doc_rel)
        if not doc:
            continue
        link_href = rel_href(doc_rel, rel, "")
        link = '<link rel="stylesheet" type="text/css" href="%s"/>' % L.escape_attr(
            link_href
        )
        if link_href in doc.text:
            continue
        text = re.sub(
            r"</head>", "  %s\n</head>" % link, doc.text, count=1, flags=re.I
        )
        book.write_text(doc_rel, text)
    book.reload_docs()
    log_add(log, "[css] 新建 epub-repair.css 并链接到 %d 个文档" % len(docs_with_notes))
    return total_removed + 1


# --- titles / language / metadata -------------------------------------------


def fix_titles(book: L.EpubBook, log) -> int:
    title_map = {}
    ncx_items = book.manifest_by_type("application/x-dtbncx+xml")
    for item in ncx_items:
        resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
        if not resolved or not book.exists(resolved[0]):
            continue
        try:
            entries = L.parse_ncx(book.read_text(resolved[0]))
        except ET.ParseError:
            continue
        for entry in L.flatten_ncx(entries):
            target = book.resolve(resolved[0], entry.get("src") or "")
            if not target:
                continue
            label = entry.get("label") or ""
            parent = entry.get("parent") or ""
            if re.fullmatch(r"\d+", label) and parent:
                label = parent
            if label and target[0] not in title_map:
                title_map[target[0]] = label
        break

    changed = 0
    for doc in book.ordered_docs():
        title = doc.title.strip()
        if title and not re.fullmatch(r"\d+", title):
            continue
        candidate = title_map.get(doc.rel) or first_heading(doc.text)
        if not candidate or candidate == title:
            continue
        new_text, count = re.subn(
            r"(<title\b[^>]*>).*?(</title\s*>)",
            lambda m: m.group(1) + L.escape_text(candidate) + m.group(2),
            doc.text,
            count=1,
            flags=re.S | re.I,
        )
        if count:
            book.write_text(doc.rel, new_text)
            changed += 1
            log_add(log, "[titles] %s：%r → %r" % (doc.rel, title, candidate))
    if changed:
        book.reload_docs()
    return changed


def fix_language(book: L.EpubBook, log, force: bool = False) -> int:
    script = detect_book_script(book)
    if script not in ("zh", "ja", "ko"):
        return 0
    current = first_language(book)
    new_language = L.canonical_lang(script, current)
    changed = 0

    if force or not L.lang_matches(script, current):
        opf = book.opf_text
        if re.search(r"<dc:language\b", opf, re.I):
            opf = re.sub(
                r"(<dc:language\b[^>]*>).*?(</dc:language\s*>)",
                lambda m: m.group(1) + L.escape_text(new_language) + m.group(2),
                opf,
                count=1,
                flags=re.S | re.I,
            )
        else:
            opf = re.sub(
                r"</metadata>",
                "    <dc:language>%s</dc:language>\n  </metadata>"
                % L.escape_text(new_language),
                opf,
                count=1,
                flags=re.I,
            )
        if opf != book.opf_text:
            book.write_text(book.opf_path, opf)
            book._parse_opf()
            changed += 1
            log_add(log, "[language] OPF dc:language：%r → %r" % (current, new_language))

    for doc in list(book.docs.values()):
        if doc.script and doc.script != script:
            continue
        if doc.lang and L.lang_matches(doc.script or script, doc.lang):
            continue
        new_text = set_html_lang(doc.text, new_language)
        if new_text != doc.text:
            book.write_text(doc.rel, new_text)
            changed += 1
            log_add(
                log,
                "[language] %s：lang %r → %r"
                % (doc.rel, doc.lang, new_language),
            )
    if changed:
        book.reload_docs()
    return changed


def fix_metadata(book: L.EpubBook, log) -> int:
    if book.opf_parse_error:
        log_add(log, "[metadata] 跳过：OPF 不是良构 XML")
        return 0
    opf = book.opf_text
    original = opf
    metadata = book.metadata or {}

    if not (metadata.get("titles") or []):
        fallback = posixpath.splitext(posixpath.basename(book.path))[0] or "Untitled"
        opf = re.sub(
            r"</metadata>",
            "    <dc:title>%s</dc:title>\n  </metadata>" % L.escape_text(fallback),
            opf,
            count=1,
            flags=re.I,
        )
        log_add(log, "[metadata] 补 dc:title：%r" % fallback)

    if not (metadata.get("languages") or []):
        language = L.canonical_lang(detect_book_script(book)) or "en"
        opf = re.sub(
            r"</metadata>",
            "    <dc:language>%s</dc:language>\n  </metadata>" % L.escape_text(language),
            opf,
            count=1,
            flags=re.I,
        )
        log_add(log, "[metadata] 补 dc:language：%r" % language)

    if not (metadata.get("identifiers") or []):
        identifier = "urn:uuid:%s" % uuid.uuid4()
        opf = re.sub(
            r"</metadata>",
            '    <dc:identifier id="uuid_id">%s</dc:identifier>\n  </metadata>'
            % L.escape_text(identifier),
            opf,
            count=1,
            flags=re.I,
        )
        log_add(log, "[metadata] 补 dc:identifier：%s" % identifier)

    if not metadata.get("modified"):
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if not re.search(r"property\s*=\s*[\"']dcterms:modified", opf, re.I):
            opf = re.sub(
                r"</metadata>",
                '    <meta property="dcterms:modified">%s</meta>\n  </metadata>' % now,
                opf,
                count=1,
                flags=re.I,
            )
            log_add(log, "[metadata] 补 dcterms:modified")

    if opf != original:
        book.write_text(book.opf_path, opf)
        book._parse_opf()
        return 1
    return 0


# --- packaging ---------------------------------------------------------------


def write_epub(book: L.EpubBook, output_path: str) -> None:
    output_dir = os.path.dirname(os.path.abspath(output_path))
    os.makedirs(output_dir, exist_ok=True)
    tmp_path = output_path + ".tmp"
    entries = []
    base = book.tmpdir or ""
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in L.SKIP_DIRS]
        for name in files:
            if name in L.SKIP_FILES:
                continue
            rel = os.path.relpath(os.path.join(root, name), base).replace(os.sep, "/")
            if rel == "mimetype":
                continue
            entries.append(rel)
    entries.sort(key=lambda p: (0 if p == "META-INF/container.xml" else 1, p))

    with zipfile.ZipFile(tmp_path, "w") as archive:
        info = zipfile.ZipInfo("mimetype", date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_STORED
        archive.writestr(info, b"application/epub+zip")
        for rel in entries:
            source = book.zip_infos.get(rel)
            date_time = source.date_time if source else (1980, 1, 1, 0, 0, 0)
            info = zipfile.ZipInfo(rel, date_time=date_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, book.read_bytes(rel))
    os.replace(tmp_path, output_path)


# --- CLI ---------------------------------------------------------------------


def parse_fixes(value: str):
    keys = {part.strip() for part in value.split(",") if part.strip()}
    result = set()
    if "safe" in keys:
        result |= set(SAFE_FIXES)
        keys.discard("safe")
    if "all" in keys:
        result |= set(ALL_FIXES)
        keys.discard("all")
    unknown = keys - set(ALL_FIXES)
    if unknown:
        raise SystemExit("未知修复项：%s\n可用：%s" % (", ".join(sorted(unknown)), ", ".join(ALL_FIXES)))
    result |= keys
    return result


def default_output(input_path: str) -> str:
    stem, ext = os.path.splitext(input_path)
    return "%s（修复版）%s" % (stem, ext)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="保守地修复 EPUB 注释、EPUB3 结构与打包问题。"
    )
    parser.add_argument("epub", help="输入 .epub 文件（只读）")
    parser.add_argument("-o", "--output", help="输出文件（默认：原名（修复版）.epub）")
    parser.add_argument(
        "--fix",
        default="safe",
        help="safe（默认）、all，或逗号分隔的修复项：%s" % ", ".join(ALL_FIXES),
    )
    parser.add_argument("--notes-title", default="", help="注释区标题，如“本节注释”")
    parser.add_argument(
        "--remove-pages",
        default="",
        help="逗号分隔的页面 href，显式从 manifest/spine 删除（例如广告页）",
    )
    parser.add_argument(
        "--remove-ads",
        action="store_true",
        help="删除高置信广告/重复页；默认只打印计划，执行需加 --yes",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="配合 --remove-ads 执行删除（默认只预览计划）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只报告将改什么，不写文件")
    parser.add_argument("--force", action="store_true", help="允许覆盖已存在的输出文件")
    parser.add_argument("--verbose", action="store_true", help="打印每条改动")
    args = parser.parse_args(argv)

    if not os.path.isfile(args.epub):
        print("错误：文件不存在：%s" % args.epub, file=sys.stderr)
        return 2

    fixes = parse_fixes(args.fix)
    # Splitting is safest after undeclared HTML entities are normalized to
    # numeric references, so every split part is well-formed XML.
    if "split" in fixes:
        fixes.add("entities")
    # Standard noteref/aside markup needs the EPUB3 namespace, a nav document,
    # and an EPUB3 package; asking for footnotes alone should still produce a
    # usable book rather than invalid semantics.
    if "footnotes" in fixes:
        fixes.update({"epub3", "nav"})
    if "endnotes" in fixes:
        fixes.update({"epub3", "nav"})
    if "note-icons" in fixes:
        fixes.update({"epub3", "nav"})
    output_path = os.path.abspath(args.output or default_output(args.epub))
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

    log = []
    try:
        book = L.EpubBook(input_path).open()
    except L.EpubError as exc:
        print("错误：%s" % exc, file=sys.stderr)
        return 2

    try:
        if book.encryption:
            print(
                "错误：检测到 META-INF/encryption.xml，文件可能受 DRM 保护。\n"
                "本技能不会破解 DRM，已停止。",
                file=sys.stderr,
            )
            return 2

        before = L.Analyzer(book)
        before_counts = dict(before.counts)
        docs_with_notes = []
        pages = [
            part.strip()
            for part in args.remove_pages.split(",")
            if part.strip()
        ]

        if args.remove_ads:
            plan = before.removal_plan
            print("# 广告/重复页候选")
            print("")
            if plan.get("remove"):
                for rel in plan["remove"]:
                    score = plan["scores"].get(rel)
                    reason = plan["reasons"].get(rel, "重复页")
                    score_text = "（score=%.2f）" % score if score is not None else ""
                    print("- `%s`%s：%s" % (rel, score_text, reason))
                print("")
                print("建议命令：%s" % plan.get("command", ""))
            else:
                print("没有高置信广告/重复页候选。")
            print("")
            if not args.yes:
                print("未删除；确认后加 --yes。")
                return 0
            if args.dry_run:
                print("--dry-run：未写出文件。")
                return 0
            pages.extend(plan.get("remove_hrefs", plan.get("remove", [])))

        pages = sorted(set(pages))
        if pages:
            remove_pages(book, pages, log)

        if "encoding" in fixes:
            fix_encoding(book, log)
        if "entities" in fixes:
            fix_entities(book, log)
        if "split" in fixes:
            fix_split(book, log)
        if "cjk-spaces" in fixes:
            fix_cjk_spaces(book, log)
        if "pdf-artifacts" in fixes:
            fix_pdf_artifacts(book, log)
        if "resources" in fixes:
            fix_resources(book, log)
        if "footnotes" in fixes:
            docs_with_notes += fix_footnotes(book, log, args.notes_title)
        if "endnotes" in fixes:
            docs_with_notes += fix_endnotes(book, log)
        if "note-icons" in fixes:
            docs_with_notes += fix_note_icons(book, log)
        docs_with_notes = sorted(set(docs_with_notes))
        if "epub3" in fixes or "nav" in fixes:
            ensure_epub_namespace(book, log)
        if "epub3" in fixes:
            upgrade_opf(book, log)
        if "nav" in fixes or "epub3" in fixes:
            ensure_nav(book, log)
        if "cover" in fixes:
            fix_cover(book, log)
        if "css" in fixes:
            fix_css(book, log, docs_with_notes)
        if "titles" in fixes:
            fix_titles(book, log)
        if "language" in fixes:
            fix_language(book, log)
        if "metadata" in fixes:
            fix_metadata(book, log)

        after = L.Analyzer(book)
        after_counts = dict(after.counts)

        def _counts_line(label, counts):
            return (
                "%s：私有注释 %d / 编号注释 %d / 内联注释 %d / 注图标 %d / "
                "广告页 %d / 中文空格 %d / PDF痕迹 %d / noteref %d / footnote %d"
                % (
                    label,
                    counts.get("private_notes", 0),
                    counts.get("endnote_links", 0),
                    counts.get("inline_notes", 0),
                    counts.get("note_icons", 0),
                    counts.get("ad_pages", 0),
                    counts.get("cjk_spaces", 0),
                    counts.get("pdf_artifacts", 0),
                    counts.get("noterefs", 0),
                    counts.get("footnotes", 0),
                )
            )

        print("# EPUB 修复：%s" % os.path.basename(input_path))
        print("")
        print(_counts_line("修复前", before_counts))
        print(_counts_line("修复后", after_counts))
        print("")
        if log:
            print("## 改动")
            print("")
            shown = log if args.verbose else log[:40]
            for line in shown:
                print("- %s" % line)
            if not args.verbose and len(log) > 40:
                print("- …另有 %d 条，用 --verbose 查看。" % (len(log) - 40))
        else:
            print("没有可执行的改动。")
        print("")

        if args.dry_run:
            print("## 结果")
            print("")
            print("--dry-run：未写出文件。")
            return 0

        if not log:
            print("未生成新文件（无需修复）。")
            return 0

        write_epub(book, output_path)
        print("## 输出")
        print("")
        print("- 文件：%s" % output_path)
        print("- 大小：%s" % L.human_size(os.path.getsize(output_path)))
        book.close()

        # Re-open the produced file and report the final state.
        try:
            with L.EpubBook(output_path) as fixed_book:
                final = L.Analyzer(fixed_book)
                final_counts = final.counts
                remaining = [
                    f for f in final.visible_findings("deep") if f.severity == "error"
                ]
                print(
                    "- 成品复查：私有注释 %d / noteref %d / footnote %d；剩余 error %d"
                    % (
                        final_counts["private_notes"],
                        final_counts["noterefs"],
                        final_counts["footnotes"],
                        len(remaining),
                    )
                )
                if remaining:
                    print("")
                    print("剩余 error（未自动修复，需人工判断）：")
                    for finding in remaining[:10]:
                        print(
                            "  - `%s` ×%d：%s"
                            % (finding.code, finding.count, finding.message)
                        )
        except L.EpubError as exc:
            print("- 成品复查失败：%s" % exc)
        return 0
    except Exception as exc:  # noqa: BLE001 - keep the CLI from dumping a traceback
        print("修复失败：%s: %s" % (type(exc).__name__, exc), file=sys.stderr)
        return 1
    finally:
        book.close()


if __name__ == "__main__":
    raise SystemExit(main())
