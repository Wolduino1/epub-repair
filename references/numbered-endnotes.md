# Numbered endnotes, “注” image icons, and ad pages

This is the second major note layout the skill handles. It differs from the
WeRead private-attribute case in `footnote-repair.md`: here the note text is
already visible, but the numbered links and the “注” icons are broken.

## What the broken book looks like

Body text:

```html
<p>……不可阻挡。
  <sup class="calibre7"><small class="calibre8">
    <img src="images/00021.jpg" class="calibre_19"/>
  </small></sup>
  在中国，用流水来比喻……
  <a></a><a href="#filepos11458"><span class="calibre_18">[3]</span></a>
</p>
```

Notes section at the end of the chapter:

```html
<p><span class="calibre1"><span class="bold">注释</span></span></p>
<p><a href="#filepos11458"><span class="calibre_18">[3]</span></a>
   《尚书·禹贡》，可以在……</p>
<p><a href="#filepos11458"><span class="calibre_18">[4]</span></a>
   François Jullien, A Treatise on Efficacy……</p>
```

Symptoms:

| Symptom | Cause |
|---|---|
| Tapping `[3]` does nothing, or jumps to the chapter start | Every `[n]` link points at the chapter's single `filepos` anchor, not at note 3 |
| Tapping “注” opens a standalone image | The “注” is a `<sup><img>` with no `<a href>` |
| An ad page appears in the reading flow | A duplicated WeChat/ad HTML file is in the spine |

## Numbered note repair (`endnotes`)

### Parse the notes

A note section is identified by a paragraph/heading containing `注释`. Within
that section, a note paragraph starts with its own `[n]` link:

```
<p ...><a ...><span ...>[3]</span></a>NOTE TEXT</p>
```

This distinguishes note paragraphs from body links, which have text before the
link.

### Map body links to notes

A body file's body links carry numbers. A note section also carries numbers.
Numbers repeat across chapters, so a global number → note map is wrong. The
skill uses **coverage**:

1. For each body file, collect its body-link numbers.
2. For every note section, count how many of those numbers it contains.
3. Choose the note section with the highest coverage.
4. Tie-break: same file first, then a section at or after the body file, then
   the nearest section.

This handles:

- A chapter split across files where the notes live in the second file
  (`index_split_006.html` → notes in `index_split_007.html`).
- One note section serving several body files
  (`index_split_009/010/011.html` → one 158-note section in
  `index_split_011.html`).
- Repeated numbers in a later chapter (`index_split_008.html` and the 1–158
  section both contain notes 6/11/…; coverage picks the right one).

### Rewrite

Each note paragraph becomes:

```html
<aside class="footnote calibre_7" id="en_index_split_004_3"
       epub:type="footnote" role="doc-footnote">
  <a class="fn-num" href="index_split_004.html#enref_index_split_004_3">
    <span class="calibre_18">[3]</span>
  </a>
  《尚书·禹贡》，可以在……
</aside>
```

Each body link becomes:

```html
<a class="noteref" epub:type="noteref" role="doc-noteref"
   href="index_split_004.html#en_index_split_004_3"
   id="enref_index_split_004_3"><sup><span class="calibre_18">[3]</span></sup></a>
```

Cross-file links use the note file name, for example
`href="index_split_007.html#en_index_split_007_11"`.

Note ids use `en_<file-stem>_<n>`; body ref ids use
`enref_<file-stem>_<n>`, with a suffix if the same number appears twice in one
file. The note's leading `[n]` link becomes a back-link to the first body
reference.

## “注” icon repair (`note-icons`)

In the affected files, each inline note is a single-item list:

```html
<ol class="calibre_15"><li value="1" class="calibre_16">基于George
Pararas-Carayannis, “Historical Earthquakes in China”。</li></ol>
```

and the text contains a matching `<sup><img>` marker. The counts match in every
affected document (15/15, 69/69, 55/55, 71/71, 111/111 in the test book), so the
skill maps them **in document order**:

```html
<li value="1" class="footnote calibre_16" id="in_index_split_005_1"
    epub:type="footnote" role="doc-footnote">基于George Pararas-Carayannis……</li>
```

```html
<a class="noteref" epub:type="noteref" role="doc-noteref"
   href="#in_index_split_005_1" id="inref_index_split_005_1"><sup>注</sup></a>
```

If the counts differ, the skill logs `NOTE-ICON-UNMAPPED` and leaves the file
alone. Mapping by position is only safe when the counts line up.

## Ad-page removal (`--remove-ads` / `--remove-pages`)

The test book had two copies of the same WeChat ad page:

- `33 - 副本.html` in the manifest (`id="id"`) and spine.
- `33.html` in the manifest (`id="id1"`) and at the end of the spine.

`PAGE-AD` uses a two-tier signal model:

- **Strong ad terms**: `免费得到`, `回复链接`, `书单`, `电子书下载`,
  `网盘`, `QQ`, `加微信`, `代找书`, `找书服务`, `z-library`…
- **Weak terms**: `公众号`, `服务号`, `关注`, `微信`, `二维码`, `官网`,
  `微博`, `天猫`… These never trigger removal on their own.

A page needs at least two strong terms (or one very strong term such as
`免费得到`/`网盘`/`z-library`/`加微信`) and a score ≥ 0.80. The score also
considers title mismatch, TOC/NCX absence, short length, and out-of-package
images.

**Copyright/imprint veto.** Pages with legal metadata (`ISBN`, `CIP`,
`图书在版编目`, `版权所有`, `出版发行`, `版次`, `印次`, `定价`…) or a publisher
contact pattern (official website plus Weibo/Tmall and official 公众号/服务号,
with no strong ad terms) are not flagged. This prevents a legitimate colophon
such as the 理想国 contact page—website, Weibo, Tmall, official 公众号/服务号
QR codes—from being mistaken for an ad just because it mentions “公众号”.

The diagnosis prints a compact removal plan:

```text
## 建议删除
- `33 - 副本.html`（score=0.99）：广告 score=0.99（强广告词：免费得到/回复链接/书单/...）
- `33.html`（score=0.99）：重复页；keep=（两页都是广告，均删除）

python3 repair_epub.py "book.epub" --remove-pages "33 - 副本.html,33.html"
```

Preview and execute without copying hrefs:

```bash
python3 repair_epub.py book.epub --remove-ads        # plan only
python3 repair_epub.py book.epub --remove-ads --yes  # delete
```

Only pages scoring ≥ 0.80 are auto-proposed. `--remove-ads` never deletes
without `--yes`. Duplicate pages are auto-proposed only when at least one side
is an ad; ordinary duplicate chapters stay report-only. The explicit
`--remove-pages` path remains available for a page the user has inspected
manually.

This removes the manifest items, spine itemrefs, NCX entries, and the files,
which also clears the dangling `../images/...` links inside the ad pages.

## Test-book results

Input: `黄河从大禹治水到人类世`.

- Numbered links: 273, all mapped to 273 note paragraphs; 0 unmatched.
- Note text: 273 asides, exact text preserved (0 missing, 0 extra).
- “注” icons: 321, all linked to 321 inline `<ol>` notes.
- Ads: 2 pages removed; manifest/spine no longer contain them.
- Output: `noteref 594 / footnote 594`, validator 0 error / 0 warning.

## Guards

- `endnotes` does not guess when a body link's number is absent from the chosen
  note section; it logs the partial coverage.
- `note-icons` does not map when icon/list counts differ.
- `--remove-pages` is always explicit; the diagnostic only proposes it.
- Note IDs include the file stem, so repeated numbers across chapters do not
  collide.
