#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared, stdlib-only helpers for inspecting and validating EPUB files.

The module deliberately avoids third-party dependencies. epubcheck is optional and
lives in epubcheck_runner.py; everything here works on a bare Python install.
"""

from __future__ import annotations

import codecs
import html as html_module
import os
import posixpath
import re
import shutil
import struct
import tempfile
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

EPUB_NS = "http://www.idpf.org/2007/ops"
OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
XHTML_NS = "http://www.w3.org/1999/xhtml"
NCX_NS = "http://www.daisy.org/z3986/2005/ncx/"
CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"

CONTENT_MEDIA_TYPES = {"application/xhtml+xml", "text/html", "application/xml"}
CONTENT_EXTS = (".xhtml", ".html", ".htm")
SKIP_DIRS = {"__MACOSX", ".git", ".svn", ".hg"}
SKIP_FILES = {".DS_Store", "Thumbs.db"}
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".avif", ".svg")
IMAGE_MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".avif": "image/avif",
    ".svg": "image/svg+xml",
}

# --- regexes -----------------------------------------------------------------

TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title\s*>", re.S | re.I)
HTML_TAG_RE = re.compile(r"<html\b([^>]*)>", re.S | re.I)
ATTR_RE = re.compile(
    r"([A-Za-z_:][-A-Za-z0-9_:.]*)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", re.S
)
ID_RE = re.compile(
    r"(?<![\w:.-])((?:xml:)?id)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", re.S | re.I
)
LINK_ATTR_RE = re.compile(
    r"(?<![\w:.-])((?:xlink:)?href|src)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')",
    re.S | re.I,
)
A_TAG_RE = re.compile(r"<a\b([^>]*)>(.*?)</a\s*>", re.S | re.I)
EMPTY_PRIVATE_RE = re.compile(
    r"<(span|a)\b([^>]*?)(?:/>|>\s*</\1\s*>)", re.S | re.I
)
NONEMPTY_PRIVATE_RE = re.compile(
    r"<(span|a)\b([^>]*)>(.*?)</\1\s*>", re.S | re.I
)
NOTE_ELEM_RE = re.compile(
    r"<(aside|div|section|li|p|span)\b([^>]*)>", re.I
)
CSS_ATTR_RE = re.compile(r"content\s*:\s*attr\(\s*['\"]?([A-Za-z0-9_:.-]+)", re.I)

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

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
KANA_RE = re.compile(r"[぀-ヿ]")
HANGUL_RE = re.compile(r"[가-힯]")
LATIN_RE = re.compile(r"[A-Za-z]")


class EpubError(Exception):
    """Raised when an EPUB cannot be opened or its package cannot be located."""


# --- small helpers -----------------------------------------------------------


def localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def parse_attrs(attr_text: str) -> Dict[str, str]:
    """Return lower-cased attribute name -> raw (still XML-escaped) value."""
    out: Dict[str, str] = {}
    for m in ATTR_RE.finditer(attr_text or ""):
        name = m.group(1).lower()
        value = m.group(2) if m.group(2) is not None else m.group(3)
        out.setdefault(name, value or "")
    return out


def attr(attrs: Dict[str, str], *names: str) -> str:
    for name in names:
        if name.lower() in attrs:
            return attrs[name.lower()]
    return ""


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def strip_tags(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value or "")
    return normalize_space(html_module.unescape(value))


# --- CJK spacing cleanup (PDF-conversion artefacts) -------------------------
# PDF text extraction often keeps the visual line-wrap space inside a Chinese
# word: "周 围", "他 的", "飘 扬", "。 一个人类". The rules below remove only
# whitespace that is clearly adjacent to Han text/punctuation; they never
# touch spaces between Latin words or between Latin and Han text.

TAG_SPLIT_RE = re.compile(r"(<!--.*?-->|<[^>]+>)", re.S)
_CJK_CHAR = r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]"
_CJK_PUNCT = r"[，。、；：？！（）【】《》「」『』“”‘’]"
_CJK_SP = r"[ \t\u00a0]"

CJK_SPACE_RULES = [
    # 周 围 -> 周围
    (re.compile(r"(%s)%s+(?=%s)" % (_CJK_CHAR, _CJK_SP, _CJK_CHAR)), r"\1"),
    # 他 的， -> 他的， / 。 一个 -> 。一个 / 称为 “孩子” -> 称为“孩子”
    (re.compile(r"(%s)%s+(?=%s)" % (_CJK_CHAR, _CJK_SP, _CJK_PUNCT)), r"\1"),
    (re.compile(r"(%s)%s+(?=%s)" % (_CJK_PUNCT, _CJK_SP, _CJK_CHAR)), r"\1"),
    # ？ ” -> ？” / 。” “ -> 。”“ (space between two Chinese punctuation marks)
    (re.compile(r"(%s)%s+(?=%s)" % (_CJK_PUNCT, _CJK_SP, _CJK_PUNCT)), r"\1"),
    # ASCII ! ? , . ; : immediately before a Chinese closing quote:
    # 好冷啊!! ” -> 好冷啊!!”  (the !! itself is preserved)
    (re.compile(r"([!?.,;:])%s+(?=[”’])" % _CJK_SP), r"\1"),
    # “ 冈特格瑞姆 -> “冈特格瑞姆 / “ Triple -> “Triple
    (re.compile(r"([“‘（【《「『])%s+(?=\S)" % _CJK_SP), r"\1"),
    # 卡辛 · 库 · 卡拉斯 -> 卡辛·库·卡拉斯
    (re.compile(r"(%s)%s+(?=[·•‧・])" % (_CJK_CHAR, _CJK_SP)), r"\1"),
    (re.compile(r"([·•‧・])%s+(?=%s)" % (_CJK_SP, _CJK_CHAR)), r"\1"),
    # Straight double quote next to Han text: " 她 -> "她
    (re.compile(r"(%s)%s+(?=\")" % (_CJK_CHAR, _CJK_SP)), r"\1"),
    (re.compile(r"\"%s+(?=%s)" % (_CJK_SP, _CJK_CHAR)), '"'),
    # 7 英尺 -> 7英尺 / 地面 200 -> 地面200
    (re.compile(r"([0-9])%s+(?=%s)" % (_CJK_SP, _CJK_CHAR)), r"\1"),
    (re.compile(r"(%s)%s+(?=[0-9])" % (_CJK_CHAR, _CJK_SP)), r"\1"),
]

CJK_CJK_SPACE_RE = re.compile(
    r"%s%s+(?=%s)" % (_CJK_CHAR, _CJK_SP, _CJK_CHAR)
)


def clean_cjk_spaces(text: str) -> str:
    """Remove PDF-wrap spaces inside Chinese text, leaving markup untouched."""
    for pattern, replacement in CJK_SPACE_RULES:
        text = pattern.sub(replacement, text)
    return text


def clean_cjk_spaces_markup(markup: str) -> tuple:
    """Apply clean_cjk_spaces to text nodes of an XHTML document.

    Returns (new_markup, changed_text_node_count). Tags, attributes, ids and
    hrefs are copied through unchanged.
    """
    parts = TAG_SPLIT_RE.split(markup or "")
    changed = 0
    out = []
    for part in parts:
        if not part:
            continue
        if part.startswith("<"):
            out.append(part)
            continue
        cleaned = clean_cjk_spaces(part)
        if cleaned != part:
            changed += 1
        out.append(cleaned)
    return "".join(out), changed


def count_cjk_cjk_spaces(markup: str) -> int:
    total = 0
    for part in TAG_SPLIT_RE.split(markup or ""):
        if not part or part.startswith("<"):
            continue
        total += len(CJK_CJK_SPACE_RE.findall(part))
    return total


# --- broader PDF-conversion artefacts ---------------------------------------
# Dashes, ellipses, ASCII punctuation in Chinese context, mixed middle dots,
# straight quotes and reversed curly quotes. Applied only when the user runs
# --fix pdf-artifacts; kept opt-in because some books deliberately mix styles.

_ENTITY_RE = re.compile(r"&(?:[A-Za-z][A-Za-z0-9]+|#[0-9]+|#x[0-9A-Fa-f]+);")
_PROTECTED_RE = re.compile(
    r"(<!--.*?-->|<[^>]+>|&(?:[A-Za-z][A-Za-z0-9]+|#[0-9]+|#x[0-9A-Fa-f]+);)",
    re.S,
)
_CJK_OR_QUOTE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff。！？…—，、；：”“‘’（）【】《》]"
)
_ASCII_TO_FW = {",": "，", "?": "？", "!": "！", ":": "：", ";": "；"}

_CJK_PUNCT_NO_QUOTE = re.compile(
    r"[。！？…—，、；：（）【】《》」』]"
)


def _has_chinese_punct_context(text: str, i: int, ch: str) -> bool:
    """Decide whether an ASCII mark at i sits in Chinese text.

    A Chinese quotation mark only counts when the character just beyond it is
    Han or Chinese punctuation, so English citations such as `1988”, 164` are
    not rewritten.
    """
    prev = text[i - 1] if i > 0 else ""
    nxt = text[i + 1] if i + 1 < len(text) else ""
    if prev and (CJK_RE.match(prev) or _CJK_PUNCT_NO_QUOTE.match(prev)):
        return True
    if nxt and (CJK_RE.match(nxt) or _CJK_PUNCT_NO_QUOTE.match(nxt)):
        return True
    if ch in "!?" and prev and prev in "“”‘’":
        j = i - 2
        while j >= 0 and text[j] in " \t\u00a0":
            j -= 1
        if j >= 0 and (
            CJK_RE.match(text[j]) or _CJK_PUNCT_NO_QUOTE.match(text[j])
        ):
            return True
    if ch in "!?" and nxt and nxt in "“”‘’":
        j = i + 2
        while j < len(text) and text[j] in " \t\u00a0":
            j += 1
        if j < len(text) and (
            CJK_RE.match(text[j]) or _CJK_PUNCT_NO_QUOTE.match(text[j])
        ):
            return True
    return False


_QUOTE_OPEN_BOUNDARY = "。！？…—，、；："
_QUOTE_OPEN_BRACKET = "“‘（【《「『"
_QUOTE_CLOSE_BOUNDARY = "。！？…”’—"

_DASH_ARTIFACT_RE = re.compile(
    r"[—–\-ー]{2,}|[—–ー][ \t\u00a0]+(?=[—–ー])|ー[ \t\u00a0]+一|ー"
    r"|(?<![唯逐统单])一一(?!个|块|展示|列举|对应|说明|介绍|罗列|排开|道来|细数)"
)
_ELLIPSIS_ARTIFACT_RE = re.compile(r"[.…]{2,}|(?<!…)…(?!…)")
_MIDDOT_ARTIFACT_RE = re.compile(
    r"(?<=%s)[•・‧](?=%s)" % (_CJK_CHAR, _CJK_CHAR)
)


def _protected_parts(markup: str):
    for part in _PROTECTED_RE.split(markup or ""):
        if not part:
            continue
        protected = part.startswith("<") or _ENTITY_RE.fullmatch(part) is not None
        yield part, not protected


def _normalize_pdf_dashes(text: str) -> str:
    text = re.sub(r"([—–\-ー])%s+(?=[—–\-ー])" % _CJK_SP, r"\1", text)
    text = re.sub(r"ー%s+一" % _CJK_SP, "——", text)
    text = re.sub(r"[—–\-ー]{2,}", "——", text)
    text = text.replace("ー", "—")
    # PDF sometimes turns an em dash into two Chinese 一 characters. Skip the
    # common legitimate uses (唯一一个, 一一展示…).
    return re.sub(
        r"(?<![唯逐统单])一一(?!个|块|展示|列举|对应|说明|介绍|罗列|排开|道来|细数)",
        "——",
        text,
    )


def _normalize_pdf_ellipsis(text: str) -> str:
    text = re.sub(r"[.…]{2,}", "……", text)
    return re.sub(r"(?<!…)…(?!…)", "……", text)


def _normalize_pdf_middots(text: str) -> str:
    return _MIDDOT_ARTIFACT_RE.sub("·", text)


def _has_sentence_neighbor(text: str, i: int) -> bool:
    """True when ! or ? is next to another sentence-ending mark.

    Sequences such as "!!", "??", "？！" and "！?" are often expressive in
    fiction, not PDF artefacts. They are reported but never rewritten.
    """
    j = i - 1
    while j >= 0 and text[j] in " \t\u00a0":
        j -= 1
    if j >= 0 and text[j] in "!?！？":
        return True
    j = i + 1
    while j < len(text) and text[j] in " \t\u00a0":
        j += 1
    return j < len(text) and text[j] in "!?！？"


def _normalize_pdf_punctuation(text: str) -> str:
    out = []
    length = len(text)
    for i, ch in enumerate(text):
        prev = text[i - 1] if i > 0 else ""
        nxt = text[i + 1] if i + 1 < length else ""
        if ch in _ASCII_TO_FW and _has_chinese_punct_context(text, i, ch):
            if ch in "!?" and _has_sentence_neighbor(text, i):
                out.append(ch)
                continue
            out.append(_ASCII_TO_FW[ch])
            continue
        if ch == "." and prev and CJK_RE.match(prev):
            if not nxt or not re.match(r"[.0-9A-Za-z]", nxt):
                out.append("。")
                continue
        out.append(ch)
    return "".join(out)


def _quote_context(text: str, i: int) -> dict:
    prev = text[i - 1] if i > 0 else ""
    nxt = text[i + 1] if i + 1 < len(text) else ""
    return {
        "prev_space": prev == "" or prev in "\r\n\t ",
        "prev_bound": bool(prev)
        and prev in _QUOTE_OPEN_BOUNDARY + _QUOTE_OPEN_BRACKET,
        "prev_text": bool(CJK_RE.match(prev) or prev.isalnum()),
        "next_space": nxt == "" or nxt in "\r\n\t ",
        "next_text": bool(CJK_RE.match(nxt) or nxt.isalnum()),
        "next_punct": nxt in _QUOTE_CLOSE_BOUNDARY,
        "start": prev == "",
        "end": nxt == "",
    }


def _open_quote_cost(ch: str, ctx: dict) -> float:
    cost = {'“': 0.0, '”': 1.3, '"': 0.35}[ch]
    if ctx["prev_space"]:
        pass
    elif ctx["prev_bound"]:
        cost += 0.15
    elif ctx["prev_text"]:
        cost += 0.7
    else:
        cost += 0.5
    if ctx["end"]:
        cost += 1.4
    elif ctx["next_space"]:
        cost += 0.8
    elif not ctx["next_text"]:
        cost += 0.2
    return cost


def _close_quote_cost(ch: str, ctx: dict) -> float:
    cost = {'”': 0.0, '“': 1.3, '"': 0.35}[ch]
    if ctx["prev_text"] or ctx["prev_bound"]:
        cost += 0.05
    elif ctx["start"]:
        cost += 1.8
    elif ctx["prev_space"]:
        cost += 1.2
    else:
        cost += 0.6
    if ctx["next_space"] or ctx["next_punct"]:
        pass
    elif ctx["next_text"]:
        cost += 0.15
    else:
        cost += 0.4
    return cost


def _normalize_double_quotes(text: str) -> str:
    positions = [i for i, ch in enumerate(text) if ch in '“”"']
    n = len(positions)
    if n == 0:
        return text
    if n == 1:
        i = positions[0]
        if i == 0:
            new = "“"
        elif i == len(text) - 1:
            new = "”"
        else:
            ctx = _quote_context(text, i)
            new = (
                "“"
                if _open_quote_cost(text[i], ctx) <= _close_quote_cost(text[i], ctx)
                else "”"
            )
        return text[:i] + new + text[i + 1 :]

    inf = float("inf")
    dp = [[inf, inf] for _ in range(n)]
    back = [[-1, -1] for _ in range(n)]
    for j, i in enumerate(positions):
        ctx = _quote_context(text, i)
        open_cost = _open_quote_cost(text[i], ctx)
        close_cost = _close_quote_cost(text[i], ctx)
        if j == 0:
            dp[j][0] = open_cost + 0.6
            dp[j][1] = close_cost
            continue
        for label, cost in ((0, open_cost), (1, close_cost)):
            best = inf
            best_prev = -1
            for prev in (0, 1):
                value = (
                    dp[j - 1][prev]
                    + (0.0 if prev != label else 0.9)
                    + cost
                )
                if value < best:
                    best = value
                    best_prev = prev
            dp[j][label] = best
            back[j][label] = best_prev

    last = 0 if dp[-1][0] + 0.6 < dp[-1][1] else 1
    labels = [0] * n
    labels[-1] = last
    for j in range(n - 1, 0, -1):
        labels[j - 1] = back[j][labels[j]]
    chars = list(text)
    for j, i in enumerate(positions):
        chars[i] = "“" if labels[j] == 0 else "”"
    return "".join(chars)


def _normalize_single_quotes(text: str) -> str:
    def pair_repl(match):
        inner = match.group(1)
        if CJK_RE.search(inner):
            return "‘" + inner + "’"
        return match.group(0)

    text = re.sub(r"'([^'\r\n]{1,40})'", pair_repl, text)
    chars = list(text)
    for i, ch in enumerate(chars):
        if ch != "'":
            continue
        prev = chars[i - 1] if i > 0 else ""
        nxt = chars[i + 1] if i + 1 < len(chars) else ""
        if prev and (CJK_RE.match(prev) or prev in "。！？…”’"):
            chars[i] = "’"
        elif (nxt and CJK_RE.match(nxt)) or (prev and prev in "“‘（【《「『"):
            chars[i] = "‘"
    return "".join(chars)


def clean_pdf_artifacts(text: str) -> str:
    """Clean PDF-conversion artefacts in a plain text node or NCX label."""
    text = _normalize_pdf_dashes(text)
    text = _normalize_pdf_ellipsis(text)
    # Remove spaces before normalising middle dots so "卡辛 • 库" becomes
    # 卡辛·库 instead of keeping the bullet glyph.
    text = clean_cjk_spaces(text)
    text = _normalize_pdf_middots(text)
    text = clean_cjk_spaces(text)
    # Normalise quotes before ASCII punctuation so that a mark such as
    # "dad!" (ASCII quote) is seen next to a Chinese closing quote and can be
    # converted safely.
    text = _normalize_double_quotes(text)
    text = _normalize_single_quotes(text)
    text = _normalize_pdf_punctuation(text)
    text = clean_cjk_spaces(text)
    text = re.sub(r"(%s)%s+(?=——)" % (_CJK_CHAR, _CJK_SP), r"\1", text)
    text = re.sub(r"(——)%s+(?=%s)" % (_CJK_SP, _CJK_CHAR), r"\1", text)
    return clean_cjk_spaces(text)


def clean_pdf_artifacts_markup(markup: str) -> tuple:
    out = []
    changed = 0
    for part, is_text in _protected_parts(markup):
        if not is_text:
            out.append(part)
            continue
        cleaned = clean_pdf_artifacts(part)
        if cleaned != part:
            changed += 1
        out.append(cleaned)
    return "".join(out), changed


def _count_abnormal_matches(pattern, part: str, good: str) -> int:
    return sum(1 for match in pattern.finditer(part) if match.group(0) != good)


def _ascii_punct_artifact_at(part: str, i: int) -> bool:
    ch = part[i]
    prev = part[i - 1] if i > 0 else ""
    nxt = part[i + 1] if i + 1 < len(part) else ""
    if ch == ".":
        return bool(
            prev
            and CJK_RE.match(prev)
            and not (nxt and re.match(r"[.0-9A-Za-z]", nxt))
        )
    if ch in "!?" and _has_sentence_neighbor(part, i):
        return False
    return _has_chinese_punct_context(part, i, ch)


def _first_artifact_span(part: str):
    for match in _DASH_ARTIFACT_RE.finditer(part):
        if match.group(0) != "——":
            return match.start(), match.end()
    for match in _ELLIPSIS_ARTIFACT_RE.finditer(part):
        if match.group(0) != "……":
            return match.start(), match.end()
    match = _MIDDOT_ARTIFACT_RE.search(part)
    if match:
        return match.start(), match.end()
    for match in re.finditer(r"[,?!:;.]", part):
        if _ascii_punct_artifact_at(part, match.start()):
            return match.start(), match.end()
    if CJK_RE.search(part):
        match = re.search(r"[\"']", part)
        if match:
            return match.start(), match.end()
    return None


def pdf_artifact_counts_markup(markup: str) -> Dict[str, int]:
    counts = {"dash": 0, "ellipsis": 0, "punct": 0, "middot": 0, "quotes": 0}
    for part, is_text in _protected_parts(markup):
        if not is_text:
            continue
        counts["dash"] += _count_abnormal_matches(
            _DASH_ARTIFACT_RE, part, "——"
        )
        counts["ellipsis"] += _count_abnormal_matches(
            _ELLIPSIS_ARTIFACT_RE, part, "……"
        )
        counts["middot"] += len(_MIDDOT_ARTIFACT_RE.findall(part))
        for match in re.finditer(r"[,?!:;.]", part):
            if _ascii_punct_artifact_at(part, match.start()):
                counts["punct"] += 1
        if CJK_RE.search(part):
            counts["quotes"] += part.count('"') + part.count("'")
    return counts


def pdf_artifact_snippet(markup: str) -> str:
    for part, is_text in _protected_parts(markup):
        if not is_text:
            continue
        span = _first_artifact_span(part)
        if not span:
            continue
        start = max(0, span[0] - 10)
        end = min(len(part), span[1] + 15)
        return part[start:end].strip()
    return ""


def escape_text(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def escape_attr(value: str) -> str:
    return escape_text(value).replace('"', "&quot;")


def sanitize_xml_id(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_.-]+", "_", value or "")
    value = value.strip("._-") or "doc"
    if not re.match(r"[A-Za-z_]", value):
        value = "id_" + value
    return value


def inside_anchor(text: str, pos: int) -> bool:
    segment = text[max(0, pos - 2000) : pos]
    return len(re.findall(r"<a\b", segment, re.I)) > len(
        re.findall(r"</a\s*>", segment, re.I)
    )


def script_stats(text: str) -> Dict[str, int]:
    return {
        "cjk": len(CJK_RE.findall(text or "")),
        "kana": len(KANA_RE.findall(text or "")),
        "hangul": len(HANGUL_RE.findall(text or "")),
        "latin": len(LATIN_RE.findall(text or "")),
    }


def detect_script(text: str) -> str:
    # Count visible text only; XHTML markup is mostly Latin letters and would
    # otherwise drown out a short Chinese/Japanese document.
    stats = script_stats(strip_tags(text))
    total = stats["cjk"] + stats["kana"] + stats["hangul"] + stats["latin"]
    if total < 40:
        return ""
    if stats["kana"] >= 20 and stats["kana"] > stats["cjk"] * 0.15:
        return "ja"
    if stats["hangul"] >= 20:
        return "ko"
    cjk_latin = stats["cjk"] + stats["latin"]
    if cjk_latin and stats["cjk"] / cjk_latin >= 0.15:
        return "zh"
    return "en"


def canonical_lang(script: str, current: str = "") -> str:
    if script == "zh":
        return "zh-CN"
    if script == "ja":
        return "ja"
    if script == "ko":
        return "ko"
    if script == "en":
        return "en"
    return current or "en"


def lang_matches(script: str, lang: str) -> bool:
    lang = (lang or "").lower()
    if not lang:
        return False
    if script == "zh":
        return lang.startswith("zh") or lang in ("zho", "chi")
    if script == "ja":
        return lang.startswith("ja") or lang in ("jpn",)
    if script == "ko":
        return lang.startswith("ko") or lang in ("kor",)
    if script == "en":
        return lang.startswith("en")
    return True


def is_external_href(value: str) -> bool:
    value = (value or "").strip()
    return bool(
        re.match(r"^(?:[A-Za-z][A-Za-z0-9+.-]*:|//)", value)
        and not value.startswith("#")
    )


def split_href(value: str) -> Tuple[str, str]:
    """Split a URL-ish value into path and fragment, decoding percent escapes."""
    value = (value or "").strip().replace("\\", "/")
    fragment = ""
    if "#" in value:
        value, fragment = value.split("#", 1)
    if "?" in value:
        value = value.split("?", 1)[0]
    return urllib.parse.unquote(value), fragment


def human_size(num: int) -> str:
    if num >= 1024 * 1024:
        return "%.1f MB" % (num / 1024 / 1024)
    if num >= 1024:
        return "%.0f KB" % (num / 1024)
    return "%d B" % num


def truncate(text: str, limit: int = 160) -> str:
    text = normalize_space(text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def detect_declared_encoding(data: bytes) -> str:
    head = data[:4096].decode("latin-1", "ignore")
    m = re.search(
        r"<\?xml[^>]*encoding\s*=\s*['\"]([A-Za-z0-9._-]+)['\"]", head, re.I
    )
    if m:
        return m.group(1)
    m = re.search(
        r"<meta[^>]+charset\s*=\s*['\"]?([A-Za-z0-9._-]+)", head, re.I
    )
    if m:
        return m.group(1)
    return ""


def _try_decode(data: bytes, encoding: str) -> Optional[str]:
    try:
        return data.decode(encoding)
    except (UnicodeDecodeError, LookupError):
        return None


def decode_bytes(data: bytes) -> Tuple[str, str, bool]:
    """Decode bytes as text. Returns (text, encoding, had_bom)."""
    if data.startswith(codecs.BOM_UTF8):
        return data[len(codecs.BOM_UTF8) :].decode("utf-8", "replace"), "utf-8", True
    if data.startswith(codecs.BOM_UTF16_LE):
        return data.decode("utf-16-le", "replace"), "utf-16-le", True
    if data.startswith(codecs.BOM_UTF16_BE):
        return data.decode("utf-16-be", "replace"), "utf-16-be", True

    declared = detect_declared_encoding(data)
    if declared:
        text = _try_decode(data, declared)
        if text is not None:
            return text, declared, False
    candidates: List[str] = []
    candidates += ["utf-8", "gb18030", "big5", "shift_jis", "cp1252"]
    seen = set()
    for encoding in candidates:
        key = encoding.lower().replace("_", "-")
        if key in seen:
            continue
        seen.add(key)
        text = _try_decode(data, encoding)
        if text is None:
            continue
        if key in {"gb18030", "big5", "shift-jis", "shift_jis", "cp1252"}:
            stats = script_stats(text)
            if stats["cjk"] + stats["kana"] + stats["hangul"] >= 20:
                return text, encoding, False
            if key == "cp1252":
                return text, encoding, False
            continue
        return text, encoding, False
    return data.decode("utf-8", "replace"), "utf-8-replace", False



def image_media_type(rel: str) -> str:
    ext = posixpath.splitext((rel or "").lower())[1]
    return IMAGE_MEDIA_TYPES.get(ext, "application/octet-stream")


def is_image_path(rel: str, media_type: str = "") -> bool:
    return str(media_type or "").lower().startswith("image/") or (rel or "").lower().endswith(IMAGE_EXTS)


def image_dimensions(data: bytes) -> Tuple[int, int]:
    """Return (width, height) for common image formats, or (0, 0)."""
    try:
        if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
            width, height = struct.unpack(">II", data[16:24])
            return int(width), int(height)
        if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
            width, height = struct.unpack("<HH", data[6:10])
            return int(width), int(height)
        if data.startswith(b"\xff\xd8"):
            pos, size = 2, len(data)
            while pos + 9 < size:
                if data[pos] != 0xFF:
                    pos += 1
                    continue
                while pos < size and data[pos] == 0xFF:
                    pos += 1
                if pos >= size:
                    break
                marker = data[pos]
                pos += 1
                if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                    continue
                if pos + 2 > size:
                    break
                seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
                if marker in (
                    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
                ):
                    if pos + 7 <= size:
                        height, width = struct.unpack(">HH", data[pos + 3 : pos + 7])
                        return int(width), int(height)
                pos += seg_len
            return 0, 0
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
            chunk = data[12:16]
            if chunk == b"VP8X":
                width = 1 + int.from_bytes(data[24:27], "little")
                height = 1 + int.from_bytes(data[27:30], "little")
                return width, height
            if chunk == b"VP8 ":
                width = struct.unpack("<H", data[26:28])[0] & 0x3FFF
                height = struct.unpack("<H", data[28:30])[0] & 0x3FFF
                return int(width), int(height)
            if chunk == b"VP8L" and len(data) >= 25:
                bits = int.from_bytes(data[21:25], "little")
                width = (bits & 0x3FFF) + 1
                height = ((bits >> 14) & 0x3FFF) + 1
                return int(width), int(height)
        head = data[:4096].decode("utf-8", "ignore")
        m = re.search(r"<svg\b([^>]*)>", head, re.I | re.S)
        if m:
            attrs = parse_attrs(m.group(1))
            def _num(value: str) -> float:
                mm = re.match(r"\s*([0-9]+(?:\.[0-9]+)?)", value or "")
                return float(mm.group(1)) if mm else 0.0
            width = _num(attrs.get("width", ""))
            height = _num(attrs.get("height", ""))
            if width > 0 and height > 0:
                return int(width), int(height)
            viewbox = attrs.get("viewbox", "")
            parts = re.split(r"[\s,]+", viewbox.strip()) if viewbox else []
            if len(parts) == 4:
                try:
                    return int(float(parts[2])), int(float(parts[3]))
                except ValueError:
                    pass
    except Exception:
        pass
    return 0, 0


# --- data structures ---------------------------------------------------------


@dataclass
class DocInfo:
    rel: str
    text: str
    encoding: str
    had_bom: bool = False
    title: str = ""
    lang: str = ""
    script: str = ""
    ids: List[str] = field(default_factory=list)
    noterefs: List[Dict[str, str]] = field(default_factory=list)
    footnotes: List[Dict[str, str]] = field(default_factory=list)
    private_notes: List[Dict[str, object]] = field(default_factory=list)
    links: List[Dict[str, str]] = field(default_factory=list)
    xml_error: str = ""

    @property
    def private_count(self) -> int:
        return len(self.private_notes)


@dataclass
class Finding:
    code: str
    severity: str  # error | warning | info
    message: str
    count: int = 1
    files: List[str] = field(default_factory=list)
    repair: str = ""
    evidence: str = ""

    def to_dict(self) -> Dict[str, object]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "count": self.count,
            "files": list(self.files),
            "repair": self.repair,
            "evidence": self.evidence,
        }


# --- EPUB book ---------------------------------------------------------------


class EpubBook:
    """An extracted EPUB package.

    Use as a context manager so the temporary extraction directory is cleaned up:

        with EpubBook(path) as book:
            ...
    """

    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        self.tmpdir: Optional[str] = None
        self.zip_names: List[str] = []
        self.zip_infos: Dict[str, zipfile.ZipInfo] = {}
        self.first_zip_info: Optional[zipfile.ZipInfo] = None
        self.mimetype_content = ""
        self.bad_zip_member: Optional[str] = None
        self.opf_path = ""
        self.opf_dir = ""
        self.opf_text = ""
        self.opf_parse_error = ""
        self.container_ok = False
        self.encryption = False
        self.version = ""
        self.unique_identifier = ""
        self.metadata: Dict[str, object] = {}
        self.manifest: List[Dict[str, object]] = []
        self.spine: List[str] = []
        self.spine_toc = ""
        self.docs: Dict[str, DocInfo] = {}
        self.extra_docs: List[str] = []
        self.file_set: set = set()
        self.lower_map: Dict[str, str] = {}
        self._id_cache: Dict[str, set] = {}

    # -- lifecycle ---------------------------------------------------------

    def __enter__(self) -> "EpubBook":
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def open(self) -> "EpubBook":
        if not os.path.isfile(self.path):
            raise EpubError("文件不存在：%s" % self.path)
        if not zipfile.is_zipfile(self.path):
            raise EpubError("不是有效的 ZIP/EPUB 文件：%s" % self.path)

        self.tmpdir = tempfile.mkdtemp(prefix="epub_repair_")
        try:
            with zipfile.ZipFile(self.path) as zf:
                infos = zf.infolist()
                self.first_zip_info = infos[0] if infos else None
                self.bad_zip_member = zf.testzip()
                self.zip_names = [i.filename for i in infos if not i.is_dir()]
                self.zip_infos = {i.filename: i for i in infos}
                if self.first_zip_info and not self.first_zip_info.is_dir():
                    try:
                        self.mimetype_content = zf.read(
                            self.first_zip_info.filename
                        ).decode("ascii", "replace")
                    except Exception:
                        self.mimetype_content = ""
                self._safe_extract(zf)

            self.file_set = set(self._walk_files())
            self.lower_map = {p.lower(): p for p in self.file_set}
            self.encryption = os.path.exists(
                os.path.join(self.tmpdir, "META-INF", "encryption.xml")
            )
            self._locate_package()
            self._parse_opf()
            self.reload_docs()
        except Exception:
            self.close()
            raise
        return self

    def close(self) -> None:
        if self.tmpdir:
            shutil.rmtree(self.tmpdir, ignore_errors=True)
            self.tmpdir = None

    # -- extraction --------------------------------------------------------

    def _safe_extract(self, zf: zipfile.ZipFile) -> None:
        base = os.path.realpath(self.tmpdir or "")
        for info in zf.infolist():
            name = info.filename
            if not name or name.endswith("/"):
                continue
            parts = name.replace("\\", "/").split("/")
            if name.startswith("/") or ".." in parts:
                raise EpubError("压缩包包含不安全路径：%s" % name)
            if parts[0] in SKIP_DIRS or parts[-1] in SKIP_FILES:
                continue
            target = os.path.realpath(os.path.join(base, *parts))
            if not (target == base or target.startswith(base + os.sep)):
                raise EpubError("压缩包包含越界路径：%s" % name)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)

    def _walk_files(self) -> Iterable[str]:
        base = self.tmpdir or ""
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for name in files:
                if name in SKIP_FILES:
                    continue
                rel = os.path.relpath(os.path.join(root, name), base)
                yield rel.replace(os.sep, "/")

    # -- package -----------------------------------------------------------

    def _locate_package(self) -> None:
        container = os.path.join(self.tmpdir or "", "META-INF", "container.xml")
        if os.path.exists(container):
            try:
                with open(container, "rb") as fh:
                    root = ET.fromstring(fh.read())
                for el in root.iter():
                    if localname(el.tag) == "rootfile":
                        path = el.get("full-path") or ""
                        if path:
                            self.opf_path = path.replace("\\", "/")
                            self.container_ok = True
                            break
            except ET.ParseError:
                self.container_ok = False

        if not self.opf_path or not self.exists(self.opf_path):
            candidates = sorted(p for p in self.file_set if p.lower().endswith(".opf"))
            if candidates:
                self.opf_path = candidates[0]
                self.container_ok = bool(container) and self.container_ok

        if not self.opf_path or not self.exists(self.opf_path):
            raise EpubError("找不到 OPF 包文件（container.xml 缺失或无效）")
        self.opf_dir = posixpath.dirname(self.opf_path)

    def _parse_opf(self) -> None:
        self.opf_text = self.read_text(self.opf_path)
        try:
            root = ET.fromstring(self.opf_text)
        except ET.ParseError as exc:
            self.opf_parse_error = str(exc)
            self._parse_opf_regex()
            return

        self.version = (root.get("version") or "").strip()
        self.unique_identifier = root.get("unique-identifier") or ""

        metadata_el = next(
            (c for c in root if localname(c.tag) == "metadata"), None
        )
        metadata: Dict[str, object] = {
            "titles": [],
            "identifiers": [],
            "creators": [],
            "contributors": [],
            "languages": [],
            "dates": [],
            "modified": "",
            "cover_id": "",
            "publisher": "",
            "description": "",
        }
        if metadata_el is not None:
            for el in list(metadata_el):
                tag = localname(el.tag)
                text = normalize_space("".join(el.itertext()))
                if tag == "title":
                    metadata["titles"].append(text)
                elif tag == "identifier":
                    metadata["identifiers"].append(
                        {
                            "id": el.get("id") or "",
                            "value": text,
                            "scheme": el.get(
                                "{%s}scheme" % OPF_NS, ""
                            )
                            or el.get("scheme", ""),
                        }
                    )
                elif tag == "creator":
                    metadata["creators"].append(text)
                elif tag == "contributor":
                    metadata["contributors"].append(text)
                elif tag == "language":
                    metadata["languages"].append(text)
                elif tag == "date":
                    metadata["dates"].append(text)
                elif tag == "publisher":
                    metadata["publisher"] = text
                elif tag == "description":
                    metadata["description"] = text
                elif tag == "meta":
                    prop = el.get("property") or ""
                    name = el.get("name") or ""
                    if prop == "dcterms:modified":
                        metadata["modified"] = text
                    elif name.lower() == "cover":
                        metadata["cover_id"] = el.get("content") or ""
        self.metadata = metadata

        manifest_el = next(
            (c for c in root if localname(c.tag) == "manifest"), None
        )
        if manifest_el is not None:
            for el in list(manifest_el):
                if localname(el.tag) != "item":
                    continue
                self.manifest.append(
                    {
                        "id": el.get("id") or "",
                        "href": (el.get("href") or "").replace("\\", "/"),
                        "media_type": (el.get("media-type") or "").strip().lower(),
                        "properties": (el.get("properties") or "").strip(),
                        "fallback": el.get("fallback") or "",
                    }
                )

        spine_el = next(
            (c for c in root if localname(c.tag) == "spine"), None
        )
        if spine_el is not None:
            self.spine_toc = spine_el.get("toc") or ""
            for el in list(spine_el):
                if localname(el.tag) == "itemref":
                    idref = el.get("idref") or ""
                    if idref:
                        self.spine.append(idref)

    def _parse_opf_regex(self) -> None:
        m = re.search(r"<package\b[^>]*\bversion\s*=\s*['\"]([^'\"]+)", self.opf_text, re.I)
        self.version = m.group(1) if m else ""
        m = re.search(
            r"<package\b[^>]*\bunique-identifier\s*=\s*['\"]([^'\"]+)",
            self.opf_text,
            re.I,
        )
        self.unique_identifier = m.group(1) if m else ""

        for m in re.finditer(r"<item\b([^>]*)/?>", self.opf_text, re.I):
            attrs = parse_attrs(m.group(1))
            self.manifest.append(
                {
                    "id": attrs.get("id", ""),
                    "href": attrs.get("href", "").replace("\\", "/"),
                    "media_type": attrs.get("media-type", "").lower(),
                    "properties": attrs.get("properties", ""),
                    "fallback": attrs.get("fallback", ""),
                }
            )
        for m in re.finditer(r"<itemref\b([^>]*)/?>", self.opf_text, re.I):
            attrs = parse_attrs(m.group(1))
            if attrs.get("idref"):
                self.spine.append(attrs["idref"])
        m = re.search(r"<spine\b([^>]*)>", self.opf_text, re.I)
        if m:
            self.spine_toc = parse_attrs(m.group(1)).get("toc", "")
        self.metadata = {
            "titles": re.findall(r"<dc:title\b[^>]*>(.*?)</dc:title>", self.opf_text, re.S | re.I),
            "languages": re.findall(
                r"<dc:language\b[^>]*>(.*?)</dc:language>", self.opf_text, re.S | re.I
            ),
            "identifiers": [],
            "creators": [],
            "contributors": [],
            "dates": [],
            "modified": "",
            "cover_id": "",
            "publisher": "",
            "description": "",
        }

    # -- filesystem --------------------------------------------------------

    def full_path(self, rel: str) -> str:
        return os.path.join(self.tmpdir or "", *rel.split("/"))

    def exists(self, rel: str) -> bool:
        # Compare exact package names; os.path.exists() would hide case
        # mismatches on macOS/Windows and defeat LINK-CASE detection.
        return rel in self.file_set

    def read_bytes(self, rel: str) -> bytes:
        with open(self.full_path(rel), "rb") as fh:
            return fh.read()

    def read_text(self, rel: str) -> str:
        text, _encoding, _bom = decode_bytes(self.read_bytes(rel))
        return text

    def write_text(self, rel: str, text: str) -> None:
        path = self.full_path(rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(text.encode("utf-8"))
        self.file_set.add(rel)
        self.lower_map[rel.lower()] = rel

    def resolve(self, base_rel: str, href: str) -> Optional[Tuple[str, str]]:
        """Resolve href relative to base_rel. Returns (package_path, fragment).

        Returns None for external URLs or paths escaping the package root.
        """
        if is_external_href(href):
            return None
        path, fragment = split_href(href)
        if not path:
            return base_rel, fragment
        if path.startswith("/"):
            target = posixpath.normpath(path.lstrip("/"))
        else:
            target = posixpath.normpath(
                posixpath.join(posixpath.dirname(base_rel), path)
            )
        if target == "." or target.startswith("../") or target == "..":
            return None
        return target, fragment

    def ids_for(self, rel: str) -> set:
        if rel in self._id_cache:
            return self._id_cache[rel]
        if rel in self.docs:
            ids = set(self.docs[rel].ids)
        elif self.exists(rel):
            text = self.read_text(rel)
            ids = {m.group(2) if m.group(2) is not None else m.group(3) for m in ID_RE.finditer(text)}
        else:
            ids = set()
        self._id_cache[rel] = ids
        return ids

    # -- documents ---------------------------------------------------------

    def reload_docs(self) -> None:
        self.docs = {}
        self._id_cache = {}
        manifest_paths = set()
        for item in self.manifest:
            href = str(item.get("href") or "")
            media_type = str(item.get("media_type") or "")
            if not href:
                continue
            resolved = self.resolve(self.opf_path, href)
            if not resolved:
                continue
            rel = resolved[0]
            manifest_paths.add(rel)
            if not self.exists(rel):
                continue
            if media_type in CONTENT_MEDIA_TYPES or rel.lower().endswith(CONTENT_EXTS):
                self.docs[rel] = self._load_doc(rel)
        if not self.docs:
            # Malformed packages: fall back to every XHTML/HTML file on disk.
            for rel in sorted(self.file_set):
                if rel.lower().endswith(CONTENT_EXTS):
                    self.docs[rel] = self._load_doc(rel)
                    manifest_paths.add(rel)
        self.extra_docs = sorted(
            p
            for p in self.file_set
            if p.lower().endswith(CONTENT_EXTS) and p not in manifest_paths
        )

    def _load_doc(self, rel: str) -> DocInfo:
        text, encoding, had_bom = decode_bytes(self.read_bytes(rel))
        doc = analyze_doc(rel, text)
        doc.encoding = encoding
        doc.had_bom = had_bom
        return doc

    def ordered_docs(self) -> List[DocInfo]:
        id_to_path: Dict[str, str] = {}
        for item in self.manifest:
            resolved = self.resolve(self.opf_path, str(item.get("href") or ""))
            if resolved:
                id_to_path[str(item.get("id") or "")] = resolved[0]
        ordered: List[DocInfo] = []
        seen = set()
        for idref in self.spine:
            rel = id_to_path.get(idref)
            if rel and rel in self.docs and rel not in seen:
                ordered.append(self.docs[rel])
                seen.add(rel)
        for rel in sorted(self.docs):
            if rel not in seen:
                ordered.append(self.docs[rel])
        return ordered

    def manifest_item(self, item_id: str) -> Optional[Dict[str, object]]:
        for item in self.manifest:
            if item.get("id") == item_id:
                return item
        return None

    def manifest_by_type(self, media_type: str) -> List[Dict[str, object]]:
        return [i for i in self.manifest if i.get("media_type") == media_type]

    def manifest_item_for_path(self, rel: str) -> Optional[Dict[str, object]]:
        for item in self.manifest:
            resolved = self.resolve(self.opf_path, str(item.get("href") or ""))
            if resolved and resolved[0] == rel:
                return item
        return None

    def nav_item(self) -> Optional[Dict[str, object]]:
        for item in self.manifest:
            props = str(item.get("properties") or "").split()
            if "nav" in props:
                return item
        return None

    def pack_path(self, rel: str) -> str:
        return self.full_path(rel)

    def package_stat(self) -> Dict[str, object]:
        total = 0
        if self.tmpdir:
            for root, _dirs, files in os.walk(self.tmpdir):
                for name in files:
                    try:
                        total += os.path.getsize(os.path.join(root, name))
                    except OSError:
                        pass
        zip_size = os.path.getsize(self.path) if os.path.exists(self.path) else total
        return {
            "file_count": len(self.file_set),
            "size_bytes": zip_size,
            "size_human": human_size(zip_size),
            "unpacked_bytes": total,
            "unpacked_human": human_size(total),
        }



# --- cover discovery ---------------------------------------------------------


_COVER_IMG_RE = re.compile(r"<(img|image)\b([^>]*?)/?>", re.S | re.I)


def guide_references(book: EpubBook) -> List[Dict[str, str]]:
    """Parse the OPF2 <guide> section without trusting its schema."""
    m = re.search(
        r"<guide\b[^>]*>(.*?)</guide\s*>", book.opf_text or "", re.S | re.I
    )
    if not m:
        return []
    refs: List[Dict[str, str]] = []
    for rm in re.finditer(r"<reference\b([^>]*?)/?>", m.group(1), re.S | re.I):
        attrs = parse_attrs(rm.group(1))
        refs.append(
            {
                "type": (attrs.get("type") or "").strip().lower(),
                "href": html_module.unescape(attrs.get("href") or "").strip(),
                "title": html_module.unescape(attrs.get("title") or "").strip(),
            }
        )
    return refs


def declared_cover_item(book: EpubBook) -> Optional[Dict[str, object]]:
    """Return the manifest item declared as the cover image, if valid."""
    if book.opf_parse_error:
        return None
    metadata = book.metadata or {}
    cover_id = str(metadata.get("cover_id") or "").strip()
    if cover_id:
        item = book.manifest_item(cover_id)
        if item is not None:
            resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
            if (
                resolved is not None
                and book.exists(resolved[0])
                and is_image_path(resolved[0], str(item.get("media_type") or ""))
            ):
                return item
    for item in book.manifest:
        props = str(item.get("properties") or "").split()
        if "cover-image" not in props:
            continue
        resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
        if (
            resolved is not None
            and book.exists(resolved[0])
            and is_image_path(resolved[0], str(item.get("media_type") or ""))
        ):
            return item
    return None


def has_legacy_cover_meta(book: EpubBook) -> bool:
    """Return True when <meta name="cover"> points at an existing image."""
    metadata = book.metadata or {}
    cover_id = str(metadata.get("cover_id") or "").strip()
    if not cover_id:
        return False
    item = book.manifest_item(cover_id)
    if item is None:
        return False
    resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
    return (
        resolved is not None
        and book.exists(resolved[0])
        and is_image_path(resolved[0], str(item.get("media_type") or ""))
    )


def _doc_image_refs(
    book: EpubBook, doc_rel: str, text: str
) -> List[Tuple[str, int, str]]:
    """Return [(resolved_image_rel, tag_offset, raw_src)] in document order."""
    out: List[Tuple[str, int, str]] = []
    for m in _COVER_IMG_RE.finditer(text or ""):
        tag = m.group(1).lower()
        attrs = parse_attrs(m.group(2))
        raw = (
            attr(attrs, "src")
            if tag == "img"
            else attr(attrs, "xlink:href", "href")
        )
        src = html_module.unescape(raw or "").strip()
        if not src or src.startswith("data:") or is_external_href(src):
            continue
        resolved = book.resolve(doc_rel, src)
        if resolved is None:
            continue
        image_rel = resolved[0]
        if not book.exists(image_rel):
            continue
        item = book.manifest_item_for_path(image_rel)
        media = str(item.get("media_type") or "") if item else ""
        if not is_image_path(image_rel, media):
            continue
        out.append((image_rel, m.start(), src))
    return out


def _cover_candidate(
    book: EpubBook, image_rel: str, source: str, width: int = 0, height: int = 0
) -> Dict[str, object]:
    if not width or not height:
        try:
            width, height = image_dimensions(book.read_bytes(image_rel))
        except Exception:
            width, height = 0, 0
    item = book.manifest_item_for_path(image_rel)
    return {
        "rel": image_rel,
        "item_id": str(item.get("id") or "") if item else "",
        "source": source,
        "width": int(width),
        "height": int(height),
    }


def _spine_doc_texts(book: EpubBook) -> List[Tuple[str, str]]:
    docs: List[Tuple[str, str]] = []
    seen = set()
    for idref in book.spine:
        item = book.manifest_item(idref)
        if item is None:
            continue
        resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
        if resolved is None:
            continue
        rel = resolved[0]
        if rel in seen or not book.exists(rel):
            continue
        seen.add(rel)
        if rel in book.docs:
            docs.append((rel, book.docs[rel].text))
        elif rel.lower().endswith(CONTENT_EXTS):
            docs.append((rel, book.read_text(rel)))
    return docs


def find_cover_image(book: EpubBook) -> Optional[Dict[str, object]]:
    """Find a plausible cover image when the OPF declares none.

    Priority: guide <reference type="cover">, then the first large portrait
    image near the top of the first spine documents, then a manifest image
    whose filename contains "cover".
    """
    if book.opf_parse_error:
        return None

    for ref in guide_references(book):
        if ref.get("type") != "cover" or not ref.get("href"):
            continue
        resolved = book.resolve(book.opf_path, ref["href"])
        if resolved is None:
            continue
        rel = resolved[0]
        if not book.exists(rel):
            continue
        item = book.manifest_item_for_path(rel)
        media = str(item.get("media_type") or "") if item else ""
        if is_image_path(rel, media):
            return _cover_candidate(book, rel, "guide")
        if rel in book.docs or rel.lower().endswith(CONTENT_EXTS):
            text = book.docs[rel].text if rel in book.docs else book.read_text(rel)
            refs = _doc_image_refs(book, rel, text)
            if refs:
                return _cover_candidate(book, refs[0][0], "guide")

    for doc_index, (doc_rel, text) in enumerate(_spine_doc_texts(book)[:5]):
        refs = _doc_image_refs(book, doc_rel, text)
        if not refs:
            continue
        body_m = re.search(r"<body\b[^>]*>", text, re.I)
        body_start = body_m.end() if body_m else 0
        for image_rel, pos, _src in refs:
            try:
                width, height = image_dimensions(book.read_bytes(image_rel))
            except Exception:
                width, height = 0, 0
            base = posixpath.basename(image_rel).lower()
            named_cover = "cover" in base
            before = (
                normalize_space(strip_tags(text[body_start:pos]))
                if pos >= body_start
                else ""
            )
            near_top = len(before) <= 120
            dims_ok = max(width, height) >= 300 and min(width, height) >= 180
            if not (dims_ok or named_cover):
                continue
            if not (near_top or named_cover):
                continue
            if doc_index > 2 and not named_cover:
                continue
            return _cover_candidate(book, image_rel, "spine", width, height)

    for item in book.manifest:
        href = str(item.get("href") or "")
        if "cover" not in posixpath.basename(href).lower():
            continue
        media = str(item.get("media_type") or "")
        if not is_image_path(href, media):
            continue
        resolved = book.resolve(book.opf_path, href)
        if resolved is None or not book.exists(resolved[0]):
            continue
        return _cover_candidate(book, resolved[0], "filename")
    return None


# --- document analysis -------------------------------------------------------


def analyze_doc(rel: str, text: str) -> DocInfo:
    title = ""
    m = TITLE_RE.search(text)
    if m:
        title = strip_tags(m.group(1))

    lang = ""
    m = HTML_TAG_RE.search(text)
    if m:
        attrs = parse_attrs(m.group(1))
        lang = attr(attrs, "lang", "xml:lang")

    ids: List[str] = []
    for m in ID_RE.finditer(text):
        value = m.group(2) if m.group(2) is not None else m.group(3)
        if value:
            ids.append(value)

    links: List[Dict[str, str]] = []
    for m in LINK_ATTR_RE.finditer(text):
        name = m.group(1).lower()
        value = m.group(2) if m.group(2) is not None else m.group(3)
        if value is not None:
            links.append({"attr": name, "value": value})

    noterefs: List[Dict[str, str]] = []
    for m in A_TAG_RE.finditer(text):
        attrs = parse_attrs(m.group(1))
        epub_type = attr(attrs, "epub:type")
        if "noteref" not in epub_type.split():
            continue
        noterefs.append(
            {
                "href": attr(attrs, "href"),
                "id": attr(attrs, "id"),
                "text": strip_tags(m.group(2)),
            }
        )

    footnotes: List[Dict[str, str]] = []
    for m in NOTE_ELEM_RE.finditer(text):
        attrs = parse_attrs(m.group(2))
        epub_type = attr(attrs, "epub:type")
        if not ({"footnote", "endnote"} & set(epub_type.split())):
            continue
        item_id = attr(attrs, "id")
        if item_id:
            footnotes.append({"id": item_id, "type": epub_type})

    private_notes: List[Dict[str, object]] = []
    for m in EMPTY_PRIVATE_RE.finditer(text):
        attrs = parse_attrs(m.group(2))
        key, value = _note_attr(attrs)
        if key:
            private_notes.append(
                {
                    "tag": m.group(1).lower(),
                    "attr": key,
                    "text": value,
                    "inner": "",
                    "empty": True,
                }
            )
    for m in NONEMPTY_PRIVATE_RE.finditer(text):
        attrs = parse_attrs(m.group(2))
        key, value = _note_attr(attrs)
        if not key:
            continue
        inner = m.group(3) or ""
        if re.fullmatch(r"\s*", inner):
            continue  # already counted by EMPTY_PRIVATE_RE
        if len(strip_tags(inner)) <= 2:
            # A visible "注" label is still a private note reference.
            private_notes.append(
                {
                    "tag": m.group(1).lower(),
                    "attr": key,
                    "text": value,
                    "inner": strip_tags(inner),
                    "empty": False,
                }
            )

    xml_error = ""
    try:
        ET.fromstring(text)
    except ET.ParseError as exc:
        xml_error = str(exc)

    return DocInfo(
        rel=rel,
        text=text,
        encoding="utf-8",
        title=title,
        lang=lang,
        script=detect_script(text),
        ids=ids,
        noterefs=noterefs,
        footnotes=footnotes,
        private_notes=private_notes,
        links=links,
        xml_error=xml_error,
    )


def _note_attr(attrs: Dict[str, str]) -> Tuple[str, str]:
    # WeRead uses "footernote" (footer note), not "footnote"; accept both plus
    # the less common "endnote" spellings.
    markers = ("footnote", "footernote", "endnote", "endernote")
    for key, value in attrs.items():
        if not key.startswith("data-"):
            continue
        if any(marker in key for marker in markers):
            if (value or "").strip():
                return key, value
    return "", ""


# --- NCX ---------------------------------------------------------------------


def parse_ncx(text: str) -> List[Dict[str, object]]:
    root = ET.fromstring(text)
    nav_map = next((el for el in root.iter() if localname(el.tag) == "navmap"), None)
    if nav_map is None:
        return []

    def walk(node: ET.Element) -> Optional[Dict[str, object]]:
        if localname(node.tag) != "navpoint":
            return None
        label = ""
        src = ""
        for child in node:
            tag = localname(child.tag)
            if tag == "navlabel":
                label = normalize_space("".join(child.itertext()))
            elif tag == "content":
                src = child.get("src") or ""
        children = []
        for child in node:
            item = walk(child)
            if item:
                children.append(item)
        return {"label": label, "src": src, "children": children}

    return [item for item in (walk(c) for c in nav_map) if item]


def flatten_ncx(
    entries: Sequence[Dict[str, object]], parent_label: str = ""
) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for entry in entries:
        label = str(entry.get("label") or "")
        src = str(entry.get("src") or "")
        out.append({"label": label, "src": src, "parent": parent_label})
        out.extend(flatten_ncx(entry.get("children") or [], label or parent_label))
    return out


def ncx_title_map(entries: Sequence[Dict[str, object]]) -> Dict[str, str]:
    """Map package path -> best human title, preferring a non-numeric parent."""
    mapping: Dict[str, str] = {}
    for item in flatten_ncx(entries):
        src = item["src"]
        if not src:
            continue
        path = src.split("#", 1)[0]
        label = item["label"].strip()
        parent = item["parent"].strip()
        if re.fullmatch(r"\d+", label) and parent:
            label = parent
        if path and label and path not in mapping:
            mapping[path] = label
    return mapping


# --- single-document chapter split planning ----------------------------------

SPLIT_BLOCK_TAGS = {
    "address",
    "article",
    "aside",
    "blockquote",
    "div",
    "footer",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "main",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "ul",
}
_TAG_SCAN_RE = re.compile(
    r"<!--.*?-->|<\?.*?\?>|<!\[CDATA\[.*?\]\]>|<![^>]*>|</?\s*[A-Za-z][^>]*>",
    re.S,
)


def linear_spine_paths(book: "EpubBook") -> List[str]:
    """Return content-document paths in spine order, skipping linear="no"."""
    non_linear = set()
    for match in re.finditer(r"<itemref\b([^>]*?)/?>", book.opf_text or "", re.I):
        attrs = parse_attrs(match.group(1))
        if attrs.get("idref") and attrs.get("linear", "").lower() == "no":
            non_linear.add(attrs["idref"])
    id_to_path: Dict[str, str] = {}
    for item in book.manifest:
        resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
        if resolved:
            id_to_path[str(item.get("id") or "")] = resolved[0]
    out: List[str] = []
    seen = set()
    for idref in book.spine:
        if idref in non_linear:
            continue
        rel = id_to_path.get(idref)
        if rel and rel in book.docs and rel not in seen:
            out.append(rel)
            seen.add(rel)
    return out


def parse_nav_toc(text: str) -> List[Dict[str, object]]:
    """Parse top-level entries of an EPUB3 nav document's toc nav."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []
    toc_nav = None
    for el in root.iter():
        if localname(el.tag) != "nav":
            continue
        etype = (
            el.get("{%s}type" % EPUB_NS)
            or el.get("type")
            or ""
        )
        role = el.get("role") or ""
        if "toc" in etype.split() or "doc-toc" in role.split():
            toc_nav = el
            break
    if toc_nav is None:
        return []
    ol = next((el for el in toc_nav.iter() if localname(el.tag) == "ol"), None)
    if ol is None:
        return []
    entries: List[Dict[str, object]] = []
    for li in list(ol):
        if localname(li.tag) != "li":
            continue
        anchor = next(
            (
                el
                for el in li.iter()
                if localname(el.tag) == "a" and (el.get("href") or "").strip()
            ),
            None,
        )
        if anchor is None:
            continue
        entries.append(
            {
                "label": normalize_space("".join(anchor.itertext())),
                "src": anchor.get("href") or "",
                "children": [],
            }
        )
    return entries


