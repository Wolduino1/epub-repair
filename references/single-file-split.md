# Single-file EPUBs: split by chapter

## Symptom

The book opens and the table of contents jumps correctly, but a reader that
computes chapters from the spine (notably 掌阅 iReader) shows one chapter for the
whole book. The progress bar and chapter name stay at the first TOC entry,
often “版权声明” or “版权信息”; “this chapter has N pages left” is really the
rest of the book.

## Cause

The whole body is in one XHTML content document, usually with a single spine
item, while the NCX or EPUB3 navigation has many top-level entries pointing at
`#anchors` inside that same document:

```text
spine:  text00000.html
NCX:    47 navPoints -> text00000.html#nav_point_0 ... #nav_point_691
```

TOC jumps work because every anchor lives in one file. Readers that count spine
items as chapters see only one item; the chapter label comes from the first TOC
entry. The file can be valid EPUB — this is a reader-compatibility issue, not
necessarily a spec error.

Diagnosis reports `SPINE-SINGLE-DOC` with `spine=1` and the number of top-level
TOC entries. The repair is the opt-in group `--fix split`.

## What `--fix split` does

It runs only when the structure is unambiguous:

- exactly one linear spine content document;
- a usable NCX or EPUB3 `nav epub:type="toc"` with at least two top-level
  entries, all resolving to fragments in that document, in document order;
- every boundary anchor is unique and sits on a top-level block element inside
  `<body>` (not nested inside another block, not an inline element).

Then it:

1. Splits the body at the top-level TOC boundaries into one XHTML document per
   entry, keeping any front matter before the first boundary as the first part.
2. Keeps the original filename and manifest id for the first part; new parts
   get unique filenames and manifest ids.
3. Gives every part a real `<title>` from its TOC label (or the original title
   / first heading for front matter), so chapter names and progress are useful.
4. Rewrites links in all split documents: same-part `#anchor` links stay local;
   cross-part links, `#fragment` links, NCX `src`, EPUB3 nav links, and OPF
   `guide` references get the new filename. Fragments whose target is ambiguous
   (duplicate ids) are left for manual review.
5. Rebuilds the OPF manifest and spine, adding the new documents in reading
   order.
6. Removes only a page-break separator (`<br style="page-break-after:always"/>`
   plus an empty `<div>`) at the very end of a split part, so chapters do not
   start with a blank page. Other page breaks are left alone.
7. Normalizes undeclared HTML entities such as `&nbsp;` first (`split` adds the
   `entities` fix automatically) so every part is well-formed XML.
8. Verifies every part parses as XML before writing. Source EPUB is read-only;
   existing output requires `--force`, as with other repairs.

## When it refuses

It reports the reason and does not split when:

- the linear spine has 0 or more than 1 content documents;
- the TOC has fewer than 2 top-level entries, or entries point to several files
  or have no fragment;
- anchors are missing, duplicated, or not in document order;
- a boundary anchor is inside a nested block or is not a block element;
- the single content document is the EPUB3 navigation document;
- the document is not well-formed XML even after entity normalization.

Nested sub-entries are not used as boundaries; only top-level TOC entries are.
Unsupported layouts stay report-only rather than risking broken markup.

## Verification

After `--fix split`:

- `validate_epub.py` should pass; pre-existing errors inside `<pre>` code
  samples (for example links to files that were never in the book) remain
  report-only.
- `spotcheck_epub.py` auto-detects `split` and checks that the concatenated
  visible text is unchanged, the spine document count increased, and links /
  anchors resolve.
- On 掌阅 iReader, delete the old import, re-import the repaired file, and check
  that the chapter name and remaining-pages counter follow the current chapter.

## Example

《HTML5权威指南》 had 47 top-level NCX entries and 701 TOC links in one 2.2 MB
`OEBPS/text00000.html`, spine length 1. Splitting produced 48 documents
(版权信息与目录 + 47 entries), rewrote 701 TOC links and 47 NCX targets, and kept
visible text equal at 752,287 characters in the spot-check. The remaining
validator errors were code-sample links (`/apples.html`, `simple.js`) and
duplicate ids in code examples that existed in the source.
