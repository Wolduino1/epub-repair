# Diagnostic codes

`diagnose_epub.py` and `validate_epub.py` already print a Chinese message for
each finding and, when it is automatically fixable, a `可修复项` line. Use that
first; this table is a lookup for codes that appear in `--json` output or in
older notes.

| Code | Meaning | Auto-fix |
|---|---|---|
| `NOTE-PRIVATE` | notes only in private attributes | `footnotes` |
| `NOTE-NUMBERED-TOP` | numbered `[n]` links point at the chapter top | `endnotes` |
| `NOTE-ICON-IMAGE` | “注” is a standalone `<sup><img>` with no link | `note-icons` |
| `NOTE-ICON-UNMAPPED` | icon/list counts differ; mapping would be guesswork | report only |
| `PAGE-AD` | strong ad terms + public-account funnel; copyright/colophon pages suppressed | `--remove-ads` / `--remove-pages` |
| `PAGE-DUPLICATE` | two pages have nearly identical content | `--remove-pages`; `--remove-ads` when ad-related |
| `TEXT-CJK-SPACE` | systematic spaces inside Chinese words (PDF line-wrap artefacts) | `--fix cjk-spaces` / `pdf-artifacts` (opt-in) |
| `TEXT-PDF-ARTIFACT` | PDF dashes, ellipses, ASCII punctuation, middle dots, straight/reversed quotes | `--fix pdf-artifacts` (opt-in) |
| `TEXT-PUNCT-AMBIG` | repeated/mixed `!!`, `？！`, `！?` — could be expressive | report only; verify against PDF |
| `NOTE-NOTEREF-DANGLING` | noteref points to a missing file/anchor | report only |
| `NOTE-ORPHAN` | a footnote is never referenced | report only |
| `NOTE-NOTEREF-TARGET` | noteref points at an element that is not a footnote | report only |
| `CSS-TOOLTIP` | `content:attr(...)` tooltip / `.pcalibre1:hover` black box | `css` |
| `COVER-MISSING` | no cover metadata, but a plausible cover image exists (or none found) | `cover` when a candidate exists |
| `COVER-COMPAT` | EPUB3 `cover-image` only; no legacy `<meta name="cover">` (iReader may not show cover) | `cover` |
| `OPF-VERSION` | EPUB2, or an unknown version | `epub3` |
| `OPF-METADATA` | missing title/language/identifier/`dcterms:modified` | `epub3` / `metadata` |
| `OPF-MANIFEST` | missing files, duplicate ids/hrefs | report only (case: `resources`) |
| `OPF-SPINE` | empty spine or invalid idref | report only |
| `SPINE-SINGLE-DOC` | one linear spine document holds multiple top-level TOC chapters (progress may stick on the first item) | `split` (opt-in; safe boundaries only) |
| `NAV-MISSING` / `NAV-BROKEN` | EPUB3 nav absent or dangling | `nav` |
| `NCX-MISSING` / `NCX-BROKEN` | NCX absent or dangling | `nav` (generation) / report |
| `XHTML-NS-EPUB` | `epub:type` without `xmlns:epub` | `epub3` |
| `XHTML-LANG` | language metadata contradicts the text | `language` |
| `XHTML-TITLE` | `<title>` empty or numeric | `titles` |
| `XML-PARSE` / `XML-ENTITY` | not well-formed / undeclared entity | `entities` (entity only) |
| `ID-DUPLICATE` | duplicate id in one document | report only |
| `LINK-DANGLING` | internal anchor/file missing | report only |
| `LINK-CASE` | path differs only by case | `resources` |
| `RESOURCE-MISSING` | image/font/CSS missing | report only |
| `ENC-NON-UTF8` | document uses a legacy encoding | `encoding` |
| `PKG-MIMETYPE` / `PKG-CONTAINER` / `PKG-ENCRYPTION` | packaging or DRM problem | `packaging` / stop |
