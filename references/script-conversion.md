# Simplified / Traditional Chinese conversion (optional)

`convert_script.py` is an optional companion to the repair workflow. It converts
visible Chinese text between Simplified and Traditional variants without
rewriting tags, attributes, ids, hrefs, CSS, or file names.

It does **not** use EbookLib or BeautifulSoup. EbookLib is AGPL-3.0 and its
writer rebuilds the package; BeautifulSoup re-serializes HTML. Both conflict
with the skill's “minimal diff, preserve the original package” approach. The
converter uses `epub_lib` for packaging and OpenCC only for the text mapping.

## Dependency

Core repair remains stdlib-only. This tool needs OpenCC:

```bash
pip install opencc-python-reimplemented
```

Without installing anything permanently:

```bash
uv run --with opencc-python-reimplemented python convert_script.py book.epub --to s2t
```

If OpenCC is missing, the script exits with the install hint instead of
crashing.

## Modes

| Mode | Direction | Target language tag |
|---|---|---|
| `s2t` | Simplified → Traditional | `zh-Hant` |
| `t2s` | Traditional → Simplified | `zh-Hans` |
| `s2tw` | Simplified → Traditional (Taiwan) | `zh-TW` |
| `s2twp` | Simplified → Traditional (Taiwan, phrases) | `zh-TW` |
| `tw2s` | Taiwan Traditional → Simplified | `zh-Hans` |
| `tw2sp` | Taiwan Traditional → Simplified (phrases) | `zh-Hans` |
| `s2hk` | Simplified → Traditional (Hong Kong) | `zh-HK` |
| `hk2s` | Hong Kong Traditional → Simplified | `zh-Hans` |
| `t2tw` | Traditional → Taiwan variant | `zh-TW` |
| `t2hk` | Traditional → Hong Kong variant | `zh-HK` |

## What is converted

- HTML text nodes (`<p>`, `<h1>`, `<title>`, list items, table cells, etc.)
- OPF metadata text: `dc:title`, `dc:creator`, `dc:contributor`,
  `dc:description`, `dc:subject`, `dc:publisher`, and refinement `<meta>`
  text (for example `file-as`)
- NCX `<text>` labels and `docTitle`
- `lang` / `xml:lang` on `<html>`, `xml:lang` on `<package>`, and
  `dc:language`
- Plain-text manifest items (`text/plain`, `.txt`)

## What is not converted

- Tag names, attribute names, ids, classes, `href`, `src`, `srcset`
- File names and ZIP entry names
- CSS (including `content: "…"` strings)
- `dc:identifier` (UUID/ISBN), `dc:date`, `dcterms:modified`
- `<script>` and `<style>` contents
- `<code>` / `<pre>` contents by default; add `--include-code` to convert them
- `alt` / `title` attributes (visible in some readers, but converting attributes
  is riskier; ask if a book needs it)

Keeping ids/hrefs unchanged means old bookmarks, footnote links, and CSS
selectors keep working even when the visible text changes.

## Commands

```bash
# Traditional output: book（繁体版）.epub
python3 convert_script.py book.epub --to s2t

# Back to Simplified, explicit output
python3 convert_script.py book-traditional.epub --to t2s -o book-simplified.epub

# Preview only
python3 convert_script.py book.epub --to s2tw --dry-run

# Convert code/pre text too (rarely needed)
python3 convert_script.py book.epub --to s2t --include-code
```

The input is read-only. Existing output is refused unless `--force` is passed.
After writing, the script reopens the result and reports the structural error
count; a new error makes it exit non-zero.

## Test-book results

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

## Limitations

- OpenCC is a character/phrase converter; proper nouns, names, and regional
  vocabulary can still need review. `s2twp` / `tw2sp` apply phrase mappings.
- Ids and hrefs are intentionally left in the original script, so a Chinese id
  may not match the converted visible text. That is by design for link safety.
- CSS `content` strings are not converted; if a book uses CSS-generated visible
  text, review it manually.
- `code`/`pre` are skipped by default; use `--include-code` if the book uses
  them for prose rather than code.
- Conversion is not a substitute for repair. Run `diagnose_epub.py` and
  `validate_epub.py` as usual.
