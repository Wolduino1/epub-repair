# Footnote repair: from private attributes to standard EPUB3

This is the reference case behind the skill: a book exported from WeRead
(微信读书), repackaged by calibre, where every note looked clickable but was not.

## What the broken book looks like

```html
<span class="pcalibre pcalibre1"
      data-wr-co="807"
      data-wr-footernote="Steve Weintz, “Think Your Job Is Rough? …”"></span>
```

Four things combine to produce the symptoms:

1. The `<span>` is **empty**. There is no text and no `<a href>`, so it is not a
   link.
2. The note text lives only in `data-wr-footernote`, a private attribute. WeRead
   understands it; Apple Books, 掌阅, Thorium, and ADE do not render text from
   unknown attributes.
3. The “注” icon is a CSS background image on `.pcalibre` (a base64 PNG of a
   black circle).
4. `stylesheet.css` contains
   `.pcalibre1:hover { content: attr(data-wr-footernote); background: black;
   position: fixed; … }`. That is the black box users see on hover.

A crucial lesson: **EPUBCheck can pass this file.** `data-*` attributes, empty
spans, and CSS are all legal. The defect is reachability, not conformance.

## What the repair produces

Each reference becomes a real link with a visible superscript:

```html
<a class="noteref" epub:type="noteref" role="doc-noteref"
   href="#fn_part0004_1" id="fnref_part0004_1"><sup>1</sup></a>
```

Each document with notes gets one section at the end of `<body>`:

```html
<section class="footnotes" epub:type="footnotes" role="doc-endnotes">
  <hr class="fn-sep"/>
  <h2 class="fn-title">本节注释</h2>
  <aside class="footnote" epub:type="footnote" role="doc-footnote"
         id="fn_part0004_1">
    <p><a class="fn-num" href="#fnref_part0004_1">1.</a>Steve Weintz, …</p>
  </aside>
  …
</section>
```

This gives three levels of compatibility:

- **Popup-capable readers** (Apple Books, 掌阅 iReader): tap the number, see the
  note.
- **Readers without popups**: tap the number, jump to the note list at the end
  of the section; the note number links back.
- **No interaction**: the note list is ordinary text, so paging to the end of
  the section still shows it.

## Numbering and placement

Notes are numbered **per document**, restarting at 1. The reasoning:

- A chapter split into `part0004.html` and `part0005.html` cannot rely on
  cross-file popups in every reader.
- A same-document `href="#fn_…"` is the most portable target.
- The list is labelled “本节注释” (or “Notes”), so restarting is not confusing.

If you later want chapter-end notes, the extension point is to group documents
by NCX parent and emit notes into the last file of the group, with cross-file
`href`s. Do not do this by default: it trades portability for tidiness.

## Detection patterns

The generic detector accepts:

- `data-wr-footernote` (WeRead; note the spelling “footernote”)
- `data-*-footnote*` / `data-*-footernote*` variants
- `data-*-endnote*` / `data-*-endernote*`
- Empty `<span>`/`<a>` elements, or elements whose only visible text is “注” or a
  short label

It ignores `data-wr-id`, `data-wr-co`, and similar layout attributes. If an
element has a note attribute **and** substantial visible text, it is reported as
`NOTE-PRIVATE-OTHER` and left alone; rewriting it would discard visible content.

## CSS cleanup

The repair removes rules that are now dead and actively harmful:

- any rule whose body contains `attr(data-wr-footernote)` or another
  `attr(data-…footnote…)`;
- `.pcalibre1:hover`;
- `.pcalibre` rules when no element uses the class any more.

It then appends note typography (`assets/footnote.css`): superscript reference,
hanging indent, smaller note text, and `overflow-wrap` for long URLs. If the book
has no stylesheet, it creates `epub-repair.css`, adds it to the manifest, and
links it from the affected documents.

## Reader behaviour

| Reader | Standard noteref + aside | Notes |
|---|---|---|
| Apple Books (macOS/iOS) | ✅ popup | Same-file notes are the most reliable |
| 掌阅 iReader (incl. Neo 2) | ✅ popup | Native support for standard EPUB3 footnotes; no private 掌阅 markup needed |
| Thorium | ✅ popup/jump | Standards-based |
| Calibre viewer | ✅ jump/popup | Depends on viewer version |
| Adobe Digital Editions | ⚠️ jump | Older versions may not popup |
| Kindle | ⚠️ after conversion | Send to Kindle converts the EPUB; footnote behaviour is conversion-dependent |

## Verification checklist

After repair, confirm:

- `data-wr-footernote` count is 0;
- `epub:type="noteref"` count equals `epub:type="footnote"` count;
- every `href="#fn_…"` resolves and every `id="fn_…"` is unique;
- every back-link resolves;
- `xmlns:epub` is on `<html>`;
- the notes section is inside `<body>`;
- the CSS no longer contains `attr(data-…footnote…)`;
- `mimetype` is the first ZIP entry and stored.

The built-in validator checks all of these. Then test one note in each reader the
user actually uses.

## Known limits

- A note attribute on an element with substantial visible text is not rewritten.
- Notes in a separate endnotes file with no links are reported, not relinked;
  matching them requires content-level judgement.
- Duplicate note IDs are reported, not renamed.
- Numbering restarts per document; chapter-level numbering is an extension, not
  the default.