def _toc_sources(book: "EpubBook") -> List[Tuple[str, str, List[Dict[str, object]]]]:
    sources: List[Tuple[str, str, List[Dict[str, object]]]] = []
    for item in book.manifest_by_type("application/x-dtbncx+xml"):
        resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
        if not resolved or not book.exists(resolved[0]):
            continue
        try:
            entries = parse_ncx(book.read_text(resolved[0]))
        except (ET.ParseError, OSError):
            continue
        if entries:
            sources.append(("ncx", resolved[0], entries))
    nav = book.nav_item()
    if nav:
        resolved = book.resolve(book.opf_path, str(nav.get("href") or ""))
        if resolved and book.exists(resolved[0]):
            entries = parse_nav_toc(book.read_text(resolved[0]))
            if entries:
                sources.append(("nav", resolved[0], entries))
    return sources


def _id_positions(text: str) -> Tuple[Dict[str, int], Dict[str, int]]:
    positions: Dict[str, int] = {}
    counts: Dict[str, int] = {}
    for match in ID_RE.finditer(text):
        value = match.group(2) if match.group(2) is not None else match.group(3)
        counts[value] = counts.get(value, 0) + 1
        positions.setdefault(value, match.start())
    return positions, counts


def _body_bounds(text: str) -> Optional[Tuple[int, int]]:
    open_match = re.search(r"<body\b[^>]*>", text, re.I)
    if not open_match:
        return None
    close_match = re.search(r"</body\s*>", text[open_match.end() :], re.I)
    if not close_match:
        return None
    return open_match.end(), open_match.end() + close_match.start()


