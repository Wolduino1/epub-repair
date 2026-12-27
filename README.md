# epub-repair

<a href="README.md">English</a> |
<a href="README.zh.md">简体中文</a>

Diagnose and repair EPUB e-books that misbehave in readers: broken footnotes,
numbered endnotes, “注” image icons, ad pages, PDF-conversion artefacts, missing
covers, and EPUB structure problems. It is a standard Agent Skill (`SKILL.md` +
scripts + references) that works in any agent capable of reading files and
running Python scripts.

## Features

- Read-only diagnosis with compact, symptom-routed reports
- Conservative repairs that always write a new file and leave the source EPUB untouched
- Fix broken footnotes and endnotes, including WeRead `data-wr-footernote` exports, numbered endnotes, and “注” image icons
- Optional PDF-conversion cleanup: extra spaces inside Chinese words, dashes, ellipses, punctuation, quotes, and middle dots
- Optional cover repair: declare an existing image, add a cover page, and write EPUB3 `cover-image` metadata for Apple Books and iReader
- Optional single-file split: split a whole book crammed into one spine document into chapters at top-level TOC boundaries, rewriting links and manifest/spine
- Detect high-confidence ad/duplicate pages with `--remove-ads` preview and `--yes` execution
- Built-in validation plus optional local EPUBCheck; read-only source-vs-output spot checks
- Optional Simplified/Traditional Chinese conversion via OpenCC
- Works with any `SKILL.md`-compatible agent that can run Python scripts

## Install

Requirements:

- Python 3.9+ (core scripts use the standard library only)
- Optional: OpenCC (`pip install opencc-python-reimplemented`) for Simplified/Traditional conversion
- Optional: Java + EPUBCheck for official validation

### Install This Skill (`SKILL.md`)

```bash
npx skills add Wolduino1/epub-repair -y -g
```

Example:

```bash
npx skills add https://github.com/Wolduino1/epub-repair -y -g
```

Or copy/symlink the `epub-repair/` folder into your agent's skills directory.

## Usage

Ask your agent in natural language, for example:

- “这本 EPUB 的脚注点不开，帮我诊断并修复：`./book.epub`”
- “这本 EPUB 是从 PDF 转出来的，中文词间有很多空格，帮我清理一下”
- “帮我检查这本 EPUB 在 Apple Books 上有没有封面问题”
- “把这本书从简体转成繁体，保留原来的链接和样式”

The skill runs the workflow: diagnose → explain → repair → validate →
spot-check. You can also run the scripts directly:

```bash
python3 scripts/diagnose_epub.py book.epub --profile auto
python3 scripts/repair_epub.py book.epub
python3 scripts/validate_epub.py "book（修复版）.epub"
python3 scripts/spotcheck_epub.py book.epub "book（修复版）.epub"
```

Common options:

- `--dry-run`: preview the change log without writing a file
- `--fix <groups>`: run selected fix groups (default: `safe`)
- `--fix cjk-spaces`: remove PDF-wrap spaces inside Chinese words
- `--fix pdf-artifacts`: full PDF-artifact cleanup (includes `cjk-spaces`)
- `--fix cover`: repair missing or EPUB3-only cover metadata
- `--fix split`: split a single-file EPUB into chapters at top-level TOC boundaries
- `--remove-ads`: preview high-confidence ad/duplicate page removal; add `--yes` to execute
- `-o <path>`: choose the output file
- `--force`: overwrite an existing output file (ask first)

See `SKILL.md` and `references/` for all fix groups, flags, and safety rules.

## Output Structure

```text
epub-repair/
  SKILL.md
  scripts/
  references/
  examples/
  assets/
```

A repair writes a new file next to the source:

```text
book.epub                    # source (never modified)
book（修复版）.epub           # repaired output
```

## Safety

- The source EPUB is read-only; repairs write a new file.
- Existing output files are refused unless `--force` is passed.
- DRM-protected books are not processed.
- Nothing is uploaded automatically; EPUBCheck runs locally when available.
- Installations that may add system packages or Java require explicit consent.

## Use Cases

- Repair footnotes/endnotes that do nothing or jump to the wrong place
- Clean PDF-conversion artefacts before reading on Apple Books, iReader, Kindle, or Thorium
- Fix missing covers or covers ignored by older readers
- Check EPUB packaging, navigation, encoding, and links
- Convert Simplified/Traditional Chinese while preserving ids, links, and CSS

## Documentation

- `SKILL.md` — agent workflow, safety rules, and fix matrix
- `references/` — detailed repair rules, triage, diagnostic codes, and setup notes
- `examples/` — worked cases and annotated spot-check output
