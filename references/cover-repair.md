# Cover repair

Some EPUBs open and read fine but show no cover thumbnail in a reader library
(notably Apple Books). The usual cause is not a missing image: the text already
contains a cover page image, but the OPF never declares it. This happens often
with books merged by `epubmerge`, where each source book's `<meta name="cover">`,
`guide` reference and EPUB3 `cover-image` property are not carried to the root
OPF.

## Diagnosis

`diagnose_epub.py` reports `COVER-MISSING` (warning, profile `layout`) when the
package is valid but has neither a valid `<meta name="cover" content="…"/>` nor
a manifest item with `properties="cover-image"`.

It includes a candidate image in the evidence when one can be found. A cover is
considered declared when the metadata `cover` id or a `cover-image` property
resolves to an existing image file. A broken cover id is reported under
`OPF-METADATA` with `repair="cover"`.

`diagnose_epub.py` also reports `COVER-COMPAT` (warning, profile `layout`,
`repair="cover"`) when the cover is declared **only** through the EPUB3
`properties="cover-image"` attribute and there is no legacy `<meta name="cover"
content="…"/>`. Apple Books reads the EPUB3 property, but 掌阅 iReader and some
older reading engines only look for the legacy metadata (and often a cover page
or `guide` reference), so the cover can appear in Apple Books while the iReader
library shows a blank cover.

If the book really has no plausible cover image, `COVER-MISSING` is still
reported but remains report-only; the skill does not fabricate artwork.

## Candidate selection

`find_cover_image()` in `epub_lib.py` tries, in order:

1. **`<guide><reference type="cover" href="…"/>`**: if it points directly to an
   image, use it; if it points to an XHTML page, use the first image in that
   page.
2. **Early spine documents**: scan the first five spine documents in order and
   pick the first image that is near the top of the document (≤ 120 characters
   of text before it, measured from `<body>`) and reasonably large
   (`max(width,height) ≥ 300` and `min(width,height) ≥ 180`). Files whose name
   contains `cover` are accepted even when no dimensions can be read. Images
   after the third spine document must be named `*cover*`.
3. **Manifest filename fallback**: an image item in the manifest whose filename
   contains `cover`.

Image dimensions are read from JPEG (SOF markers), PNG, GIF, WebP (VP8/VP8L/
VP8X), and SVG (`width`/`height` or `viewBox`) headers using only the standard
library; no Pillow dependency.

## What `--fix cover` changes

For a book with no cover declaration, using the candidate image:

1. Reuses its existing manifest item (or adds one if it was not listed).
2. Adds `<meta name="cover" content="<item-id>"/>` to metadata (replacing a
   stale one if present).
3. For EPUB3 packages, adds `properties="cover-image"` to the image item.
4. Writes a minimal `cover.xhtml` next to the OPF (unique name, e.g.
   `cover.xhtml`; if occupied, `cover-2.xhtml`) that displays the image
   full-page. Its `<title>` and `alt` are `封面` for Chinese, `表紙` for
   Japanese, otherwise `Cover`.
5. Adds the cover page to the manifest and inserts it as the first spine
   itemref.
6. Adds or replaces `<guide><reference type="cover" href="cover.xhtml" …/>`
   with the path relative to the OPF directory.

For a book whose EPUB3 `cover-image` property is already valid (so Apple Books
shows the cover but iReader does not), it keeps the existing image item and
property, adds the missing legacy `<meta name="cover" content="<item-id>"/>`,
and:

- reuses an existing cover page if the `guide` cover reference or the first
  spine document already displays the cover image — no extra page is added;
- otherwise creates `cover.xhtml`, inserts it first in the spine, and adds the
  `guide` cover reference, exactly as for a missing cover.

The operation is idempotent: a book with a valid legacy cover declaration is
left alone. It is **opt-in** (`--fix cover`, or `--fix safe,cover`), so ordinary
repairs do not add extra pages unexpectedly.

The original first-page content is not edited, so if the source already had an
inline cover image in its first chapter, that image stays there; the book gains
a dedicated cover page in front of it. That is intentional conservatism: the
tool cannot know whether an inline image is purely a cover or part of the page
flow.

## Commands

```bash
# inspect only
python3 diagnose_epub.py book.epub --profile auto

# add cover metadata and cover page
python3 repair_epub.py book.epub --fix cover

# combine with other opt-in PDF cleanup
python3 repair_epub.py book.epub --fix pdf-artifacts,cover

# add cover plus the conservative safe set
python3 repair_epub.py book.epub --fix safe,cover
```

Validate the result with `validate_epub.py`; its stats include
`cover_declared: true/false`. After replacing an EPUB that Apple Books already
imported, remove the old item from the Apple Books library and add the repaired
file again so the cached cover is refreshed.

## Case study

《黑暗精灵系列7《变迁三部曲》》 is an `epubmerge` omnibus of three EPUB2 volumes
in `content.opf` + `1/`, `2/`, `3/`. Its root OPF had no cover metadata, guide,
or cover-image property, although `1/main.xhtml` begins with the first volume's
cover image `1/main-1.jpg` (599×985 JPEG). Diagnosis reported `COVER-MISSING`
with candidate `1/main-1.jpg`. After `--fix pdf-artifacts,cover`, the output has
`cover.xhtml` first in the spine, `<meta name="cover" content="a1id4"/>`, and a
`guide` cover reference; validation still passes with 0 errors. `1/main-1.jpg`
is the first volume cover; other volumes' covers remain in their own pages.

### EPUB3 cover-image only (iReader)

《黑暗之路四部曲》 is an EPUB3 book with `<item href="cover.jpg" id="cover"
media-type="image/jpeg" properties="cover-image"/>` in `content.opf`. There is
no `<meta name="cover">`, no `guide`, and no cover page in the spine; `cover.jpg`
is not referenced by any XHTML file. Apple Books shows the cover from the
`cover-image` property, while 掌阅 iReader does not. Diagnosis now reports
`COVER-COMPAT` with `cover.jpg` (422×714) as the declared image; `--fix cover`
writes `<meta name="cover" content="cover"/>`, `cover.xhtml` first in the spine
that displays `cover.jpg`, and a `guide` cover reference, while keeping the
EPUB3 `cover-image` property.

## Limitations

- No cover image is generated or resized; if no plausible image is present,
  the finding stays report-only.
- Heuristics may choose an illustration in an illustrated book without a real
  cover; review the candidate path in the diagnosis output before applying.
- Reading order and existing `spine` attributes are preserved; only the new
  cover item is inserted at the front.
- The file-name fallback requires an image filename containing (`*cover*`);
  localized names without an early page image are not guessed.