def _tag_start_for_id(
    text: str, pos: int, body_start: int, body_end: int
) -> Optional[Tuple[int, str]]:
    tag_start = text.rfind("<", body_start, pos)
    if tag_start < 0:
        return None
    if text.rfind(">", body_start, pos) > tag_start:
        return None
    tag_end = text.find(">", pos, body_end)
    if tag_end < 0:
        return None
    tag_text = text[tag_start : tag_end + 1]
    if not re.match(r"<\s*[A-Za-z]", tag_text):
        return None
    return tag_start, tag_text


def _top_level_at(text: str, body_start: int, tag_start: int) -> bool:
    stack: List[str] = []
    for match in _TAG_SCAN_RE.finditer(text, body_start, tag_start):
        token = match.group(0)
        if token.startswith(("<!--", "<?", "<![CDATA[", "<!")):
            continue
        if token.startswith("</"):
            name = re.match(r"</\s*([A-Za-z][\w:.-]*)", token)
            if not name:
                return False
            tag = localname(name.group(1))
            if stack and stack[-1] == tag:
                stack.pop()
            else:
                return False
        else:
            if token.rstrip().endswith("/>"):
                continue
            name = re.match(r"<\s*([A-Za-z][\w:.-]*)", token)
            if name:
                stack.append(localname(name.group(1)))
    return not stack


