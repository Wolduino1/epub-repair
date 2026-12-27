#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only spot-check of a repaired EPUB against its source.

Usage:
    python3 spotcheck_epub.py book.epub "book（修复版）.epub"
    python3 spotcheck_epub.py book.epub "book（修复版）.epub" --fix cjk-spaces,cover
    python3 spotcheck_epub.py book.epub "book（修复版）.epub" --fix auto --samples 3

The script never writes to either file. It samples a few real locations for
each content-level fix group that was applied and prints before/after evidence
plus residual counts. Exit code 0 = all sampled checks passed, 1 = anomaly,
2 = could not run (bad file/arguments).
"""

from __future__ import annotations

import argparse
import os
import posixpath
import re
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import epub_lib as L  # noqa: E402


SPOT_GROUPS = [
    "cjk-spaces",
    "pdf-artifacts",
    "footnotes",
    "endnotes",
    "note-icons",
    "cover",
    "encoding",
    "pages",
    "split",
    "convert",
]

GROUP_ALIASES = {
    "ads": "pages",
    "remove-pages": "pages",
    "script-conversion": "convert",
}

STRUCTURAL_GROUPS = {
    "epub3",
    "nav",
    "css",
    "titles",
    "language",
    "entities",
    "resources",
    "metadata",
    "packaging",
}

PDF_CATEGORIES = ("dash", "ellipsis", "punct", "middot", "quotes")
PDF_CATEGORY_LABELS = {
    "dash": "破折号",
    "ellipsis": "省略号",
    "punct": "ASCII 标点",
    "middot": "间隔号",
    "quotes": "引号",
}

NOTE_HEADING_RE = re.compile(r">\s*注释\s*<")
NOTE_P_RE = re.compile(r"<p\b[^>]*>(.*?)</p\s*>", re.S | re.I)
NOTE_LEAD_RE = re.compile(
    r"^\s*(?:<a\b[^>]*>\s*</a>\s*)*"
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
LATIN_WORD_GAP_RE = re.compile(r"[A-Za-z]{2,} [A-Za-z]{2,}")
AMBIGUOUS_PUNCT_RE = re.compile(r"[!?！？](?:[ \t ]*[!?！？])+")
TAG_OPEN_RE = re.compile(r"<([A-Za-z][\w:.-]*)\b([^>]*)>", re.S)
LINK_OPEN_RE = re.compile(r"<a\b([^>]*)>", re.I)


def _snippet(text: str, limit: int = 44) -> str:
    value = re.sub(r"\s+", " ", text or "").strip().replace("`", "'")
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


def _plain(text: str) -> str:
    return L.normalize_space(L.strip_tags(text or ""))


def _is_utf8(encoding: str) -> bool:
    return (encoding or "").lower().replace("_", "-") in (
        "utf-8",
        "utf8",
        "ascii",
        "us-ascii",
    )


def _text_nodes(markup: str):
    for part in L.TAG_SPLIT_RE.split(markup or ""):
        if part and not part.startswith("<"):
            yield part


def _iter_doc_texts(book: L.EpubBook):
    for doc in book.ordered_docs():
        yield doc.rel, doc.text


def _common_doc_pairs(src: L.EpubBook, dst: L.EpubBook):
    dst_docs = {doc.rel: doc for doc in dst.ordered_docs()}
    for doc in src.ordered_docs():
        target = dst_docs.get(doc.rel)
        if target is not None:
            yield doc, target


def _count_cjk_common(src: L.EpubBook, dst: L.EpubBook, which: str) -> int:
    total = 0
    for src_doc, dst_doc in _common_doc_pairs(src, dst):
        doc = src_doc if which == "src" else dst_doc
        total += L.count_cjk_cjk_spaces(doc.text)
    return total


def _pdf_counts_common(src: L.EpubBook, dst: L.EpubBook, which: str):
    totals = {key: 0 for key in PDF_CATEGORIES}
    for src_doc, dst_doc in _common_doc_pairs(src, dst):
        doc = src_doc if which == "src" else dst_doc
        counts = L.pdf_artifact_counts_markup(doc.text)
        for key in PDF_CATEGORIES:
            totals[key] += counts.get(key, 0)
    return totals


def _element_by_id(text: str, elem_id: str):
    for match in TAG_OPEN_RE.finditer(text or ""):
        attrs = L.parse_attrs(match.group(2))
        if attrs.get("id") != elem_id:
            continue
        tag = match.group(1).lower()
        if match.group(0).rstrip().endswith("/>") or tag in (
            "img",
            "br",
            "hr",
            "meta",
            "link",
        ):
            return tag, ""
        start = match.end()
        close = re.search(r"</%s\s*>" % re.escape(tag), text[start:], re.I)
        if close:
            return tag, text[start : start + close.start()]
    return "", ""


def _find_footnote_with_text(book: L.EpubBook, key: str):
    key = (key or "").strip()
    if not key:
        return None
    for doc in book.ordered_docs():
        for note in doc.footnotes:
            tag, inner = _element_by_id(doc.text, note["id"])
            if not inner:
                continue
            plain = _plain(inner)
            if key in plain:
                return doc.rel, note["id"], plain
    return None


def _find_noteref_to(book: L.EpubBook, target_rel: str, anchor: str):
    for doc in book.ordered_docs():
        for ref in doc.noterefs:
            resolved = book.resolve(doc.rel, ref.get("href") or "")
            if resolved and resolved[0] == target_rel and resolved[1] == anchor:
                return doc.rel, ref
    return None


def _has_backlink(
    book: L.EpubBook,
    note_rel: str,
    inner: str,
    ref_doc_rel: str,
    ref_id: str,
) -> bool:
    if not ref_id:
        return False
    for match in LINK_OPEN_RE.finditer(inner or ""):
        attrs = L.parse_attrs(match.group(1))
        href = attrs.get("href") or ""
        resolved = book.resolve(note_rel, href)
        if resolved and resolved[0] == ref_doc_rel and resolved[1] == ref_id:
            return True
    return False


def _count_ambiguous_text(text: str) -> int:
    total = 0
    for node in _text_nodes(text):
        total += len(AMBIGUOUS_PUNCT_RE.findall(node))
    return total


def _count_ambiguous_common(src: L.EpubBook, dst: L.EpubBook, which: str) -> int:
    total = 0
    for src_doc, dst_doc in _common_doc_pairs(src, dst):
        doc = src_doc if which == "src" else dst_doc
        total += _count_ambiguous_text(doc.text)
    return total


# --- per-group checks --------------------------------------------------------


def check_cjk_spaces(src: L.EpubBook, dst: L.EpubBook, samples: int):
    src_count = _count_cjk_common(src, dst, "src")
    dst_count = _count_cjk_common(src, dst, "dst")
    lines = ["- 残留：中文词间空格 %d → %d" % (src_count, dst_count)]
    ok = dst_count == 0
    dst_texts = dict(_iter_doc_texts(dst))

    found = 0
    for rel, text in _iter_doc_texts(src):
        if found >= samples:
            break
        if rel not in dst_texts:
            continue
        for node in _text_nodes(text):
            match = L.CJK_CJK_SPACE_RE.search(node)
            if not match:
                continue
            start = max(0, match.start() - 24)
            end = min(len(node), match.end() + 56)
            before = node[start:end].strip()
            doc_text = dst_texts.get(rel, "")
            candidates = [
                L.clean_pdf_artifacts(before),
                L.clean_cjk_spaces(before),
            ]
            after = ""
            present = False
            for candidate in candidates:
                if candidate and candidate != before and candidate in doc_text:
                    after = candidate
                    present = True
                    break
            if not after:
                after = L.clean_cjk_spaces(before)
            if not present:
                ok = False
            lines.append("- 样本 %d：`%s`" % (found + 1, rel))
            lines.append("  - 修复前：`%s`" % _snippet(before))
            lines.append("  - 修复后：`%s`" % _snippet(after))
            lines.append("  - 成品中存在：%s" % ("是" if present else "否（异常）"))
            found += 1
            break
    if not found:
        lines.append("- 未找到“汉字 空格 汉字”样本")
        if src_count > 0:
            ok = False

    for rel, text in _iter_doc_texts(src):
        for node in _text_nodes(text):
            match = LATIN_WORD_GAP_RE.search(node)
            if not match:
                continue
            start = max(0, match.start() - 4)
            end = min(len(node), match.end() + 4)
            frag = node[start:end]
            preserved = frag in dst_texts.get(rel, "")
            if not preserved:
                ok = False
            lines.append(
                "- 英文空格保留：`%s` %s"
                % (_snippet(frag), "未改动" if preserved else "被改动（异常）")
            )
            break
        else:
            continue
        break
    return ok, lines


def _changed_categories(before: str, after: str):
    c_before = L.pdf_artifact_counts_markup(before)
    c_after = L.pdf_artifact_counts_markup(after)
    changed = []
    for key in PDF_CATEGORIES:
        drop = c_before.get(key, 0) - c_after.get(key, 0)
        if drop > 0:
            changed.append((drop, key))
    changed.sort(reverse=True)
    return [key for _drop, key in changed]


def check_pdf_artifacts(src: L.EpubBook, dst: L.EpubBook, samples: int):
    src_counts = _pdf_counts_common(src, dst, "src")
    dst_counts = _pdf_counts_common(src, dst, "dst")
    src_total = sum(src_counts.values())
    dst_total = sum(dst_counts.values())
    lines = ["- 残留：PDF 转换痕迹 %d → %d" % (src_total, dst_total)]
    if dst_total:
        detail = "、".join(
            "%s %d" % (PDF_CATEGORY_LABELS[key], dst_counts[key])
            for key in PDF_CATEGORIES
            if dst_counts[key]
        )
        lines.append("  - 残留明细：%s" % detail)
    ok = dst_total == 0
    dst_texts = dict(_iter_doc_texts(dst))

    found = 0
    for rel, text in _iter_doc_texts(src):
        if found >= samples:
            break
        if rel not in dst_texts:
            continue
        for node in _text_nodes(text):
            if found >= samples:
                break
            cleaned = L.clean_pdf_artifacts(node)
            if cleaned == node:
                continue
            index = 0
            limit = min(len(node), len(cleaned))
            while index < limit and node[index] == cleaned[index]:
                index += 1
            start = max(0, index - 12)
            end = index + 26
            before = node[start:end].strip()
            after = cleaned[start:end].strip()
            categories = _changed_categories(before, after)
            label = PDF_CATEGORY_LABELS.get(
                categories[0] if categories else "", "混合"
            )
            present = bool(after) and after in dst_texts.get(rel, "")
            if not present:
                ok = False
            lines.append(
                "- 样本 %d：`%s`（%s）" % (found + 1, rel, label)
            )
            lines.append("  - 修复前：`%s`" % _snippet(before))
            lines.append("  - 修复后：`%s`" % _snippet(after))
            lines.append("  - 成品中存在：%s" % ("是" if present else "否（异常）"))
            found += 1
    if not found:
        if src_total:
            ok = False
            lines.append("- 未能在正文文本节点中抽取到样本（异常）")
        else:
            lines.append("- 源文件没有 PDF 转换痕迹")

    src_amb = _count_ambiguous_common(src, dst, "src")
    dst_amb = _count_ambiguous_common(src, dst, "dst")
    if src_amb or dst_amb:
        preserved = dst_amb >= src_amb
        if not preserved:
            ok = False
        lines.append(
            "- 受保护符号（`!!`/`？！`/`！?` 等）：%s（源文件 %d 处，成品 %d 处）"
            % ("保持不变" if preserved else "被改动（异常）", src_amb, dst_amb)
        )
    return ok, lines


def check_footnotes(src: L.EpubBook, dst: L.EpubBook, samples: int):
    src_private = sum(doc.private_count for doc in src.ordered_docs())
    dst_private = sum(doc.private_count for doc in dst.ordered_docs())
    lines = ["- 残留：私有属性注释 %d → %d" % (src_private, dst_private)]
    if dst_private:
        lines.append("  - 仍有私有属性注释，可能属于“仅报告、未自动改写”的类型")
    if not src_private:
        lines.append("- 源文件没有私有属性注释，无需抽查")
        return True, lines

    verified = 0
    failures = 0
    for doc in src.ordered_docs():
        if verified + failures >= samples:
            break
        for note in doc.private_notes:
            if verified + failures >= samples:
                break
            raw = str(note.get("text") or "")
            key = _plain(raw)
            if len(key) < 4:
                continue
            hit = _find_footnote_with_text(dst, key[:16])
            if hit is None:
                failures += 1
                lines.append(
                    "- 未找到修复后的注释：源 `%s` 注释 `%s`"
                    % (doc.rel, _snippet(key, 24))
                )
                continue
            note_rel, note_id, plain = hit
            ref = _find_noteref_to(dst, note_rel, note_id)
            if ref is None:
                failures += 1
                lines.append(
                    "- 异常：注释 `%s#%s` 没有 noteref 指向它"
                    % (note_rel, note_id)
                )
                continue
            ref_rel, noteref = ref
            note_doc = dst.docs.get(note_rel)
            _, note_inner = (
                _element_by_id(note_doc.text, note_id) if note_doc else ("", "")
            )
            backlink = _has_backlink(
                dst, note_rel, note_inner, ref_rel, noteref.get("id") or ""
            )
            verified += 1
            lines.append(
                "- 样本 %d：`%s` 注释 %s"
                % (verified, doc.rel, _snippet(key, 22))
            )
            lines.append(
                "  - 链接：`%s`（%s）→ `%s#%s`"
                % (ref_rel, _snippet(noteref.get("text") or "注", 12), note_rel, note_id)
            )
            lines.append("  - 注释文本：%s" % _snippet(plain, 26))
            lines.append("  - 回链：%s" % ("有" if backlink else "无"))
    if verified == 0 and failures == 0:
        lines.append("- 未抽取到可核对的私有注释样本")
        return False, lines
    ok = failures == 0 and verified > 0
    return ok, lines


def _source_endnotes(book: L.EpubBook):
    notes = []
    for doc in book.ordered_docs():
        headings = list(NOTE_HEADING_RE.finditer(doc.text))
        if not headings:
            continue
        start = headings[-1].end()
        for match in NOTE_P_RE.finditer(doc.text, start):
            inner = match.group(1)
            lead = NOTE_LEAD_RE.match(inner)
            if not lead:
                continue
            text = _plain(inner[lead.end() :])
            if len(text) >= 4:
                notes.append((doc.rel, int(lead.group(2)), text))
    return notes


def check_endnotes(src: L.EpubBook, dst: L.EpubBook, samples: int):
    src_a = L.Analyzer(src)
    dst_a = L.Analyzer(dst)
    residual_issue = dst_a.issues.get("NOTE-NUMBERED-TOP")
    residual = residual_issue.count if residual_issue else 0
    src_issue = src_a.issues.get("NOTE-NUMBERED-TOP")
    src_broken = src_issue.count if src_issue else 0
    lines = [
        "- 残留：指向章节顶部的编号注释链接 %d → %d" % (src_broken, residual)
    ]
    if residual_issue:
        lines.append("  - 仍有未重定向的链接（可能是部分匹配，见修复日志）")
    notes = _source_endnotes(src)
    if not notes:
        lines.append("- 源文件没有找到“注释”区的编号注释")
        return src_broken == 0, lines

    verified = 0
    failures = 0
    for rel, number, text in notes:
        if verified + failures >= samples:
            break
        hit = _find_footnote_with_text(dst, text[:16])
        if hit is None:
            failures += 1
            lines.append(
                "- 未找到修复后的编号注释 [%d]：`%s`"
                % (number, _snippet(text, 24))
            )
            continue
        note_rel, note_id, plain = hit
        ref = _find_noteref_to(dst, note_rel, note_id)
        if ref is None:
            failures += 1
            lines.append(
                "- 异常：注释 `%s#%s` 没有正文链接指向它" % (note_rel, note_id)
            )
            continue
        ref_rel, noteref = ref
        # Body link text should carry the same number.
        link_text = _plain(noteref.get("text") or "")
        if str(number) not in link_text:
            failures += 1
            lines.append(
                "- 异常：编号 [%d] 的正文链接文字是 `%s`"
                % (number, _snippet(link_text, 12))
            )
            continue
        verified += 1
        lines.append(
            "- 样本 %d：`%s` 编号 [%d]" % (verified, rel, number)
        )
        lines.append("  - 正文链接：`%s`（%s）" % (ref_rel, _snippet(link_text, 12)))
        lines.append(
            "  - 注释目标：`%s#%s` `<aside>`，文本 %s"
            % (note_rel, note_id, _snippet(plain, 24))
        )
    if verified == 0 and failures == 0:
        lines.append("- 未抽取到可核对的编号注释样本")
        return False, lines
    ok = failures == 0 and verified > 0
    if src_broken == 0 and verified == 0:
        ok = True
    return ok, lines


def check_note_icons(src: L.EpubBook, dst: L.EpubBook, samples: int):
    src_a = L.Analyzer(src)
    dst_a = L.Analyzer(dst)
    src_icons = src_a.counts.get("note_icons", 0)
    dst_icons = dst_a.counts.get("note_icons", 0)
    lines = ["- 残留：独立的“注”图片图标 %d → %d" % (src_icons, dst_icons)]
    if src_icons == 0:
        lines.append("- 源文件没有独立的“注”图片图标，无需抽查")
        return True, lines

    verified = 0
    failures = 0
    for doc in src.ordered_docs():
        lists = list(OL_NOTE_RE.finditer(doc.text))
        icons = [
            match
            for match in SUP_ICON_RE.finditer(doc.text)
            if not L.inside_anchor(doc.text, match.start())
        ]
        if not icons:
            continue
        if len(lists) != len(icons):
            failures += 1
            lines.append(
                "- 异常：`%s` 注图标 %d 个、内联注释 %d 个，数量不一致"
                % (doc.rel, len(icons), len(lists))
            )
            continue
        for index in range(min(len(lists), max(0, samples - verified - failures))):
            note_text = _plain(lists[index].group(3))
            if len(note_text) < 2:
                continue
            hit = _find_footnote_with_text(dst, note_text[:16])
            if hit is None:
                failures += 1
                lines.append(
                    "- 未找到修复后的内联注释：`%s` 第 %d 个 `%s`"
                    % (doc.rel, index + 1, _snippet(note_text, 20))
                )
                continue
            note_rel, note_id, plain = hit
            ref = _find_noteref_to(dst, note_rel, note_id)
            if ref is None:
                failures += 1
                lines.append(
                    "- 异常：内联注释 `%s#%s` 没有“注”链接指向它"
                    % (note_rel, note_id)
                )
                continue
            ref_rel, noteref = ref
            verified += 1
            lines.append(
                "- 样本 %d：`%s` 第 %d 个“注”图标" % (verified, doc.rel, index + 1)
            )
            lines.append(
                "  - 链接：`%s`（%s）→ `%s#%s`"
                % (ref_rel, _snippet(noteref.get("text") or "注", 8), note_rel, note_id)
            )
            lines.append("  - 注释文本：%s" % _snippet(plain, 26))
        if verified + failures >= samples:
            break
    if verified == 0 and failures == 0:
        lines.append("- 未抽取到可核对的注图标样本")
        return False, lines
    ok = failures == 0 and verified > 0 and dst_icons == 0
    return ok, lines


def _spine_rels(book: L.EpubBook):
    out = []
    for idref in book.spine:
        item = book.manifest_item(idref)
        if item is None:
            continue
        resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
        if resolved and book.exists(resolved[0]):
            out.append(resolved[0])
    return out


def _cover_state(book: L.EpubBook):
    meta_id = str((book.metadata or {}).get("cover_id") or "").strip()
    legacy_ok = L.has_legacy_cover_meta(book)
    declared = L.declared_cover_item(book)
    declared_id = str(declared.get("id") or "") if declared else ""
    prop_ids = [
        str(item.get("id") or "")
        for item in book.manifest
        if "cover-image" in str(item.get("properties") or "").split()
    ]
    declared_rel = ""
    if declared is not None:
        resolved = book.resolve(book.opf_path, str(declared.get("href") or ""))
        if resolved:
            declared_rel = resolved[0]
    meta_rel = ""
    if legacy_ok:
        item = book.manifest_item(meta_id)
        resolved = book.resolve(book.opf_path, str(item.get("href") or "")) if item else None
        if resolved:
            meta_rel = resolved[0]
    image_rel = declared_rel or meta_rel
    page_rel = ""
    page_index = -1
    if image_rel:
        for index, rel in enumerate(_spine_rels(book)):
            doc = book.docs.get(rel)
            if doc is None:
                continue
            refs = L._doc_image_refs(book, rel, doc.text)
            if refs and refs[0][0] == image_rel:
                page_rel = rel
                page_index = index
                break
    return {
        "meta_id": meta_id,
        "legacy_ok": legacy_ok,
        "declared_id": declared_id,
        "prop_ids": sorted(prop_ids),
        "declared_rel": declared_rel,
        "meta_rel": meta_rel,
        "image_rel": image_rel,
        "page": page_rel,
        "page_index": page_index,
        "version": book.version,
    }


def check_cover(src: L.EpubBook, dst: L.EpubBook, samples: int):
    del src, samples
    state = _cover_state(dst)
    lines = []
    ok = True
    if state["legacy_ok"]:
        lines.append(
            "- `<meta name=\"cover\">`：`%s` → %s"
            % (state["meta_id"], _snippet(state["meta_rel"], 40))
        )
    else:
        ok = False
        lines.append("- 异常：缺少有效的 `<meta name=\"cover\">`")
    if state["declared_id"] or state["prop_ids"]:
        lines.append(
            "- 封面声明：item id `%s`，cover-image 属性 `%s`"
            % (state["declared_id"] or "无", ", ".join(state["prop_ids"]) or "无")
        )
    else:
        lines.append("- 封面声明：无封面图片 item")
    if state["legacy_ok"] and state["declared_rel"] and state["meta_rel"] != state["declared_rel"]:
        ok = False
        lines.append(
            "- 异常：封面元数据指向 `%s`，与声明的封面图片 `%s` 不一致"
            % (state["meta_rel"], state["declared_rel"])
        )
    if state["page"]:
        lines.append(
            "- 首屏/封面页：spine[%d] `%s` 显示 `%s`"
            % (state["page_index"], state["page"], state["image_rel"])
        )
    else:
        ok = False
        lines.append("- 异常：spine 中没有页面显示封面图片 `%s`" % state["image_rel"])
    guides = [ref for ref in L.guide_references(dst) if ref.get("type") == "cover"]
    if guides:
        lines.append("- guide 封面引用：`%s`" % (guides[0].get("href") or ""))
    else:
        lines.append("- guide 封面引用：无（不强制）")
    return ok, lines


def check_encoding(src: L.EpubBook, dst: L.EpubBook, samples: int):
    src_files = [
        doc
        for doc in src.ordered_docs()
        if not _is_utf8(doc.encoding)
    ]
    lines = ["- 源文件非 UTF-8 文档：%d 个" % len(src_files)]
    if not src_files:
        lines.append("- 无需转码抽查")
        return True, lines
    dst_docs = {doc.rel: doc for doc in dst.ordered_docs()}
    ok = True
    checked = 0
    for doc in src_files[:samples]:
        target = dst_docs.get(doc.rel)
        if target is None:
            ok = False
            lines.append("- 异常：成品缺少文档 `%s`" % doc.rel)
            continue
        target_ok = _is_utf8(target.encoding)
        if not target_ok:
            ok = False
        src_sample = ""
        for node in _text_nodes(doc.text):
            if _plain(node):
                src_sample = node
                break
        key = _snippet(_plain(src_sample), 28)
        present = bool(key) and key in _plain(target.text)
        if not present:
            ok = False
        checked += 1
        lines.append(
            "- 样本 %d：`%s` %s → %s"
            % (checked, doc.rel, doc.encoding, target.encoding)
        )
        lines.append("  - 文本：`%s`（成品中存在：%s）" % (key, "是" if present else "否（异常）"))
    return ok, lines


def _removed_docs(src: L.EpubBook, dst: L.EpubBook):
    src_rels = set(doc.rel for doc in src.ordered_docs())
    dst_rels = set(doc.rel for doc in dst.ordered_docs())
    return sorted(src_rels - dst_rels)


def check_pages(src: L.EpubBook, dst: L.EpubBook, samples: int):
    src_a = L.Analyzer(src)
    plan = src_a.removal_plan or {}
    removed = _removed_docs(src, dst)
    lines = []
    if not removed:
        lines.append("- 未发现被删除的内容页面")
        return True, lines
    lines.append("- 删除页面：%d 个" % len(removed))
    ok = True
    checked = 0
    for rel in removed[:samples]:
        checked += 1
        doc = src.docs.get(rel)
        text = _plain(doc.text) if doc else ""
        reason = ""
        score = None
        if rel in (plan.get("remove") or []):
            reason = str((plan.get("reasons") or {}).get(rel) or "")
            score = (plan.get("scores") or {}).get(rel)
        if not reason:
            ok = False
            lines.append("- 异常：`%s` 不在源文件的建议删除计划中" % rel)
        score_text = "（score=%.2f）" % score if isinstance(score, (int, float)) else ""
        lines.append(
            "- 样本 %d：`%s` %s%s"
            % (checked, rel, _snippet(text, 36), score_text)
        )
        if reason:
            lines.append("  - 删除原因：%s" % _snippet(reason, 48))
    return ok, lines


def check_convert(src: L.EpubBook, dst: L.EpubBook, samples: int):
    del samples
    src_docs = {doc.rel: doc for doc in src.ordered_docs()}
    dst_docs = {doc.rel: doc for doc in dst.ordered_docs()}
    lines = []
    ok = True
    if set(src_docs) != set(dst_docs):
        ok = False
        lines.append("- 异常：修复前后内容文档列表不一致")
        return ok, lines
    # Manifest paths should be untouched by text conversion.
    src_hrefs = sorted(str(item.get("href") or "") for item in src.manifest)
    dst_hrefs = sorted(str(item.get("href") or "") for item in dst.manifest)
    if src_hrefs != dst_hrefs:
        ok = False
        lines.append("- 异常：manifest 路径发生变化")
    else:
        lines.append("- manifest 路径：未变（%d 项）" % len(dst_hrefs))
    sample_done = False
    for rel in sorted(src_docs):
        src_nodes = list(_text_nodes(src_docs[rel].text))
        dst_nodes = list(_text_nodes(dst_docs[rel].text))
        if len(src_nodes) != len(dst_nodes):
            continue
        for before_node, after_node in zip(src_nodes, dst_nodes):
            before = _plain(before_node)
            after = _plain(after_node)
            if not before or before == after:
                continue
            lines.append("- 样本：`%s`" % rel)
            lines.append("  - 转换前：`%s`" % _snippet(before, 32))
            lines.append("  - 转换后：`%s`" % _snippet(after, 32))
            sample_done = True
            break
        if sample_done:
            break
    if not sample_done:
        lines.append("- 未找到可见文本变化样本")
        ok = False
    # Visible text conversion must not change ids.
    if set(src_docs) == set(dst_docs):
        for rel in src_docs:
            if sorted(src_docs[rel].ids) != sorted(dst_docs[rel].ids):
                ok = False
                lines.append("- 异常：`%s` 的 id 集合发生变化" % rel)
                break
        else:
            lines.append("- id 集合：未变")
    return ok, lines


def _body_markup(text: str) -> str:
    match = re.search(r"<body\b[^>]*>(.*?)</body\s*>", text or "", re.S | re.I)
    return match.group(1) if match else ""


def _body_plain_book(book: L.EpubBook) -> str:
    raw = "".join(_body_markup(doc.text) for doc in book.ordered_docs())
    return L.normalize_space(L.strip_tags(raw))


def _link_state(book: L.EpubBook):
    checked = 0
    broken = []

    def check_link(base_rel: str, value: str):
        nonlocal checked
        if not value or L.is_external_href(value):
            return
        target = book.resolve(base_rel, value)
        if target is None:
            return
        path, fragment = target
        if not book.exists(path) or (
            fragment and fragment not in book.ids_for(path)
        ):
            broken.append((base_rel, value))
        else:
            checked += 1

    for doc in book.ordered_docs():
        for match in L.A_TAG_RE.finditer(doc.text):
            attrs = L.parse_attrs(match.group(1))
            check_link(doc.rel, attrs.get("href", ""))
    for item in book.manifest_by_type("application/x-dtbncx+xml"):
        resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
        if not resolved or not book.exists(resolved[0]):
            continue
        try:
            entries = L.parse_ncx(book.read_text(resolved[0]))
        except ET.ParseError:
            continue
        for entry in L.flatten_ncx(entries):
            check_link(resolved[0], entry.get("src") or "")
    nav = book.nav_item()
    if nav:
        resolved = book.resolve(book.opf_path, str(nav.get("href") or ""))
        if resolved and book.exists(resolved[0]):
            for match in L.LINK_ATTR_RE.finditer(book.read_text(resolved[0])):
                value = match.group(2) if match.group(2) is not None else match.group(3)
                check_link(resolved[0], value)
    return checked, broken


def check_split(src: L.EpubBook, dst: L.EpubBook, samples: int):
    ok = True
    lines = []
    src_spine = len(L.linear_spine_paths(src))
    dst_spine = len(L.linear_spine_paths(dst))
    if dst_spine > src_spine:
        lines.append("- spine 文档：%d → %d" % (src_spine, dst_spine))
    else:
        ok = False
        lines.append(
            "- 异常：spine 文档数未增加（%d → %d）" % (src_spine, dst_spine)
        )
    src_text = _body_plain_book(src)
    dst_text = _body_plain_book(dst)
    if src_text == dst_text:
        lines.append("- 可见文本：拆分前后一致（%d 字符）" % len(src_text))
    else:
        ok = False
        lines.append(
            "- 异常：可见文本不一致（%d → %d 字符）"
            % (len(src_text), len(dst_text))
        )
    src_checked, src_broken = _link_state(src)
    dst_checked, dst_broken = _link_state(dst)
    if len(dst_broken) > len(src_broken):
        ok = False
        lines.append(
            "- 异常：新增断链 %d 个：%s"
            % (
                len(dst_broken) - len(src_broken),
                ", ".join("%s -> %s" % pair for pair in dst_broken[:3]),
            )
        )
    else:
        note = (
            "；原有断链 %d 个，未新增" % len(src_broken)
            if src_broken
            else ""
        )
        lines.append(
            "- 链接/锚点：%d 条可解析%s" % (dst_checked, note)
        )
    shown = 0
    for doc in dst.ordered_docs():
        if shown >= max(1, min(samples, 5)):
            break
        body = L.normalize_space(L.strip_tags(_body_markup(doc.text)))
        if not body:
            continue
        lines.append(
            "- 样本：`%s`「%s」：`%s`"
            % (doc.rel, doc.title or "无标题", _snippet(body, 36))
        )
        shown += 1
    return ok, lines


CHECKERS = {
    "cjk-spaces": check_cjk_spaces,
    "pdf-artifacts": check_pdf_artifacts,
    "footnotes": check_footnotes,
    "endnotes": check_endnotes,
    "note-icons": check_note_icons,
    "cover": check_cover,
    "encoding": check_encoding,
    "pages": check_pages,
    "split": check_split,
    "convert": check_convert,
}


def detect_groups(src: L.EpubBook, dst: L.EpubBook):
    src_a = L.Analyzer(src)
    dst_a = L.Analyzer(dst)
    cs, cd = src_a.counts, dst_a.counts
    groups = set()
    split_applied = bool(
        src_a.issues.get("SPINE-SINGLE-DOC")
        and not dst_a.issues.get("SPINE-SINGLE-DOC")
    )
    if split_applied:
        if cs.get("cjk_spaces", 0) > cd.get("cjk_spaces", 0):
            groups.add("cjk-spaces")
        if cs.get("pdf_artifacts", 0) > cd.get("pdf_artifacts", 0):
            groups.add("pdf-artifacts")
    else:
        if _count_cjk_common(src, dst, "src") > _count_cjk_common(src, dst, "dst"):
            groups.add("cjk-spaces")
        if sum(_pdf_counts_common(src, dst, "src").values()) > sum(
            _pdf_counts_common(src, dst, "dst").values()
        ):
            groups.add("pdf-artifacts")
    if cs.get("private_notes", 0) > cd.get("private_notes", 0):
        groups.add("footnotes")
    src_top = src_a.issues.get("NOTE-NUMBERED-TOP")
    dst_top = dst_a.issues.get("NOTE-NUMBERED-TOP")
    if (src_top.count if src_top else 0) > (dst_top.count if dst_top else 0):
        groups.add("endnotes")
    if cs.get("note_icons", 0) > cd.get("note_icons", 0):
        groups.add("note-icons")
    src_cover = _cover_state(src)
    dst_cover = _cover_state(dst)
    if (
        src_cover["legacy_ok"] != dst_cover["legacy_ok"]
        or src_cover["meta_id"] != dst_cover["meta_id"]
        or src_cover["declared_id"] != dst_cover["declared_id"]
        or src_cover["prop_ids"] != dst_cover["prop_ids"]
        or src_cover["page"] != dst_cover["page"]
    ):
        groups.add("cover")
    if _removed_docs(src, dst):
        groups.add("pages")
    if split_applied:
        groups.add("split")
    src_non = [doc.rel for doc in src.ordered_docs() if not _is_utf8(doc.encoding)]
    if src_non:
        dst_docs = {doc.rel: doc for doc in dst.ordered_docs()}
        if any(
            rel in dst_docs and _is_utf8(dst_docs[rel].encoding) for rel in src_non
        ):
            groups.add("encoding")
    return groups


def parse_groups(value: str):
    keys = [part.strip() for part in (value or "").split(",") if part.strip()]
    groups = set()
    skipped = set()
    auto = not keys or "auto" in keys
    for key in keys:
        if key == "auto":
            continue
        mapped = GROUP_ALIASES.get(key, key)
        if mapped in SPOT_GROUPS:
            groups.add(mapped)
        elif mapped in STRUCTURAL_GROUPS:
            skipped.add(mapped)
        else:
            raise SystemExit(
                "未知抽查项：%s\n可用：auto, %s；结构类（交给 validate）：%s"
                % (
                    key,
                    ", ".join(SPOT_GROUPS),
                    ", ".join(sorted(STRUCTURAL_GROUPS)),
                )
            )
    return auto, groups, skipped


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="只读抽查 EPUB 成品：对比源文件，核对内容层修复效果。"
    )
    parser.add_argument("source", help="源 EPUB（只读）")
    parser.add_argument("fixed", help="修复后的 EPUB（只读）")
    parser.add_argument(
        "--fix",
        default="auto",
        help="抽查项：auto（按前后差异自动检测），或逗号分隔：%s"
        % ", ".join(SPOT_GROUPS),
    )
    parser.add_argument(
        "--samples",
        type=int,
        default=2,
        help="每组最多抽取的样本数（默认 2）",
    )
    args = parser.parse_args(argv)

    for path, label in ((args.source, "源文件"), (args.fixed, "成品")):
        if not os.path.isfile(path):
            print("错误：%s 不存在：%s" % (label, path), file=sys.stderr)
            return 2
    if os.path.abspath(args.source) == os.path.abspath(args.fixed):
        print("错误：源文件和成品不能是同一个文件。", file=sys.stderr)
        return 2

    auto, requested, skipped = parse_groups(args.fix)
    samples = max(1, min(int(args.samples or 2), 5))

    try:
        src = L.EpubBook(args.source).open()
        dst = L.EpubBook(args.fixed).open()
    except L.EpubError as exc:
        print("错误：%s" % exc, file=sys.stderr)
        return 2

    try:
        if src.encryption or dst.encryption:
            print("错误：检测到 DRM（META-INF/encryption.xml），停止。", file=sys.stderr)
            return 2
        groups = set(requested)
        if auto:
            groups |= detect_groups(src, dst)
        ordered = [group for group in SPOT_GROUPS if group in groups]
        # Keep explicitly named groups visible even if auto detected nothing.
        print("# EPUB 抽查：%s" % os.path.basename(args.fixed))
        print("")
        print("- 源文件：`%s`" % os.path.basename(args.source))
        print("- 成品：`%s`" % os.path.basename(args.fixed))
        if ordered:
            print("- 抽查项：%s" % ", ".join(ordered))
        else:
            print("- 抽查项：无")
        if skipped:
            print(
                "- 结构类（交给 validate_epub.py）：%s"
                % ", ".join(sorted(skipped))
            )
        if not ordered:
            print("")
            print("没有需要内容抽查的改动（可能仅有结构类修复）。")
            return 0

        failures = []
        for group in ordered:
            print("")
            print("## %s" % group)
            checker = CHECKERS[group]
            ok, lines = checker(src, dst, samples)
            print("- 结果：%s" % ("通过" if ok else "异常"))
            for line in lines:
                print(line)
            if not ok:
                failures.append(group)
        passed = len(ordered) - len(failures)
        print("")
        print("## 总结")
        print("")
        print(
            "通过：%d 组；异常：%d 组%s。"
            % (
                passed,
                len(failures),
                ("（%s）" % ", ".join(failures)) if failures else "",
            )
        )
        return 1 if failures else 0
    finally:
        src.close()
        dst.close()


if __name__ == "__main__":
    raise SystemExit(main())
