# PDF-conversion artefacts in Chinese EPUBs

EPUBs produced from a PDF text layer (or from a PDF-derived converter) often
carry visible artefacts that are not present in the source book:

- a PDF line wrap becomes a literal space inside a Chinese word:
  `周 围`, `他 的`, `飘 扬`, `家 园`;
- PDF punctuation is extracted as ASCII punctuation inside Chinese text:
  `吗?`, `吧!`, `东西:`, `胆小鬼,`;
- dashes are mangled into `----`, `---`, `--`, `ーー`, `ー 一`, `— —` or `一一`;
- ellipses become `...`, `......`, `…...`, or a lone `…`;
- name separators are mixed: `卡辛 · 库 · 卡拉斯` (spaced middle dots) or
  `卡辛•库•卡拉斯` / `阿克伦・格里斯` (`•` U+2022, `・` U+30FB);
- straight quotes `"`/`'` appear next to Chinese text, and sometimes a curly
  `“`/`”` points the wrong way (`Casin Cu Calas“的成员`, `”我知道他不是…`);
- repeated/mixed sentence marks (`!!`, `？！`, `！?`) may be expressive rather
  than artefacts.

Two opt-in fix groups cover these:

- `cjk-spaces`: spacing only (`--fix cjk-spaces`);
- `pdf-artifacts`: the full set (`--fix pdf-artifacts`, which also runs all
  `cjk-spaces` rules).

## Diagnosis

`diagnose_epub.py` reports:

| Code | Meaning | Triggers |
|---|---|---|
| `TEXT-CJK-SPACE` | systematic Han–Han spaces | ≥ 50 `Han [ \t ]+ Han` gaps in text nodes |
| `TEXT-PDF-ARTIFACT` | dashes, ellipses, ASCII punctuation, middle dots, straight quotes | ≥ 20 non-space artefact hits |
| `TEXT-PUNCT-AMBIG` | repeated/mixed `!!`, `？？`, `？！`, `！?` | info only; never auto-fixed |

`TEXT-PUNCT-AMBIG` is deliberately report-only. For example the PDF-derived test
book has `好冷啊!!`; checking the PDF showed the source itself has `!!` there,
so it is expressive punctuation, not an extraction error.

The detection counts and the first evidence snippet are computed from text
nodes only (tags and XML entities are skipped). Thresholds exist so ordinary
headings such as `中文版序 五段旅程` and `结 论` do not trigger a report.

## Repair rules

`pdf-artifacts` is a sequence of deterministic Python regex / string rules. No
LLM is involved at repair time; the model only chooses whether to run the fix.
The input is read-only and the output is a new EPUB.

Order inside `clean_pdf_artifacts`:

1. **Dashes**
   - collapse spaces between dash characters (`— —`, `— ー`);
   - `ー 一` → `——`; runs `[—–\-ー]{2,}` → `——`; lone `ー` → `—`;
   - `一一` → `——` unless preceded by `唯/逐/统/单` or followed by
     `个/块/展示/列举/对应/说明/介绍/罗列/排开/道来/细数`.
2. **Ellipsis**
   - any run of 2+ `.`/`…` → `……`; a lone `…` → `……`.
3. **Middle dots**
   - `•`, `・`, `‧` between Han characters → `·`.
4. **Spaces** (`clean_cjk_spaces`)
   - Han + spaces + Han → HanHan;
   - Han/punctuation adjacency, opening quotes/brackets, middle dots,
     straight double quote next to Han, digit–Han gaps;
   - spaces between two Chinese punctuation marks (`？ ”` → `？”`);
   - spaces between Latin words or between Latin and Han text are NOT touched.
5. **Quotes** (per text node)
   - straight `"` / `'` → curly; reversed curly quotes are corrected;
   - double-quote direction uses a tiny two-state dynamic program scoring each
     quote's neighbours (start/end of node, punctuation, Han/Latin) and the
     original glyph; alternating open/close is preferred;
   - a single quote at the start of a text node is opening `“`, at the end is
     closing `”`;
   - `'…'` pairs around Han text → `‘…’`; a lone `'` next to Han becomes `‘`
     or `’` by context.