def split_plan(book: "EpubBook") -> Dict[str, object]:
    """Inspect whether a single-file book can be split at top-level TOC anchors."""
    plan: Dict[str, object] = {
        "detected": False,
        "safe": False,
        "reason": "",
        "spine_count": 0,
        "doc": "",
        "toc_source": "",
        "toc_rel": "",
        "entry_count": 0,
        "entries": [],
        "body_start": 0,
        "body_end": 0,
    }
    if book.encryption:
        plan["reason"] = "文件受 DRM/加密保护"
        return plan
    if book.opf_parse_error:
        plan["reason"] = "OPF 不是良构 XML"
        return plan
    docs = linear_spine_paths(book)
    plan["spine_count"] = len(docs)
    if len(docs) != 1:
        plan["reason"] = "线性 spine 内容文档数为 %d，不是 1" % len(docs)
        return plan
    doc = docs[0]
    plan["doc"] = doc
    if not book.exists(doc):
        plan["reason"] = "正文文档不存在：%s" % doc
        return plan
    nav = book.nav_item()
    nav_rel = ""
    if nav:
        resolved = book.resolve(book.opf_path, str(nav.get("href") or ""))
        if resolved:
            nav_rel = resolved[0]
    if nav_rel == doc:
        plan["reason"] = "唯一的正文文档同时是 EPUB3 导航文档"
        return plan
    text = book.read_text(doc)
    best = None
    last_why = "未找到 NCX 或 EPUB3 导航中的顶层目录项"
    for source, toc_rel, entries in _toc_sources(book):
        if len(entries) < 2:
            last_why = "顶层目录项不足 2 个"
            continue
        resolved_entries: List[Tuple[str, str]] = []
        valid = True
        for entry in entries:
            label = normalize_space(str(entry.get("label") or ""))
            src = str(entry.get("src") or "")
            target = book.resolve(toc_rel, src)
            if target is None:
                valid = False
                last_why = "顶层目录项无法解析：%s" % src
                break
            path, fragment = target
            if path != doc:
                valid = False
                last_why = "顶层目录项并非都指向唯一正文文档"
                break
            if not fragment:
                valid = False
                last_why = "顶层目录项没有片断锚点"
                break
            resolved_entries.append((label, fragment))
        if not valid:
            continue
        positions, counts = _id_positions(text)
        infos = []
        previous = -1
        for label, fragment in resolved_entries:
            if fragment not in positions:
                valid = False
                last_why = "目录锚点在正文中不存在：%s" % fragment
                break
            pos = positions[fragment]
            if pos <= previous:
                valid = False
                last_why = "目录锚点顺序与文档顺序不一致"
                break
            infos.append(
                {
                    "label": label or "未命名章节",
                    "id": fragment,
                    "pos": pos,
                    "count": counts.get(fragment, 0),
                }
            )
            previous = pos
        if valid and len(infos) >= 2:
            best = (source, toc_rel, infos)
            break
    if best is None:
        plan["reason"] = last_why
        return plan
    source, toc_rel, infos = best
    plan.update(
        {
            "detected": True,
            "toc_source": source,
            "toc_rel": toc_rel,
            "entry_count": len(infos),
            "entries": infos,
        }
    )
    bounds = _body_bounds(text)
    if not bounds:
        plan["reason"] = "无法定位 <body> 范围"
        return plan
    body_start, body_end = bounds
    plan["body_start"] = body_start
    plan["body_end"] = body_end
    for entry in infos:
        pos = int(entry["pos"])
        if not (body_start <= pos < body_end):
            plan["reason"] = "目录锚点不在 <body> 内：%s" % entry["id"]
            return plan
        if int(entry["count"]) > 1:
            plan["reason"] = "目录锚点 id 重复：%s" % entry["id"]
            return plan
        located = _tag_start_for_id(text, pos, body_start, body_end)
        if located is None:
            plan["reason"] = "目录锚点不在开始标签内：%s" % entry["id"]
            return plan
        tag_start, tag_text = located
        name_match = re.match(r"<\s*([A-Za-z][\w:.-]*)", tag_text)
        if not name_match:
            plan["reason"] = "无法识别目录锚点标签：%s" % entry["id"]
            return plan
        tag = localname(name_match.group(1))
        if tag not in SPLIT_BLOCK_TAGS:
            plan["reason"] = "目录锚点不是块级元素：%s（<%s>）" % (entry["id"], tag)
            return plan
        if not _top_level_at(text, body_start, tag_start):
            plan["reason"] = "目录锚点嵌套在块级元素内：%s" % entry["id"]
            return plan
        entry["tag_start"] = tag_start
    starts = [int(entry["tag_start"]) for entry in infos]
    if any(a >= b for a, b in zip(starts, starts[1:])) or starts[0] >= body_end:
        plan["reason"] = "目录边界无法形成有序分段"
        return plan
    plan["safe"] = True
    return plan


