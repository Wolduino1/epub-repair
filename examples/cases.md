# Worked cases

Illustrative results from real test books. These show what good output looks
like; the rules are in `SKILL.md` and `references/`.

## WeRead private-footnote export

The classic WeRead/微信读书 export repackaged by calibre has 591 notes written
only into private attributes:

> 这本书的 591 条注释只写在私有属性 `data-wr-footernote` 里，元素本身是空的，
> 也不是链接。微信读书认识它，Apple Books 和掌阅不认识，所以点了没反应。
> CSS 里还有一条 `content:attr(...)` 的悬停规则，就是你看到的黑框。

## Numbered endnotes, “注” icons and ad pages

Input: 《黄河从大禹治水到人类世》.

- Numbered links: 273, all mapped to 273 note paragraphs; 0 unmatched.
- Note text: 273 asides, exact text preserved (0 missing, 0 extra).
- “注” icons: 321, all linked to 321 inline `<ol>` notes.
- Ads: 2 pages removed (`33 - 副本.html`, `33.html`); manifest/spine no longer
  contain them.
- Output: `noteref 594 / footnote 594`, validator 0 error / 0 warning.

## PDF-conversion artefacts

Input: 《黑暗精灵系列7《变迁三部曲》》 (PDF-derived, 12 XHTML documents).

- diagnose: `TEXT-CJK-SPACE` ×9059, `TEXT-PDF-ARTIFACT` ×4814
  (dash 551 / ellipsis 214 / punct 2480 / middot 449 / quotes 1120),
  `TEXT-PUNCT-AMBIG` ×7.
- `--fix pdf-artifacts`: cleans 12 documents and 7 root NCX entries; after the
  run both counts are 0; `TEXT-PUNCT-AMBIG` remains info-level and unchanged.
- examples: `站在三辆四轮马车周围`, `他的两把弯刀挂在他的腰上`, `微风中飘扬`,
  `卡辛·库·卡拉斯`, `“Triple c”组织`, `植物——这些常见的 Underdark 夜光真菌——
  在托格`, `“嘟-dad！”`.
- `好冷啊!!` preserved; PDF page 871 confirms the source has `!!`.
- validation: 0 errors; remaining structural warnings were the pre-existing
  EPUB2 version and missing `lang` (not changed because only PDF cleanup was
  requested).

## Cover repair

### epubmerge omnibus with no cover metadata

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
`cover-image` property, while 掌阅 iReader does not. Diagnosis reports
`COVER-COMPAT` with `cover.jpg` (422×714) as the declared image; `--fix cover`
writes `<meta name="cover" content="cover"/>`, `cover.xhtml` first in the spine
that displays `cover.jpg`, and a `guide` cover reference, while keeping the
EPUB3 `cover-image` property.

## Simplified / Traditional conversion

Fixture with Simplified metadata and body:

```html
<html lang="zh-Hans">
<p id="汉字段落">这是简体中文。汉字转换测试。</p>
<p><a href="#汉字段落">跳转</a></p>
```

After `--to s2t`:

- `dc:title`: 汉字转换测试 → 漢字轉換測試
- `dc:creator`: 张三 → 張三
- body: 這是簡體中文。漢字轉換測試。
- `id="汉字段落"` and `href="#汉字段落"` unchanged
- `lang="zh-Hant"`, `dc:language>zh-Hant`
- CSS `content: "注"` unchanged
- validator: 0 error

Running `--to t2s` on the result restores the Simplified text and keeps the ids
and links intact.

## Single-file EPUB: progress stuck on the copyright page

Input: 《HTML5权威指南》 (EPUB2, 47 top-level NCX entries, 701 TOC anchors).
The whole body was one 2.2 MB `OEBPS/text00000.html`, and the spine had one
item. Directory jumps worked, but 掌阅 iReader treated the whole book as one
chapter named from the first TOC entry (“版权声明”) and kept showing that
progress label.

- Diagnosis: `SPINE-SINGLE-DOC` with `spine=1, top_toc=47`.
- `--fix split`: 48 documents (front matter + 47 entries); 701 TOC links and
  47 NCX targets rewritten; real `<title>` added per part; trailing page-break
  separators removed; `&nbsp;` normalized first.
- Spot-check: visible text unchanged at 752,287 characters; 748 links/anchors
  resolve; source and output body text match.
- Remaining validator errors were pre-existing code-sample links in `<pre>`
  (`/apples.html`, `simple.js`) and duplicate ids in code examples; they were
  not changed.
