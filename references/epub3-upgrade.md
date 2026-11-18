# Minimal EPUB2 → EPUB3 upgrade

The skill upgrades an OPF only when it needs EPUB3 semantics (typically
`epub:type` for footnotes) or when an EPUB3 file is missing required metadata.
The upgrade is intentionally small: it does not reorder the manifest or spine,
rewrite metadata, or replace the original CSS.

## Why upgrade at all?

`epub:type="noteref"` and `<aside epub:type="footnote">` are EPUB3 features. An
EPUB2 package cannot use them meaningfully:

- the `epub` namespace is not declared;
- there is no `nav` document;
- EPUB3 metadata rules (such as `dcterms:modified`) are not present.

Keeping EPUB2 and inventing private markup is what caused the original problem.
The standard route is to upgrade the package minimally.

## What the script changes

1. `<package version="2.0">` → `version="3.0"`.
2. Adds `xml:lang` to `<package>` if missing.
3. Adds `<meta property="dcterms:modified">…</meta>` if missing.
4. Converts legacy attributes:
   - `dc:creator opf:role="aut" opf:file-as="…"` → `id` + `<meta refines>`;
   - `dc:contributor opf:role="bkp"` → `id` + `<meta refines>`;
   - `dc:identifier opf:scheme="…"` → remove `opf:scheme`; if it was `uuid` and
     the value was bare, prefix `urn:uuid:`.
5. Adds `properties="cover-image"` to the item referenced by
   `<meta name="cover" content="…"/>`.
6. Adds a nav item with `properties="nav"` and writes `nav.xhtml` if missing or
   invalid.
7. Adds `xmlns:epub` to every content document that uses `epub:type`.

Everything else is preserved: manifest order, spine order, NCX, `guide`, the
original stylesheet, and existing metadata. That is deliberate — some old
readers are sensitive to large OPF rewrites.

## Nav generation

The nav is generated from `toc.ncx` when possible, preserving the NCX hierarchy
and labels. If there is no NCX, it falls back to spine order and uses each
document's `<title>` or first `<h1>/<h2>`.

Links are rewritten relative to the nav document's directory. A nav placed at the
package root therefore emits `text/part0001.html`, not the NCX's original
`text/part0001.html` relative to a different base.

`toc.ncx` is kept and `spine toc="ncx"` remains, so older readers still have a
table of contents. EPUB3 permits the NCX for backwards compatibility.

## Common pitfalls

- **`mimetype` must be first and stored.** The script rebuilds the ZIP this way
  every time, even if no content changed.
- **`properties="nav"` is required.** A file named `nav.xhtml` without the
  property is not a navigation document.
- **`xmlns:epub` is required for `epub:type`.** Putting it in CSS does nothing.
- **Do not drop the NCX reflexively.** It costs little and helps older readers.
- **Do not renumber note IDs across documents.** IDs only need to be unique
  within a document; cross-file IDs make back-links fragile.
- **`guide` is deprecated but tolerated.** The script keeps it unless the user
  asks for a strict cleanup; EPUBCheck normally warns rather than fails.
- **Legacy `<meta name="calibre:…">` is tolerated.** It is a warning in strict
  validators, not a reading problem.

## EPUBCheck notes

After an upgrade, run EPUBCheck if available. Typical remaining warnings:

- `guide` is deprecated;
- legacy `meta name=…` elements;
- unused namespace declarations.

These are warnings, not reading blockers. Treat `ERROR`/`FATAL` as failures;
review warnings but do not “fix” them by deleting content the user may need.

## Rollback

The source file is untouched. If the upgrade causes a reader-specific problem,
keep the original and produce a second output with only `--fix footnotes,css`
(no `epub3`). That variant will not have popups, but the note list still makes
the content reachable.