# --- analyzer ----------------------------------------------------------------


PROFILE_PREFIXES = {
    "open": ("PKG-", "OPF-", "NAV-", "NCX-", "XML-", "XHTML-", "ENC-", "RESOURCE-"),
    "footnote": (
        "NOTE-",
        "CSS-",
        "XHTML-NS",
        "LINK-DANGLING",
        "ID-DUPLICATE",
        "OPF-VERSION",
        "PAGE-",
    ),
    "encoding": ("ENC-", "XML-ENTITY", "XML-PARSE"),
    "toc": (
        "NAV-",
        "NCX-",
        "OPF-SPINE",
        "SPINE-SINGLE-DOC",
        "LINK-DANGLING",
        "ID-DUPLICATE",
    ),
    "layout": ("CSS-", "RESOURCE-", "LINK-", "OPF-METADATA", "PAGE-", "TEXT-", "COVER-"),
}

PROFILE_LABELS = {
    "auto": "自动",
    "open": "打不开/导入失败",
    "footnote": "注释/脚注",
    "encoding": "编码/乱码",
    "toc": "目录/跳转",
    "layout": "排版/资源",
    "deep": "完整",
}

SEVERITY_LABELS = {"error": "错误", "warning": "警告", "info": "提示"}


class Analyzer:
    def __init__(self, book: EpubBook):
        self.book = book
        self.issues: Dict[str, Finding] = {}
        self.counts: Dict[str, int] = {
            "private_notes": 0,
            "noterefs": 0,
            "footnotes": 0,
            "endnote_links": 0,
            "endnote_paragraphs": 0,
            "note_icons": 0,
            "inline_notes": 0,
            "ad_pages": 0,
            "cjk_spaces": 0,
            "pdf_artifacts": 0,
            "punct_ambiguous": 0,
        }
        self._noteref_targets: set = set()
        self._footnote_ids: List[Tuple[str, str]] = []
        self.removal_plan: Dict[str, object] = {
            "remove": [],
            "keep": [],
            "reasons": {},
            "scores": {},
            "command": "",
        }
        self._run()

    def _issue(
        self,
        code: str,
        severity: str,
        message: str,
        file: str = "",
        repair: str = "",
        evidence: str = "",
        count: int = 1,
    ) -> None:
        finding = self.issues.get(code)
        if finding is None:
            self.issues[code] = Finding(
                code=code,
                severity=severity,
                message=message,
                count=count,
                files=[file] if file else [],
                repair=repair,
                evidence=truncate(evidence) if evidence else "",
            )
        else:
            finding.count += count
            if file and file not in finding.files and len(finding.files) < 8:
                finding.files.append(file)
            if evidence and not finding.evidence:
                finding.evidence = truncate(evidence)

    def _run(self) -> None:
        self._check_package()
        self._check_opf()
        self._check_single_doc_split()
        self._check_cover()
        self._check_docs()
        self._check_numbered_notes()
        self._check_note_icons()
        self._check_ads()
        self._check_cjk_spaces()
        self._check_pdf_artifacts()
        self._check_ambiguous_punctuation()
        self._check_css()
        self._check_orphans()

    # -- package -----------------------------------------------------------

    def _check_package(self) -> None:
        book = self.book
        first = book.first_zip_info
        if first is None:
            self._issue("PKG-ZIP", "error", "ZIP 内没有文件。", repair="packaging")
        else:
            if first.filename != "mimetype":
                self._issue(
                    "PKG-MIMETYPE",
                    "error",
                    "mimetype 不是压缩包的第一条。",
                    repair="packaging",
                    evidence=first.filename,
                )
            elif first.compress_type != zipfile.ZIP_STORED:
                self._issue(
                    "PKG-MIMETYPE",
                    "error",
                    "mimetype 被压缩，OCF 要求以 STORE 方式存放。",
                    repair="packaging",
                )
            elif book.mimetype_content.strip() != "application/epub+zip":
                self._issue(
                    "PKG-MIMETYPE",
                    "error",
                    "mimetype 内容不是 application/epub+zip。",
                    repair="packaging",
                    evidence=book.mimetype_content,
                )
        if book.bad_zip_member:
            self._issue(
                "PKG-ZIP",
                "error",
                "ZIP 内有损坏的成员，解压可能不完整。",
                repair="packaging",
                evidence=book.bad_zip_member,
            )
        if book.encryption:
            self._issue(
                "PKG-ENCRYPTION",
                "error",
                "检测到 META-INF/encryption.xml：文件可能受 DRM/加密保护。",
                repair="",
            )
        if not book.container_ok:
            self._issue(
                "PKG-CONTAINER",
                "error",
                "META-INF/container.xml 缺失或无法解析。",
                repair="packaging",
            )
        if not book.spine:
            self._issue("OPF-SPINE", "error", "spine 为空，阅读器不知道正文顺序。", repair="")

    # -- OPF ---------------------------------------------------------------

    def _check_opf(self) -> None:
        book = self.book
        if book.opf_parse_error:
            self._issue(
                "OPF-PARSE",
                "error",
                "OPF 不是良构 XML，阅读器可能直接打不开。",
                file=book.opf_path,
                repair="",
                evidence=book.opf_parse_error,
            )
            return

        version = (book.version or "").strip()
        if version.startswith("2"):
            self._issue(
                "OPF-VERSION",
                "warning",
                "这是 EPUB 2.0；若要用标准弹窗脚注，需要补 EPUB3 语义/nav。",
                file=book.opf_path,
                repair="epub3",
                evidence="version=%s" % version,
            )
        elif version and not version.startswith("3"):
            self._issue(
                "OPF-VERSION",
                "error",
                "无法识别的 EPUB 版本：%s" % version,
                file=book.opf_path,
                evidence="version=%s" % version,
            )

        metadata = book.metadata or {}
        titles = metadata.get("titles") or []
        languages = metadata.get("languages") or []
        identifiers = metadata.get("identifiers") or []
        if not titles:
            self._issue("OPF-METADATA", "error", "缺少 dc:title。", repair="metadata")
        if not languages:
            self._issue("OPF-METADATA", "error", "缺少 dc:language。", repair="metadata")
        if not identifiers:
            self._issue("OPF-METADATA", "error", "缺少 dc:identifier。", repair="metadata")
        else:
            unique = book.unique_identifier
            if unique and not any(i.get("id") == unique for i in identifiers):
                self._issue(
                    "OPF-METADATA",
                    "error",
                    "unique-identifier 指向的 dc:identifier 不存在。",
                    evidence=unique,
                    repair="metadata",
                )
        if version.startswith("3") and not metadata.get("modified"):
            self._issue(
                "OPF-METADATA",
                "error",
                "EPUB3 缺少 dcterms:modified。",
                repair="epub3",
            )

        # manifest
        seen_ids: Dict[str, int] = {}
        seen_hrefs: Dict[str, int] = {}
        manifest_ids = set()
        for item in book.manifest:
            item_id = str(item.get("id") or "")
            href = str(item.get("href") or "")
            if not item_id:
                self._issue("OPF-MANIFEST", "error", "manifest 中有 item 缺少 id。", repair="")
                continue
            manifest_ids.add(item_id)
            seen_ids[item_id] = seen_ids.get(item_id, 0) + 1
            if href:
                seen_hrefs[href] = seen_hrefs.get(href, 0) + 1
            if not href:
                self._issue(
                    "OPF-MANIFEST",
                    "error",
                    "manifest item 缺少 href。",
                    file=book.opf_path,
                    evidence=item_id,
                )
                continue
            resolved = book.resolve(book.opf_path, href)
            if resolved is None:
                self._issue(
                    "OPF-MANIFEST",
                    "error",
                    "manifest href 越界：%s" % href,
                    file=book.opf_path,
                    evidence=item_id,
                )
            elif not book.exists(resolved[0]):
                actual = book.lower_map.get(resolved[0].lower())
                if actual:
                    self._issue(
                        "LINK-CASE",
                        "warning",
                        "manifest 路径大小写不匹配：%s → %s" % (href, actual),
                        file=book.opf_path,
                        repair="resources",
                        evidence=item_id,
                    )
                else:
                    self._issue(
                        "OPF-MANIFEST",
                        "error",
                        "manifest 指向的文件不存在：%s" % href,
                        file=book.opf_path,
                        evidence=item_id,
                    )
        for item_id, count in seen_ids.items():
            if count > 1:
                self._issue(
                    "OPF-MANIFEST",
                    "error",
                    "manifest 中 id 重复：%s" % item_id,
                    file=book.opf_path,
                    count=count - 1,
                )
        for href, count in seen_hrefs.items():
            if count > 1:
                self._issue(
                    "OPF-MANIFEST",
                    "warning",
                    "manifest 中 href 重复：%s" % href,
                    file=book.opf_path,
                    count=count - 1,
                )

        # spine
        for idref in book.spine:
            if idref not in manifest_ids:
                self._issue(
                    "OPF-SPINE",
                    "error",
                    "spine 引用了不存在的 manifest id：%s" % idref,
                    file=book.opf_path,
                    evidence=idref,
                )
        if book.spine_toc and book.spine_toc not in manifest_ids:
            self._issue(
                "OPF-SPINE",
                "error",
                "spine 的 toc 属性指向不存在的 id：%s" % book.spine_toc,
                file=book.opf_path,
                repair="nav",
                evidence=book.spine_toc,
            )

        # cover
        cover_id = str(metadata.get("cover_id") or "")
        if cover_id and not book.manifest_item(cover_id):
            self._issue(
                "OPF-METADATA",
                "warning",
                "cover 元数据指向不存在的 manifest id：%s" % cover_id,
                repair="cover",
                evidence=cover_id,
            )

        # nav / ncx
        nav = book.nav_item()
        if version.startswith("3") and nav is None:
            self._issue(
                "NAV-MISSING",
                "error",
                "EPUB3 缺少 properties=\"nav\" 的导航文档。",
                repair="nav",
            )
        if nav is not None:
            resolved = book.resolve(book.opf_path, str(nav.get("href") or ""))
            if resolved is None or not book.exists(resolved[0]):
                self._issue(
                    "NAV-MISSING",
                    "error",
                    "导航文档不存在：%s" % nav.get("href"),
                    repair="nav",
                )
            else:
                self._check_nav_doc(resolved[0])

        ncx_items = book.manifest_by_type("application/x-dtbncx+xml")
        if version.startswith("2") and not ncx_items:
            self._issue(
                "NCX-MISSING",
                "warning",
                "EPUB2 缺少 NCX 目录；旧阅读器可能没有目录。",
                repair="nav",
            )
        for item in ncx_items:
            resolved = book.resolve(book.opf_path, str(item.get("href") or ""))
            if resolved is None or not book.exists(resolved[0]):
                self._issue(
                    "NCX-BROKEN",
                    "error",
                    "NCX 文件不存在：%s" % item.get("href"),
                    repair="nav",
                )
                continue
            try:
                entries = parse_ncx(book.read_text(resolved[0]))
            except ET.ParseError as exc:
                self._issue(
                    "NCX-BROKEN",
                    "error",
                    "NCX 不是良构 XML。",
                    file=resolved[0],
                    repair="nav",
                    evidence=str(exc),
                )
                continue
            for entry in flatten_ncx(entries):
                src = entry.get("src") or ""
                target = book.resolve(resolved[0], src)
                if target is None or not book.exists(target[0]):
                    self._issue(
                        "NCX-BROKEN",
                        "error",
                        "NCX 指向不存在的文件：%s" % src,
                        file=resolved[0],
                        evidence=entry.get("label", ""),
                    )

    def _check_single_doc_split(self) -> None:
        try:
            plan = split_plan(self.book)
        except Exception:
            return
        if not plan.get("detected"):
            return
        doc = str(plan.get("doc") or "")
        count = int(plan.get("entry_count") or 0)
        safe = bool(plan.get("safe"))
        message = (
            "整本书的 %d 个顶层章节都放在同一个 spine 文档中；"
            "按 spine 项计章的阅读器会把全书当成一章，进度/章名可能停在第一项。"
            % count
        )
        evidence = "spine=1, top_toc=%d, doc=%s" % (count, doc)
        if not safe and plan.get("reason"):
            evidence += "；自动拆分不可用：%s" % plan.get("reason")
        self._issue(
            "SPINE-SINGLE-DOC",
            "warning",
            message,
            file=doc,
            repair="split" if safe else "",
            evidence=evidence,
        )

    def _check_nav_doc(self, rel: str) -> None:
        book = self.book
        try:
            text = book.read_text(rel)
            ET.fromstring(text)
        except (ET.ParseError, OSError) as exc:
            self._issue(
                "NAV-BROKEN",
                "error",
                "导航文档不是良构 XML。",
                file=rel,
                repair="nav",
                evidence=str(exc),
            )
            return
        if "epub:type" not in text or "toc" not in text:
            self._issue(
                "NAV-BROKEN",
                "warning",
                "导航文档里找不到 epub:type=\"toc\"。",
                file=rel,
                repair="nav",
            )
        for m in LINK_ATTR_RE.finditer(text):
            value = m.group(2) if m.group(2) is not None else m.group(3)
            if not value or is_external_href(value):
                continue
            target = book.resolve(rel, value)
            if target is None or not book.exists(target[0]):
                self._issue(
                    "NAV-BROKEN",
                    "error",
                    "导航链接指向不存在的文件：%s" % value,
                    file=rel,
                    repair="nav",
                )
            elif target[1] and target[1] not in book.ids_for(target[0]):
                self._issue(
                    "NAV-BROKEN",
                    "error",
                    "导航链接指向不存在的锚点：%s" % value,
                    file=rel,
                    repair="nav",
                )

    # -- documents ---------------------------------------------------------

    def _check_cover(self) -> None:
        book = self.book
        if book.opf_parse_error:
            return
        declared = declared_cover_item(book)
        metadata = book.metadata or {}
        metadata_cover = str(metadata.get("cover_id") or "").strip()
        if declared is not None:
            if metadata_cover or has_legacy_cover_meta(book):
                return
            resolved = book.resolve(
                book.opf_path, str(declared.get("href") or "")
            )
            rel = resolved[0] if resolved is not None else str(declared.get("href") or "")
            self._issue(
                "COVER-COMPAT",
                "warning",
                "封面只通过 EPUB3 的 cover-image 属性声明，缺少旧阅读器使用的 "
                "<meta name=\"cover\">、封面页和 guide 引用；掌阅 iReader 等"
                "阅读器可能不显示封面。",
                file=book.opf_path,
                repair="cover",
                evidence="封面图片：%s（item id=%s）"
                % (rel, declared.get("id") or ""),
            )
            return
        property_cover = any(
            "cover-image" in str(item.get("properties") or "").split()
            for item in book.manifest
        )
        if metadata_cover or property_cover:
            # Broken declarations are reported by OPF checks.
            return
        candidate = find_cover_image(book)
        if candidate is not None:
            dims = ""
            if candidate.get("width") and candidate.get("height"):
                dims = "（%dx%d）" % (candidate["width"], candidate["height"])
            self._issue(
                "COVER-MISSING",
                "warning",
                "缺少封面声明（没有 <meta name=\"cover\"> 或 cover-image 属性），"
                "Apple Books 等阅读器可能无法在书库显示封面。",
                file=book.opf_path,
                repair="cover",
                evidence="候选封面：%s%s" % (candidate["rel"], dims),
            )
        else:
            self._issue(
                "COVER-MISSING",
                "warning",
                "缺少封面声明，且没有找到可自动识别的封面图片；需要手动指定封面。",
                file=book.opf_path,
            )

    def _check_docs(self) -> None:
        book = self.book
        lang_counts: Dict[str, int] = {}
        for doc in book.ordered_docs():
            if doc.script:
                lang_counts[doc.script] = lang_counts.get(doc.script, 0) + 1

            self.counts["private_notes"] += doc.private_count
            self.counts["noterefs"] += len(doc.noterefs)
            self.counts["footnotes"] += len(doc.footnotes)

            if doc.private_count:
                self._issue(
                    "NOTE-PRIVATE",
                    "error",
                    "注释只存在于私有属性中，标准阅读器读不到。",
                    file=doc.rel,
                    repair="footnotes",
                    evidence="%s ×%d，例：%s"
                    % (
                        doc.private_notes[0].get("attr"),
                        doc.private_count,
                        doc.private_notes[0].get("text"),
                    ),
                    count=doc.private_count,
                )
                others = [n for n in doc.private_notes if not n.get("empty")]
                if others:
                    self._issue(
                        "NOTE-PRIVATE-OTHER",
                        "warning",
                        "私有注释元素内部还有可见文字，脚本不会自动改写，需人工确认。",
                        file=doc.rel,
                        evidence=str(others[0].get("inner")),
                        count=len(others),
                    )

            if doc.xml_error:
                self._issue(
                    "XML-PARSE",
                    "error",
                    "XHTML 不是良构 XML，阅读器可能渲染异常或直接打不开。",
                    file=doc.rel,
                    evidence=doc.xml_error,
                )
                if "entity" in doc.xml_error.lower():
                    self._issue(
                        "XML-ENTITY",
                        "error",
                        "文档包含未声明的 HTML 实体（如 &nbsp;）。",
                        file=doc.rel,
                        repair="entities",
                    )

            if "epub:type" in doc.text and "xmlns:epub" not in doc.text:
                self._issue(
                    "XHTML-NS-EPUB",
                    "error",
                    "使用了 epub:type，但 <html> 没有声明 xmlns:epub，语义不生效。",
                    file=doc.rel,
                    repair="epub3",
                )

            if not doc.title or re.fullmatch(r"\d+", doc.title.strip()):
                self._issue(
                    "XHTML-TITLE",
                    "info",
                    "文档标题为空或只是数字。",
                    file=doc.rel,
                    repair="titles",
                    evidence=doc.title,
                )

            if doc.script in ("zh", "ja", "ko") and not lang_matches(doc.script, doc.lang):
                self._issue(
                    "XHTML-LANG",
                    "warning",
                    "正文脚本是 %s，但 lang=%s。"
                    % (doc.script, doc.lang or "（空）"),
                    file=doc.rel,
                    repair="language",
                )

            if doc.encoding not in ("utf-8", "utf8", "ascii", "us-ascii"):
                self._issue(
                    "ENC-NON-UTF8",
                    "warning",
                    "文档编码是 %s，已按该编码读取；可转为 UTF-8。" % doc.encoding,
                    file=doc.rel,
                    repair="encoding",
                )

            seen_ids: Dict[str, int] = {}
            for item_id in doc.ids:
                seen_ids[item_id] = seen_ids.get(item_id, 0) + 1
            for item_id, count in seen_ids.items():
                if count > 1:
                    self._issue(
                        "ID-DUPLICATE",
                        "error",
                        "同一文档内 id 重复：%s" % item_id,
                        file=doc.rel,
                        evidence=item_id,
                        count=count - 1,
                    )

            for ref in doc.noterefs:
                href = ref.get("href") or ""
                if not href:
                    self._issue(
                        "NOTE-NOTEREF-DANGLING",
                        "error",
                        "noteref 没有 href。",
                        file=doc.rel,
                        evidence=ref.get("text", ""),
                    )
                    continue
                target = book.resolve(doc.rel, href)
                if target is None or not book.exists(target[0]):
                    self._issue(
                        "NOTE-NOTEREF-DANGLING",
                        "error",
                        "noteref 指向不存在的文件：%s" % href,
                        file=doc.rel,
                    )
                    continue
                if target[1]:
                    self._noteref_targets.add((target[0], target[1]))
                    if target[1] not in book.ids_for(target[0]):
                        self._issue(
                            "NOTE-NOTEREF-DANGLING",
                            "error",
                            "noteref 指向不存在的锚点：%s" % href,
                            file=doc.rel,
                            evidence=ref.get("text", ""),
                        )
                else:
                    self._issue(
                        "NOTE-NOTEREF-DANGLING",
                        "warning",
                        "noteref 没有指向锚点，只会跳到文件开头：%s" % href,
                        file=doc.rel,
                    )

            for note in doc.footnotes:
                self._footnote_ids.append((doc.rel, note["id"]))

            for link in doc.links:
                value = link.get("value") or ""
                if not value or is_external_href(value) or value.startswith("#"):
                    if value.startswith("#") and len(value) > 1:
                        frag = urllib.parse.unquote(value[1:])
                        if frag not in book.ids_for(doc.rel):
                            self._issue(
                                "LINK-DANGLING",
                                "error",
                                "锚点不存在：%s" % value,
                                file=doc.rel,
                            )
                    continue
                target = book.resolve(doc.rel, value)
                if target is None:
                    self._issue(
                        "LINK-DANGLING",
                        "error",
                        "链接越界或无法解析：%s" % value,
                        file=doc.rel,
                    )
                    continue
                rel, frag = target
                if not book.exists(rel):
                    if rel.lower() in book.lower_map:
                        self._issue(
                            "LINK-CASE",
                            "warning",
                            "路径大小写不匹配：%s → %s"
                            % (value, book.lower_map[rel.lower()]),
                            file=doc.rel,
                            repair="resources",
                            evidence=value,
                        )
                    else:
                        code = "RESOURCE-MISSING" if link.get("attr") == "src" else "LINK-DANGLING"
                        self._issue(
                            code,
                            "error",
                            "引用的文件不存在：%s" % value,
                            file=doc.rel,
                            evidence=value,
                        )
                    continue
                if frag and frag not in book.ids_for(rel):
                    self._issue(
                        "LINK-DANGLING",
                        "error",
                        "链接指向不存在的锚点：%s" % value,
                        file=doc.rel,
                        evidence=value,
                    )

        # Aggregate the dominant script for language advice.
        if lang_counts:
            dominant = max(lang_counts, key=lang_counts.get)
            if dominant in ("zh", "ja", "ko"):
                book.metadata["_dominant_script"] = dominant

    def _check_numbered_notes(self) -> None:
        sections = {}
        note_positions = set()
        note_total = 0
        for doc in self.book.ordered_docs():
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
                notes[number] = notes.get(number, 0) + 1
                note_total += 1
                note_positions.add((doc.rel, match.start(2) + lead.start()))
            if notes:
                sections[doc.rel] = notes

        if not sections:
            return

        body_links = 0
        broken = 0
        matched = 0
        files = []
        for doc in self.book.ordered_docs():
            for match in NOTE_LINK_RE.finditer(doc.text):
                if (doc.rel, match.start()) in note_positions:
                    continue
                attrs = parse_attrs(match.group(1))
                if "noteref" in attrs.get("epub:type", ""):
                    continue
                body_links += 1
                href = attrs.get("href", "")
                if "filepos" not in href:
                    continue
                broken += 1
                number = int(match.group(2))
                if any(number in notes for notes in sections.values()):
                    matched += 1
                if doc.rel not in files:
                    files.append(doc.rel)

        self.counts["endnote_links"] = body_links
        self.counts["endnote_paragraphs"] = note_total
        if broken:
            self._issue(
                "NOTE-NUMBERED-TOP",
                "warning",
                "数字编号注释仍指向章节顶部，没有指向具体注释段落。",
                file=files[0] if files else "",
                repair="endnotes",
                evidence="%d/%d 条可匹配注释段落" % (matched, broken),
                count=broken,
            )

    def _check_note_icons(self) -> None:
        icon_total = 0
        list_total = 0
        unmapped = 0
        files = []
        for doc in self.book.ordered_docs():
            icons = [
                match
                for match in SUP_ICON_RE.finditer(doc.text)
                if not inside_anchor(doc.text, match.start())
            ]
            lists = list(OL_NOTE_RE.finditer(doc.text))
            if not icons and not lists:
                continue
            if icons:
                counted_lists = lists
            else:
                counted_lists = [
                    match
                    for match in lists
                    if "epub:type" in match.group(2)
                    and "footnote" in match.group(2)
                ]
            icon_total += len(icons)
            list_total += len(counted_lists)
            if icons and doc.rel not in files:
                files.append(doc.rel)
            if icons and len(icons) != len(lists):
                unmapped += 1

        self.counts["note_icons"] = icon_total
        self.counts["inline_notes"] = list_total
        if icon_total:
            self._issue(
                "NOTE-ICON-IMAGE",
                "warning",
                "“注”是独立的 <sup><img> 图片，没有链接；点击会打开图片而不是注释。",
                file=files[0] if files else "",
                repair="note-icons",
                evidence="%d 个注图标 / %d 个内联注释" % (icon_total, list_total),
                count=icon_total,
            )
        if unmapped:
            self._issue(
                "NOTE-ICON-UNMAPPED",
                "warning",
                "注图标与内联注释数量不一致，脚本不会强行映射。",
                file=files[0] if files else "",
                count=unmapped,
            )

    def _toc_hrefs(self) -> set:
        hrefs = set()
        for item in self.book.manifest_by_type("application/x-dtbncx+xml"):
            resolved = self.book.resolve(
                self.book.opf_path, str(item.get("href") or "")
            )
            if not resolved or not self.book.exists(resolved[0]):
                continue
            try:
                entries = parse_ncx(self.book.read_text(resolved[0]))
            except ET.ParseError:
                continue
            for entry in flatten_ncx(entries):
                target = self.book.resolve(resolved[0], entry.get("src") or "")
                if target:
                    hrefs.add(target[0])
        nav = self.book.nav_item()
        if nav:
            resolved = self.book.resolve(
                self.book.opf_path, str(nav.get("href") or "")
            )
            if resolved and self.book.exists(resolved[0]):
                text = self.book.read_text(resolved[0])
                for match in LINK_ATTR_RE.finditer(text):
                    value = match.group(2) if match.group(2) is not None else match.group(3)
                    if not value or is_external_href(value):
                        continue
                    target = self.book.resolve(resolved[0], value)
                    if target:
                        hrefs.add(target[0])
        return hrefs

    def _check_ads(self) -> None:
        # Strong terms are specific to "free e-book / account funnel" ads;
        # weak terms (公众号, 服务号, 关注, 官网, 微博…) also appear on legitimate
        # copyright/colophon pages, so they never trigger PAGE-AD alone.
        strong_terms = (
            "免费得到",
            "免费获取",
            "免费领取",
            "免费下载",
            "回复链接",
            "回复书名",
            "回复数字",
            "回复关键词",
            "回复领取",
            "回复获取",
            "书单",
            "电子书下载",
            "电子书合集",
            "全网电子书",
            "网盘",
            "QQ",
            "加微信",
            "代找书",
            "找书服务",
            "z-library",
            "zlibrary",
        )
        very_strong_terms = (
            "免费得到",
            "免费获取",
            "免费领取",
            "免费下载",
            "电子书合集",
            "全网电子书",
            "网盘",
            "z-library",
            "zlibrary",
            "代找书",
            "找书服务",
            "加微信",
            "QQ群",
        )
        weak_terms = (
            "公众号",
            "服务号",
            "微信",
            "关注",
            "二维码",
            "扫码",
            "官网",
            "微博",
            "天猫",
            "京东",
        )
        legal_terms = (
            "ISBN",
            "书号",
            "CIP",
            "图书在版编目",
            "版权所有",
            "侵权必究",
            "出版发行",
            "版次",
            "印次",
            "印张",
            "字数",
            "定价",
            "责任编辑",
            "装帧设计",
        )
        contact_terms = ("官网", "微博", "天猫", "京东", "服务号")
        generic_titles = ("版权", "出版信息", "版权页", "关于本书", "图书在版编目")

        book_title = ((self.book.metadata or {}).get("titles") or [""])[0]
        toc_hrefs = self._toc_hrefs()
        order = {doc.rel: index for index, doc in enumerate(self.book.ordered_docs())}
        normalized = []
        ad_scores = {}
        ad_reasons = {}

        for doc in self.book.ordered_docs():
            text = doc.text
            plain = strip_tags(text)
            if len(plain) >= 50:
                normalized.append((doc.rel, plain))
            if len(text) > 5000:
                continue

            title = (doc.title or "").strip()
            legal_hits = [term for term in legal_terms if term in text]
            contact_hits = [term for term in contact_terms if term in text]
            has_public = ("公众号" in text or "服务号" in text or "微信" in text)
            strong_hits = [term for term in strong_terms if term in text]
            weak_hits = [term for term in weak_terms if term in text]
            generic_title = any(term in title for term in generic_titles)

            # Copyright / imprint / publisher-contact page: never an ad.
            if legal_hits or generic_title:
                continue
            if has_public and len(contact_hits) >= 2 and not strong_hits:
                continue

            if not has_public or not strong_hits:
                continue
            if len(strong_hits) < 2 and not any(
                term in text for term in very_strong_terms
            ):
                continue

            title_mismatch = bool(
                book_title
                and title
                and book_title not in title
                and title not in book_title
            )
            in_toc = doc.rel in toc_hrefs
            short = len(plain) <= 2000
            out_root = bool(re.search(r'(?:href|src)="\.\./', text))
            score = (
                0.55
                + 0.18 * len(strong_hits)
                + 0.03 * len(weak_hits)
                + 0.15 * title_mismatch
                + 0.05 * (not in_toc)
                + 0.05 * short
                + 0.05 * out_root
            )
            score = min(0.99, round(score, 2))

            reason_parts = ["强广告词：" + "/".join(strong_hits)]
            if weak_hits:
                reason_parts.append("弱信号：" + "/".join(weak_hits))
            if title_mismatch:
                reason_parts.append("标题与书名不符")
            if not in_toc:
                reason_parts.append("不在目录/NCX")
            if short:
                reason_parts.append("短页")
            if out_root:
                reason_parts.append("引用包外图片")
            ad_scores[doc.rel] = score
            ad_reasons[doc.rel] = "；".join(reason_parts)
            self._issue(
                "PAGE-AD",
                "warning",
                "页面内容像广告/公众号导流页。",
                file=doc.rel,
                repair="remove-pages",
                evidence="score=%.2f；%s" % (score, ad_reasons[doc.rel]),
            )

        self.counts["ad_pages"] = len(ad_scores)
        remove = set()
        keep = set()
        plan_reasons = {}
        plan_scores = {}

        for rel, score in ad_scores.items():
            if score >= 0.80:
                remove.add(rel)
                plan_reasons[rel] = "广告 score=%.2f（%s）" % (
                    score,
                    ad_reasons[rel],
                )
                plan_scores[rel] = score

        seen_pairs = set()
        for index, (rel, plain) in enumerate(normalized):
            for other_rel, other_plain in normalized[:index]:
                pair = tuple(sorted((rel, other_rel)))
                if pair in seen_pairs:
                    continue
                tolerance = max(30, int(len(plain) * 0.03))
                if not (
                    abs(len(plain) - len(other_plain)) <= tolerance
                    and plain[:80] == other_plain[:80]
                    and plain[-80:] == other_plain[-80:]
                ):
                    continue
                seen_pairs.add(pair)

                rel_ad = ad_scores.get(rel, 0) >= 0.80
                other_ad = ad_scores.get(other_rel, 0) >= 0.80
                if rel_ad and other_ad:
                    chosen_keep = ""
                    chosen_remove = [rel, other_rel]
                    evidence = "keep=（两页都是广告，均删除）；remove=%s,%s" % (
                        rel,
                        other_rel,
                    )
                elif rel_ad or other_ad:
                    ad_rel = rel if rel_ad else other_rel
                    keep_rel = other_rel if rel_ad else rel
                    chosen_keep = keep_rel
                    chosen_remove = [ad_rel]
                    evidence = "keep=%s；remove=%s" % (keep_rel, ad_rel)
                else:
                    if (other_rel in toc_hrefs) != (rel in toc_hrefs):
                        keep_rel = other_rel if other_rel in toc_hrefs else rel
                    else:
                        keep_rel = (
                            other_rel
                            if order.get(other_rel, 10**6)
                            <= order.get(rel, 10**6)
                            else rel
                        )
                    chosen_keep = keep_rel
                    chosen_remove = [rel if keep_rel == other_rel else other_rel]
                    evidence = "keep=%s；remove=%s（仅报告，不自动删除）" % (
                        keep_rel,
                        chosen_remove[0],
                    )

                self._issue(
                    "PAGE-DUPLICATE",
                    "info",
                    "两个页面内容几乎相同，可能是重复页。",
                    file=rel,
                    evidence=evidence,
                    repair="remove-pages" if (rel_ad or other_ad) else "",
                )
                if chosen_keep:
                    keep.add(chosen_keep)
                if rel_ad or other_ad:
                    for item in chosen_remove:
                        if item not in keep:
                            remove.add(item)
                            plan_reasons.setdefault(item, "重复页；" + evidence)
                            plan_scores.setdefault(
                                item, max(ad_scores.get(item, 0), 0.80)
                            )

        remove -= keep
        ordered_remove = sorted(
            remove, key=lambda rel: order.get(rel, 10**6)
        )
        opf_dir = self.book.opf_dir or "."
        remove_hrefs = [
            posixpath.relpath(rel, opf_dir) for rel in ordered_remove
        ]
        self.removal_plan = {
            "remove": ordered_remove,
            "remove_hrefs": remove_hrefs,
            "keep": sorted(keep, key=lambda rel: order.get(rel, 10**6)),
            "reasons": plan_reasons,
            "scores": plan_scores,
            "command": "",
        }
        if remove_hrefs:
            self.removal_plan["command"] = (
                'python3 repair_epub.py "%s" --remove-pages "%s"'
                % (self.book.path, ",".join(remove_hrefs))
            )

    def _check_cjk_spaces(self) -> None:
        total = 0
        files: List[str] = []
        sample = ""
        for doc in self.book.ordered_docs():
            count = count_cjk_cjk_spaces(doc.text)
            if not count:
                continue
            total += count
            if doc.rel not in files:
                files.append(doc.rel)
            if not sample:
                for part in TAG_SPLIT_RE.split(doc.text):
                    if not part or part.startswith("<"):
                        continue
                    match = CJK_CJK_SPACE_RE.search(part)
                    if match:
                        start = max(0, match.start() - 10)
                        end = min(len(part), match.end() + 10)
                        sample = part[start:end].strip()
                        break
        self.counts["cjk_spaces"] = total
        # 18–20 hits can be legitimate headings ("中文版序 五段旅程", "结 论");
        # only a systematic amount points to PDF line-wrap artefacts.
        if total >= 50:
            self._issue(
                "TEXT-CJK-SPACE",
                "warning",
                "中文词语中间有大量多余空格，像 PDF 转换的换行残留。",
                file=files[0] if files else "",
                repair="cjk-spaces",
                evidence="%d 处；例：%s" % (total, sample),
                count=total,
            )
            finding = self.issues.get("TEXT-CJK-SPACE")
            if finding:
                for rel in files[1:]:
                    if rel not in finding.files:
                        finding.files.append(rel)

    def _check_pdf_artifacts(self) -> None:
        totals = {"dash": 0, "ellipsis": 0, "punct": 0, "middot": 0, "quotes": 0}
        files: List[str] = []
        sample = ""
        for doc in self.book.ordered_docs():
            counts = pdf_artifact_counts_markup(doc.text)
            if not sum(counts.values()):
                continue
            for key, value in counts.items():
                totals[key] += value
            if doc.rel not in files:
                files.append(doc.rel)
            if not sample:
                sample = pdf_artifact_snippet(doc.text)
        total = sum(totals.values())
        self.counts["pdf_artifacts"] = total
        if total >= 20:
            detail = "/".join(
                "%s %d" % (key, value) for key, value in totals.items() if value
            )
            self._issue(
                "TEXT-PDF-ARTIFACT",
                "warning",
                "检测到 PDF 转换残留的标点、破折号、省略号、间隔号或直引号。",
                file=files[0] if files else "",
                repair="pdf-artifacts",
                evidence="%d 处（%s）；例：%s" % (total, detail, sample),
                count=total,
            )
            finding = self.issues.get("TEXT-PDF-ARTIFACT")
            if finding:
                for rel in files[1:]:
                    if rel not in finding.files:
                        finding.files.append(rel)

    def _check_ambiguous_punctuation(self) -> None:
        pattern = re.compile(r"[!?！？](?:[ \t\u00a0]*[!?！？])+")
        total = 0
        files: List[str] = []
        sample = ""
        for doc in self.book.ordered_docs():
            for part, is_text in _protected_parts(doc.text):
                if not is_text:
                    continue
                for match in pattern.finditer(part):
                    total += 1
                    if doc.rel not in files:
                        files.append(doc.rel)
                    if not sample:
                        start = max(0, match.start() - 10)
                        end = min(len(part), match.end() + 10)
                        sample = part[start:end].strip()
        self.counts["punct_ambiguous"] = total
        if total:
            self._issue(
                "TEXT-PUNCT-AMBIG",
                "info",
                "存在连续/混用的感叹号或问号（如 !!、？！、！?），可能是有意表达；未自动改写，请对照 PDF 或人工确认。",
                file=files[0] if files else "",
                evidence="%d 处；例：%s" % (total, sample),
                count=total,
            )
            finding = self.issues.get("TEXT-PUNCT-AMBIG")
            if finding:
                for rel in files[1:]:
                    if rel not in finding.files:
                        finding.files.append(rel)

    def _check_orphans(self) -> None:
        footnote_ids = set(self._footnote_ids)
        for rel, item_id in footnote_ids:
            if (rel, item_id) not in self._noteref_targets:
                self._issue(
                    "NOTE-ORPHAN",
                    "warning",
                    "注释存在，但没有任何 noteref 指向它。",
                    file=rel,
                    evidence=item_id,
                )
        for rel, item_id in self._noteref_targets:
            if (rel, item_id) not in footnote_ids:
                self._issue(
                    "NOTE-NOTEREF-TARGET",
                    "warning",
                    "noteref 指向的元素没有 epub:type=\"footnote\"/\"endnote\"。",
                    file=rel,
                    evidence=item_id,
                )

    # -- CSS ---------------------------------------------------------------

    def _css_files(self) -> List[str]:
        files: List[str] = []
        for item in self.book.manifest_by_type("text/css"):
            resolved = self.book.resolve(self.book.opf_path, str(item.get("href") or ""))
            if resolved and self.book.exists(resolved[0]):
                files.append(resolved[0])
        for doc in self.book.docs.values():
            for link in doc.links:
                if link.get("attr") not in ("href",):
                    continue
                value = link.get("value") or ""
                if not value.lower().split("?")[0].endswith(".css"):
                    continue
                target = self.book.resolve(doc.rel, value)
                if target and self.book.exists(target[0]) and target[0] not in files:
                    files.append(target[0])
        return files

    def _check_css(self) -> None:
        pcalibre_used = any(
            'class="pcalibre' in doc.text or "class='pcalibre" in doc.text
            for doc in self.book.docs.values()
        )
        for rel in self._css_files():
            try:
                css = self.book.read_text(rel)
            except OSError:
                continue
            if "attr(data-wr-footernote" in css or (
                "attr(data-" in css and ("footnote" in css or "footernote" in css)
            ):
                self._issue(
                    "CSS-TOOLTIP",
                    "warning",
                    "CSS 用 content:attr(...) 自制浮层提示，常见表现为悬停黑框。",
                    file=rel,
                    repair="css",
                    evidence="content: attr(data-*-footnote)",
                )
            elif ".pcalibre1:hover" in css:
                self._issue(
                    "CSS-TOOLTIP",
                    "warning",
                    "存在 .pcalibre1:hover 规则，可能渲染成黑框。",
                    file=rel,
                    repair="css",
                    evidence=".pcalibre1:hover",
                )
            if re.search(r"\.pcalibre\b", css) and not pcalibre_used:
                self._issue(
                    "CSS-PCALIBRE-ORPHAN",
                    "info",
                    ".pcalibre 图标规则已没有元素使用。",
                    file=rel,
                    repair="css",
                )

    # -- report ------------------------------------------------------------

    def choose_profile(self, requested: str = "auto") -> str:
        if requested and requested != "auto":
            return requested
        if any(code.startswith(("PKG-", "OPF-PARSE")) for code in self.issues):
            return "open"
        if self.counts["private_notes"]:
            return "footnote"
        if any(code.startswith("ENC-") or code == "XML-ENTITY" for code in self.issues):
            return "encoding"
        if any(
            code.startswith(("NAV-", "NCX-", "OPF-SPINE"))
            or code == "SPINE-SINGLE-DOC"
            for code in self.issues
        ):
            return "toc"
        if any(code.startswith("NOTE-") for code in self.issues):
            return "footnote"
        if any(code.startswith(("RESOURCE-", "LINK-CASE", "CSS-", "TEXT-", "COVER-")) for code in self.issues):
            return "layout"
        if any(code.startswith("PAGE-") for code in self.issues):
            return "layout"
        return "deep"

    def visible_findings(self, profile: str) -> List[Finding]:
        findings = sorted(
            self.issues.values(),
            key=lambda f: ({"error": 0, "warning": 1, "info": 2}.get(f.severity, 3), f.code),
        )
        if profile == "deep":
            return findings
        prefixes = PROFILE_PREFIXES.get(profile, ())
        visible = []
        for finding in findings:
            if finding.severity == "error" or finding.code.startswith(prefixes):
                visible.append(finding)
        return visible