6. **ASCII punctuation**
   - `, ? ! : ;` adjacent to Han text or Chinese punctuation/quotes →
     `，？！：；`;
   - `.` after a Han character (not before another digit/letter/dot) → `。`;
   - repeated/mixed sentence marks (`!!`, `?？`, `！ ?`, …) are skipped and
     reported as `TEXT-PUNCT-AMBIG`.
7. **Final space cleanup** around newly created punctuation and `——`.

Applied only to text nodes and NCX `<text>` labels. Tags, attributes, ids,
hrefs, CSS, OPF metadata, file names and XML entities are copied verbatim.

### Why this does not damage legitimate Chinese spaces

- **No blanket whitespace removal.** Rules require an actual Han/punctuation
  neighbour. `Underdark 夜光真菌` keeps the Latin–Han space; `Casin Cu Calas`
  keeps its word spaces; CSS `content` and `alt` text are untouched.
- **Systemic threshold.** `TEXT-CJK-SPACE` only fires at ≥ 50 Han–Han gaps,
  separate from the intentional heading spaces (`中文版序 五段旅程`, `结 论`).
- **Opt-in.** Neither `cjk-spaces` nor `pdf-artifacts` is in the default `safe`
  set; a normal repair does not touch them.
- **Ambiguity left alone.** Repeated/mixed `!?` marks stay as-is and appear in
  the report for manual/PDF verification. `一一` has explicit exception lists.
- **Only spaces are removed** by `cjk-spaces`; non-space text is byte-for-byte
  preserved. `pdf-artifacts` additionally replaces punctuation/quotes, and the
  comparison check ignores those intentional changes while verifying every
  Han/letter/digit character remains.

## Commands

```bash
# spacing only
python3 repair_epub.py book.epub --fix cjk-spaces

# full PDF cleanup (includes spacing)
python3 repair_epub.py book.epub --fix pdf-artifacts

# full cleanup plus the normal safe repairs
python3 repair_epub.py book.epub --fix safe,pdf-artifacts
```

`diagnose` can be run first (`--profile auto` picks `layout` for `TEXT-*`
findings). The input file is never modified; an existing output is refused
unless `--force` is given; the repair is idempotent.

## Test results

《黑暗精灵系列7《变迁三部曲》》 (PDF-derived, 12 XHTML docs):

- diagnose: `TEXT-CJK-SPACE` ×9059, `TEXT-PDF-ARTIFACT` ×4814
  (dash 551 / ellipsis 214 / punct 2480 / middot 449 / quotes 1120),
  `TEXT-PUNCT-AMBIG` ×7;
- `--fix pdf-artifacts`: cleans 12 documents and 7 root NCX entries; after the
  run both counts are 0, `TEXT-PUNCT-AMBIG` remains info-level and unchanged;
- examples: `站在三辆四轮马车周围`, `他的两把弯刀挂在他的腰上`, `微风中飘扬`,
  `卡辛·库·卡拉斯`, `“Triple c”组织`, `植物——这些常见的 Underdark 夜光真菌——
  在托格`, `“嘟-dad！”`;
- `好冷啊!!` preserved; PDF page 871 confirms the source has `!!`;
- validation: 0 errors; structural warnings are the pre-existing EPUB2 version
  and missing `lang` (not changed because only PDF cleanup was requested).

## Limitations

- `pdf-artifacts` is a heuristic cleanup, not OCR re-recognition. Broken
  quotation pairing across paragraphs (e.g. a dialogue split mid-sentence in
  the source) may need manual review; the quote DP keeps odd-count cases as
  close to the original as possible.
- Repeated/mixed punctuation (`!!`, `？！`) is not auto-normalised; verify
  against the original PDF when available.
- Latin–Han spacing is preserved by design, so a PDF-derived book may still
  look spaced-out in mixed passages.
- Other OCR artefacts (wrong characters, `»`, missing text) are out of scope.
