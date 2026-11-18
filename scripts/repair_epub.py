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
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import epub_lib as L  # noqa: E402

ALL_FIXES = [
    "footnotes",
    "epub3",
    "nav",
    "css",
    "titles",
    "language",
    "entities",
    "encoding",
    "resources",
    "metadata",
    "packaging",
]
SAFE_FIXES = [
    "footnotes",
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
    if value == "safe":
        return set(SAFE_FIXES)
    if value == "all":
        return set(ALL_FIXES)
    keys = {part.strip() for part in value.split(",") if part.strip()}
    unknown = keys - set(ALL_FIXES)
    if unknown:
        raise SystemExit("未知修复项：%s\n可用：%s" % (", ".join(sorted(unknown)), ", ".join(ALL_FIXES)))
    return keys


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
    parser.add_argument("--dry-run", action="store_true", help="只报告将改什么，不写文件")
    parser.add_argument("--force", action="store_true", help="允许覆盖已存在的输出文件")
    parser.add_argument("--verbose", action="store_true", help="打印每条改动")
    args = parser.parse_args(argv)

    if not os.path.isfile(args.epub):
        print("错误：文件不存在：%s" % args.epub, file=sys.stderr)
        return 2

    fixes = parse_fixes(args.fix)
    # Standard noteref/aside markup needs the EPUB3 namespace, a nav document,
    # and an EPUB3 package; asking for footnotes alone should still produce a
    # usable book rather than invalid semantics.
    if "footnotes" in fixes:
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

        if "encoding" in fixes:
            fix_encoding(book, log)
        if "entities" in fixes:
            fix_entities(book, log)
        if "resources" in fixes:
            fix_resources(book, log)
        if "footnotes" in fixes:
            docs_with_notes = fix_footnotes(book, log, args.notes_title)
        if "epub3" in fixes or "nav" in fixes:
            ensure_epub_namespace(book, log)
        if "epub3" in fixes:
            upgrade_opf(book, log)
        if "nav" in fixes or "epub3" in fixes:
            ensure_nav(book, log)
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

        print("# EPUB 修复：%s" % os.path.basename(input_path))
        print("")
        print(
            "修复前：私有注释 %d / noteref %d / footnote %d"
            % (
                before_counts["private_notes"],
                before_counts["noterefs"],
                before_counts["footnotes"],
            )
        )
        print(
            "修复后：私有注释 %d / noteref %d / footnote %d"
            % (
                after_counts["private_notes"],
                after_counts["noterefs"],
                after_counts["footnotes"],
            )
        )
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