class Report:
    def __init__(
        self,
        book: EpubBook,
        analyzer: Analyzer,
        findings: List[Finding],
        profile: str,
        requested_profile: str,
    ):
        self.book = book
        self.analyzer = analyzer
        self.findings = findings
        self.profile = profile
        self.requested_profile = requested_profile

    @property
    def errors(self) -> int:
        return sum(1 for f in self.findings if f.severity == "error")

    @property
    def warnings(self) -> int:
        return sum(1 for f in self.findings if f.severity == "warning")

    @property
    def infos(self) -> int:
        return sum(1 for f in self.findings if f.severity == "info")

    def stats(self) -> Dict[str, object]:
        package = self.book.package_stat()
        counts = self.analyzer.counts
        return {
            "file": os.path.basename(self.book.path),
            "size_bytes": package["size_bytes"],
            "size_human": package["size_human"],
            "unpacked_human": package["unpacked_human"],
            "epub_version": self.book.version or "unknown",
            "package": self.book.opf_path,
            "documents": len(self.book.docs),
            "files": package["file_count"],
            "private_notes": counts["private_notes"],
            "noterefs": counts["noterefs"],
            "footnotes": counts["footnotes"],
            "endnote_links": counts.get("endnote_links", 0),
            "endnote_paragraphs": counts.get("endnote_paragraphs", 0),
            "note_icons": counts.get("note_icons", 0),
            "inline_notes": counts.get("inline_notes", 0),
            "ad_pages": counts.get("ad_pages", 0),
            "cjk_spaces": counts.get("cjk_spaces", 0),
            "pdf_artifacts": counts.get("pdf_artifacts", 0),
            "cover_declared": bool(declared_cover_item(self.book)),
            "errors": self.errors,
            "warnings": self.warnings,
            "infos": self.infos,
            "profile": self.profile,
            "profile_label": PROFILE_LABELS.get(self.profile, self.profile),
            "requested_profile": self.requested_profile,
        }

    def to_dict(self) -> Dict[str, object]:
        return {
            "stats": self.stats(),
            "findings": [f.to_dict() for f in self.findings],
            "removal_plan": self.analyzer.removal_plan,
        }

    def to_markdown(self, verbose: bool = False) -> str:
        stats = self.stats()
        lines: List[str] = []
        lines.append("# EPUB 体检报告：%s" % stats["file"])
        lines.append("")
        lines.append("- 规范版本：EPUB %s" % stats["epub_version"])
        lines.append("- 包路径：`%s`" % stats["package"])
        lines.append(
            "- 内容文档：%s；文件：%s；大小：%s（解包 %s）"
            % (
                stats["documents"],
                stats["files"],
                stats["size_human"],
                stats["unpacked_human"],
            )
        )
        lines.append(
            "- 注释：私有属性 %s / noteref %s / footnote %s"
            % (stats["private_notes"], stats["noterefs"], stats["footnotes"])
        )
        if stats["endnote_links"] or stats["endnote_paragraphs"]:
            lines.append(
                "- 编号注释：%s 条链接 / %s 个注释段落"
                % (stats["endnote_links"], stats["endnote_paragraphs"])
            )
        if stats["note_icons"] or stats["inline_notes"]:
            lines.append(
                "- 内联注释：%s 个 / 注图标 %s 个"
                % (stats["inline_notes"], stats["note_icons"])
            )
        if stats["ad_pages"]:
            lines.append("- 疑似广告页：%s 个" % stats["ad_pages"])
        if stats["cjk_spaces"]:
            lines.append("- 中文词间多余空格：%s 处" % stats["cjk_spaces"])
        if stats["pdf_artifacts"]:
            lines.append("- 其他 PDF 转换痕迹：%s 处" % stats["pdf_artifacts"])
        lines.append(
            "- 剖面：%s（%s）"
            % (stats["profile_label"], stats["profile"])
        )
        lines.append("")
        lines.append(
            "## 结论\n\n发现 %d 个错误、%d 个警告、%d 个提示。"
            % (stats["errors"], stats["warnings"], stats["infos"])
        )
        if not self.findings:
            lines.append("\n未发现该剖面下的问题。")
        else:
            lines.append("")
            lines.append("## 问题")
            for finding in self.findings:
                lines.append("")
                lines.append(
                    "### [%s] `%s` ×%d"
                    % (
                        SEVERITY_LABELS.get(finding.severity, finding.severity),
                        finding.code,
                        finding.count,
                    )
                )
                lines.append("")
                lines.append(finding.message)
                if finding.files:
                    shown = finding.files if verbose else finding.files[:2]
                    more = "" if verbose or len(finding.files) <= 2 else " …"
                    lines.append("- 文件：%s%s" % (", ".join("`%s`" % f for f in shown), more))
                if finding.evidence:
                    lines.append("- 证据：`%s`" % finding.evidence.replace("`", "'"))
                if finding.repair:
                    lines.append("- 可修复项：`%s`" % finding.repair)
                else:
                    lines.append("- 处理：仅报告，需人工判断")
        plan = self.analyzer.removal_plan
        if any(f.code.startswith("PAGE-") for f in self.findings):
            lines.append("")
            lines.append("## 建议删除")
            if plan.get("remove"):
                for rel in plan["remove"]:
                    score = plan["scores"].get(rel)
                    reason = plan["reasons"].get(rel, "重复页")
                    score_text = "（score=%.2f）" % score if score is not None else ""
                    lines.append("- `%s`%s：%s" % (rel, score_text, reason))
                lines.append("")
                lines.append("```bash")
                lines.append(str(plan.get("command", "")))
                lines.append("```")
                lines.append("")
                lines.append(
                    "删除前请确认；`--remove-ads` 默认只打印计划，执行需加 `--yes`。"
                )
            else:
                lines.append(
                    "检测到广告/重复特征，但置信度不足或仅需报告；请人工确认后使用 `--remove-pages`。"
                )
        if self.profile != "deep":
            visible_ids = {id(f) for f in self.findings}
            hidden_fixable = [
                f
                for f in self.analyzer.issues.values()
                if id(f) not in visible_ids and f.repair
            ]
            if hidden_fixable:
                lines.append("")
                lines.append("## 其他可修复项（本次剖面未展开）")
                lines.append("")
                for finding in sorted(hidden_fixable, key=lambda f: f.code):
                    lines.append(
                        "- `%s` ×%d：%s（修复项 `%s`）"
                        % (
                            finding.code,
                            finding.count,
                            finding.message,
                            finding.repair,
                        )
                    )
            lines.append("")
            lines.append(
                "> 仅显示 `%s` 剖面及全部错误。需要完整报告时加 `--deep`。"
                % self.profile
            )
        return "\n".join(lines) + "\n"


def open_book(path: str) -> EpubBook:
    return EpubBook(path).open()
