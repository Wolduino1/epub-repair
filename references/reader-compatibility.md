# Reader compatibility notes

The standard markup in this skill is deliberately boring: EPUB3 `noteref`,
`aside epub:type="footnote"`, an in-file notes section, and ordinary anchors.
That is the widest common denominator. This file records what to expect.

## Apple Books (macOS / iOS)

- Supports `epub:type="noteref"` + `<aside epub:type="footnote">` with a popup.
- Same-document targets are the most reliable. Cross-file targets work in recent
  versions but are a weaker bet.
- The popup shows the `<aside>` content, including the back-link if present.
- A visible “本节注释” section at the end of the document is normal and useful.
- Test on the same device the user reads on; macOS and iOS can differ in minor
  ways.
- Apple Books also reads cover metadata for the library thumbnail. An EPUB that
  displays textbook content but has no library cover usually lacks
  `<meta name="cover" content="…"/>` / `cover-image` and a cover page in the
  spine. Run `repair_epub.py --fix cover` (opt-in), then remove the old import
  and add the repaired file again — Apple Books can cache the old cover.
- If the OPF cover points to a missing file or a non-image item, diagnose
  reports it and `--fix cover` can look for a replacement image.

## 掌阅 iReader (including Neo 2)

- iReader's library cover lookup is conservative: a book that declares its cover
  only with EPUB3 `properties="cover-image"` (and has no `<meta name="cover"
  content="…"/>`, cover page or guide cover reference) can show the cover in
  Apple Books but not in iReader. Diagnosis reports `COVER-COMPAT`;
  `repair_epub.py --fix cover` adds the legacy metadata and reuses or creates a
  `cover.xhtml` page, keeping the EPUB3 `cover-image` property for Apple Books.

- Progress/chapter display is spine-based: a valid EPUB whose whole body is one
  XHTML document (many NCX/nav entries pointing at anchors in that file) shows
  a single chapter whose name comes from the first TOC entry. Diagnosis reports
  `SPINE-SINGLE-DOC`; `repair_epub.py --fix split` splits at top-level TOC
  boundaries. Remove the old import before checking the new progress display.
- Native support for standard EPUB3 footnote popups was observed on iReader
  Neo 2: tapping a noteref shows the note and a “前往脚注 →” link.
- No `class="zhangyue-footnote"` or `zy-footnote` private markup is needed.
  Adding it duplicates the note text and is not recommended.
- If a particular firmware only jumps instead of popping up, the in-file note
  list still makes the content reachable. That is an acceptable fallback.

## Kindle

- Most Kindles do not open `.epub` directly. Amazon's Send to Kindle converts
  the file (often to KFX), and footnote behaviour depends on the conversion.
- Test after conversion, not on the original EPUB.
- If the user needs Kindle-specific behaviour, that is a separate conversion
  problem, not an EPUB structure problem.

## Thorium Reader

- Standards-based; supports EPUB3 navigation and footnotes.
- Useful for a quick desktop check of the generated nav and note links.
- It is stricter about some metadata than phone readers; use it as a canary.

## Adobe Digital Editions (ADE)

- Reads EPUB2 and EPUB3, but older versions may jump rather than pop up.
- A clickable noteref plus an in-file note list is the safest combination.
- ADE is sensitive to malformed OPF and bad ZIP packaging; the built-in
  validator covers those.

## Calibre viewer

- Good for a quick visual check of CSS, superscripts, and note lists.
- Popup behaviour varies by version; do not treat it as the final word.
- Calibre can also be the source of `pcalibre` classes and legacy metadata, so
  its fingerprints are common in files this skill repairs.

## Kobo

- Kobo's native format is kepub; plain EPUB support varies by model/firmware.
- Side-loaded EPUBs may use a different footnote presentation than Kobo Store
  books.
- If the user reads on Kobo, ask which format they actually sideload.

## E-ink devices

- A photo of the screen is often more useful than a description.
- Ask for the tap result: nothing, a black box, a popup, or a jump.
- E-ink refresh can make popups look delayed; distinguish “slow” from “absent”.

## Verification checklist

For each reader the user actually uses:

1. Open the repaired file.
2. Go to a page with a superscript note number.
3. Tap it.
4. Confirm one of: popup with note text, jump to the note list, or a visible
   note list at the end of the section.
5. Tap the note number or back-link and confirm it returns to the text.
6. Check the table of contents if the repair generated a nav.
7. Return to the library and confirm the cover thumbnail is shown; if it is
   still stale, delete the book from the reader and re-import the repaired file.

If a reader fails while another passes, record the exact reader/version and the
observed behaviour. That is diagnostic evidence, not a reason to re-run the same
repair.
