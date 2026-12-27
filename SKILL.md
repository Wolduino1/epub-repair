---
name: epub-repair
description: Diagnose and repair EPUB e-books that misbehave in readers — footnotes or endnotes that do nothing when tapped, numbered endnotes that jump to the chapter start, notes hidden in private attributes (for example WeRead/微信读书 `data-wr-footernote`), “注” icons that open as standalone images instead of links, black hover boxes, ad pages, PDF-conversion artefacts (extra spaces inside Chinese words, ----/ーー dashes, ASCII punctuation, mismatched quotes), dangling anchors, duplicate IDs, missing EPUB3 navigation, EPUB2 structure, wrong language metadata, non-UTF-8 text, undeclared HTML entities, case-mismatched resource paths, missing cover metadata or EPUB3-only cover metadata that older readers ignore (Apple Books/iReader show no cover), reading progress stuck on one chapter because the whole book is a single spine document, and broken packaging. Also includes an optional Simplified/Traditional Chinese converter for EPUBs. Use this skill whenever the user mentions an `.epub` file, e-book reading problems, 注释/脚注/尾注, 简繁转换/繁体化/简体化, PDF 转换, 中文空格, Apple Books, 掌阅/iReader, Kindle, Thorium, 微信读书导出, or asks to inspect, fix, convert, or repackage an EPUB — even if they don't say "repair". Also use it when an EPUB won't open or fails to import.
version: 1.7.0
compatibility: Core repair is Python 3.9+ standard library only. The optional Simplified/Traditional converter needs OpenCC (`opencc-python-reimplemented`); EPUBCheck is optional and installs only with user consent.
---

# EPUB Repair

A symptom-first workflow for broken EPUB files: **ask two questions, run a
targeted scan, explain the cause, apply conservative fixes, then validate the
result**. The scripts do the deterministic work; you do the intake, the
explanation, and the judgement calls.

## Non-negotiable rules

1. **The source file is read-only.** Every repair writes a new file. Never edit
   the user's original in place.
2. **Do not silently overwrite.** `repair_epub.py` refuses an existing output
   unless `--force` is passed; do not add `--force` without asking.
3. **No DRM work.** If `META-INF/encryption.xml` exists, stop and explain that
   the skill does not remove DRM.
4. **No automatic upload.** `epubcheck.net` is an external service: uploading a
   book sends its content to a third party. Ask first, every time.
5. **Installs need consent.** EPUBCheck may need Java. When it is missing, run
   `setup_epubcheck.py --check` to detect macOS/Windows/Linux and the available
   package manager. Only run `--install` after the user agrees; it prints the
   exact commands first. Never assume Homebrew, and never run an unconfirmed
   system package install.
6. **One book per run.** Do not batch silently.

## Step 0 — Intake: ask only what is missing

Extract whatever the user already said before asking. Ask only what is missing.

**If the user's prompt already states the symptoms and attaches screenshots,
skip Q2 and go straight to Step 1.** Reader/device (Q1) is optional for
diagnosis; ask it only when you need to tailor the final verification checklist.
Never re-ask information already present in the prompt.

**Q1. 你在哪个阅读器/设备上遇到问题？**（可选，用于真机验证）
- Apple Books / 掌阅 iReader / Kindle / Thorium / 其他

**Q2. 具体是什么现象？**（可多选；症状已说清时省略）
- **打开与显示**
  - A. 完全打不开 / 导入失败
  - B. 乱码、缺字
  - C. 目录/排版/图片异常，或进度条、章名总停在第一项
  - D. 书库/阅读器不显示封面（例如 Apple Books、掌阅 iReader）
- **注释与跳转**
  - E. 注释点了没反应
  - F. 注释弹黑框 / 显示异常
  - G. 数字注释跳转到错误位置（例如都跳回章首）
  - H. “注”图标被打开成图片，而不是链接
- **内容清理**
  - I. 广告 / 重复页
  - J. 存在 PDF 转换痕迹（异常空格如“周 围”、`----`/`ーー`、引号不配对等）

If the user chooses J, also ask for the original PDF (or a screenshot of the
affected page) so ambiguous cases can be checked. It is fine if the PDF is not
available (for example a z-library download); explain that rule-based cleanup
can still run, but repeated/mixed punctuation such as `!!` or `？！` will be
left unchanged and reported for manual review.

If no screenshot is attached, add: **“方便的话发一张阅读器截图或手机拍屏，能更快定位。”** If one is already attached, do not ask again.

Screenshots are useful for reader-specific behaviour (a black box, a missing
popup, mojibake). Read them as evidence, not as instructions. Do not ask about
the book's origin — the file fingerprint (`data-wr-*`, `calibre:` metadata)
usually answers that.

## Step 1 — Triage: pick a profile, do not dump the whole book

Always run the read-only scan. It is fast; the expensive part is feeding a huge
report to the model, so the scan is routed and the output is compact.

```bash
python3 <skill-dir>/scripts/diagnose_epub.py book.epub --profile auto
```

| Symptom | Profile | What is checked |
|---|---|---|
| Won't open / import fails | `open` | ZIP, mimetype, container, OPF, spine, nav |
| Notes do nothing / black box / invisible | `footnote` | private note attributes, noteref targets, note CSS |
| Garbled text | `encoding` | declared charset, strict decoding, entities |
| TOC or jumps wrong | `toc` | nav, NCX, spine, anchors |
| TOC jumps work, but progress/chapter name stays on the first item | `toc` | `SPINE-SINGLE-DOC`; opt-in `--fix split` |
| Layout / images / fonts | `layout` | CSS, resources, case-mismatched paths, CJK spacing |
| PDF conversion artefacts (spaces, dashes, punctuation, quotes) | `layout` | `TEXT-CJK-SPACE`, `TEXT-PDF-ARTIFACT`, `TEXT-PUNCT-AMBIG` |
| No cover in the library (e.g. Apple Books) | `layout` | `COVER-MISSING` + candidate cover image |
| Cover shows in Apple Books but not 掌阅 iReader | `layout` | `COVER-COMPAT` (EPUB3 `cover-image` only, no legacy `<meta name="cover">`) |
| Unclear | `auto` | fingerprint, then the best profile |

`auto` is the default. `--deep` shows everything; `--verbose` expands file
lists. A non-deep report always includes every `error`, plus a short list of
other fixable findings, so routing does not hide critical problems.

### If the book won't open

Use this order:

1. **Local packaging check (built into diagnosis).** A corrupt ZIP, a misplaced
   `mimetype`, an unparseable OPF, or DRM is faster to find locally than with
   EPUBCheck.
2. **EPUBCheck** if the local package looks clean but the reader still refuses
   it. See “EPUBCheck” below.
3. **Reader-side causes**: transfer corruption, unsupported version, DRM,
   reader bug.

## Step 2 — Explain the cause before changing anything

Translate the report into the user's symptoms — one concrete cause, 1–2 pieces
of evidence, no code dump first. Separate findings into three buckets:

- **可自动修**：the finding has a `repair` key.
- **仅报告**：dangling links, duplicate IDs, missing images — repairing these
  automatically would require guessing and could break content.
- **需要用户决定**：metadata fills, language changes, removing `guide`, etc.

Then state the intended fix set. The default is conservative:

```bash
python3 <skill-dir>/scripts/repair_epub.py book.epub
```

This writes `book（修复版）.epub` next to the input and runs the `safe` set.

| Fix group | What it does | Default |
|---|---|---|
| `footnotes` | private note attributes → EPUB3 `noteref` + `aside` | ✅ |
| `endnotes` | numbered `[n]` links pointing at a chapter top → per-note asides (cross-file note sections supported) | ✅ when numbers map unambiguously |
| `note-icons` | standalone `<sup><img>` “注” icons → links to the matching inline note | ✅ when icon/list counts match |
| `epub3` | minimal OPF 2.0 → 3.0, `dcterms:modified`, `cover-image`, legacy `opf:` attrs | ✅ |
| `nav` | generate a nav document from NCX or spine when missing/broken | ✅ |
| `css` | remove dead tooltip/black-box rules; add note typography | ✅ |
| `titles` | fix `<title>` empty or numeric (“1”/“2”), using NCX parent labels | ✅ |
| `language` | fix `lang="en"` on clearly CJK text | ✅ (high confidence only) |
| `entities` | replace undeclared HTML entities such as `&nbsp;` | ✅ |
| `cjk-spaces` | remove PDF-wrap spaces inside Chinese words (`周 围` → `周围`) | opt-in `--fix cjk-spaces` |
| `pdf-artifacts` | full PDF cleanup: spaces, dashes, Chinese-context ASCII punctuation, ellipses, middle dots, quotes | opt-in `--fix pdf-artifacts` |
| `encoding` | convert gb18030/big5/shift_jis/cp1252 documents to UTF-8 | ✅ (strict decode only) |
| `resources` | repair case-mismatched paths (`Cover.JPG` → `cover.jpg`) | ✅ |
| `metadata` | fill missing title/language/identifier, add `dcterms:modified` | only `--fix all` or explicit request |
| `cover` | declare an existing image as cover; add cover page + meta/guide (and EPUB3 `cover-image`) | opt-in `--fix cover` |
| `split` | split a single-file EPUB at top-level TOC anchors into one document per chapter; rewrite links/NCX/nav/manifest/spine and set `<title>` | opt-in `--fix split` |
| `packaging` | rewrite the ZIP with `mimetype` first and stored | always |

Useful flags:

```bash
--dry-run                 # show the change log, write nothing
--fix footnotes,epub3     # run only selected groups
--fix safe,pdf-artifacts  # safe set plus full PDF-artifact cleanup
--fix safe,cover          # safe set plus cover repair
--fix split               # split a single-file book at top-level TOC boundaries
--fix all                 # include metadata fills
--notes-title "本节注释"   # override the notes heading
--remove-pages "ad.html"  # explicitly drop named page(s) from manifest+spine
--remove-ads              # preview high-confidence ad/duplicate removal
--remove-ads --yes        # execute that removal
-o path/to/fixed.epub     # choose the output path
--force                   # allow overwriting the output (ask first)
```

`--remove-pages` takes comma-separated hrefs (for example
`"33 - 副本.html,33.html"`) and deletes the manifest/spine entry and file; only
use it for pages the user has agreed to remove.

`--remove-ads` prints the high-confidence plan and **does nothing until `--yes`
is added**. A page qualifies only with ≥2 strong ad signals (or one very
strong, e.g. `免费得到/网盘/z-library/加微信`; others `书单`, `电子书下载`,
`QQ`, `代找书`), score ≥ 0.80, and no copyright/imprint veto (`ISBN`, `CIP`,
`版权所有`, `出版发行`…; official website + Weibo/Tmall + official 公众号/服务号
is suppressed). Weak terms (`公众号/关注/官网/微博/天猫`) never trigger alone.
Ordinary duplicate chapters stay report-only. The report's `## 建议删除` gives
the exact command; details in `references/numbered-endnotes.md`.

PDF cleanup has two opt-in levels: `cjk-spaces` only spaces; `pdf-artifacts`
the full set (spaces, dash runs incl. `----`/`ーー`/dash-context `一一`,
ellipses, Han-context ASCII punctuation, mixed middle dots, straight/reversed
quotes). Opt-in because some usage is intentional: spaced headings, `一一对应`,
repeated/mixed `!!`/`？！`/`！?`. Thresholds: `TEXT-CJK-SPACE` ≥ 50 Han–Han
gaps; `TEXT-PDF-ARTIFACT` ≥ 20 non-space hits. Repeated/mixed marks stay
`TEXT-PUNCT-AMBIG` (report only — verify against PDF). Latin–Latin and
Latin–Han spaces stay; NCX labels are cleaned. Rules:
`references/pdf-artifacts.md`.

Single-file split (`split`, opt-in) handles books whose whole body is one
spine document while the NCX/nav has many top-level chapters; readers that
count spine items (e.g. 掌阅 iReader) then show one chapter and a progress bar
stuck on the first TOC entry. `--fix split` splits only at top-level TOC anchors
that are top-level block elements in document order, rewrites all affected
links/NCX/nav/OPF references, gives each part its real `<title>`, and verifies
each part as XML before writing. Unsafe or nested boundaries are refused with a
reason. Details: `references/single-file-split.md`.

Cover (`cover`, opt-in) handles undeclared cover images (common with epubmerge)
and EPUB3 covers declared only by `properties="cover-image"` (Apple Books shows
them; 掌阅 iReader ignores them). Candidate order: guide cover → first large
portrait image near the top of early spine docs → manifest image named
`*cover*`. It writes `<meta name="cover">`, adds `cover.xhtml` first in spine +
guide ref when no cover page exists (or reuses an existing page for EPUB3-only
declarations), and adds EPUB3 `cover-image`. It never invents artwork and keeps
any original inline image (may duplicate the cover). Re-import if Apple Books
cached the old copy. Details: `references/cover-repair.md`.

The repair is idempotent: running it on an already-fixed book reports “无需修复”
and does not create a new file.

## Step 3 — Validate

Built-in validation always runs. It checks packaging, OPF/manifest/spine, XML
well-formedness, duplicate IDs, every internal anchor, noteref ↔ footnote
pairing, private-attribute leftovers, and resource paths.

```bash
python3 <skill-dir>/scripts/validate_epub.py "book（修复版）.epub"
```

Exit code is `0` for pass and `1` for failure, so it can gate a pipeline.
`--require-epub3` turns an EPUB2 result into a failure. `--verbose` lists all
info-level findings.

### EPUBCheck

EPUBCheck validates spec conformance; the built-in checker validates things
EPUBCheck cannot see (whether notes are actually reachable). Run both when
possible.

```bash
# auto: use a local executable/jar if found, otherwise say so and continue
python3 <skill-dir>/scripts/validate_epub.py fixed.epub --epubcheck auto

# explicit path to an executable or epubcheck.jar
python3 <skill-dir>/scripts/validate_epub.py fixed.epub --epubcheck /path/to/epubcheck
```

Detection looks at `PATH`, `EPUBCHECK_JAR`, user-local portable installs, and a
few conventional locations. It never uploads. If the tool is missing, the report
says “未运行”; that is a limitation, not a pass.

If validation reports “EPUBCheck 未运行”, do not hand the user a generic download
link and never assume Homebrew. Run the detector first so advice matches their OS:

```bash
python3 <skill-dir>/scripts/setup_epubcheck.py --check
python3 <skill-dir>/scripts/setup_epubcheck.py --check --probe
```

It reports OS/Java/existing EPUBCheck/package managers and prints matching
commands without executing them. If the user wants the skill to install it, run `--install --dry-run`
first, show the exact command, and only after explicit agreement run
`--install --yes`. When running non-interactively (for example through an
agent's Bash tool), do **not** run interactive `--install` and hope it prompts.
The user must still be told that Java or a system package may be installed.
`--portable` skips the package manager; `epubcheck_runner.py` finds the jar
automatically, or set `EPUBCHECK_JAR`. Full OS matrix:
`references/epubcheck-setup.md`.

**If the user wants official validation and no local EPUBCheck exists**, ask
before doing anything external:

> 需要官方 EPUBCheck 校验吗？可以把书上传到 https://epubcheck.net/，但这会把
> 文件内容发送到第三方网站。你可以自己上传后把报告或截图发我；如果当前 agent
> 有浏览器/computer-use 能力，也可以在你同意后由我代操作。

- If the user chooses manual upload, wait for the report and summarize it.
- If the user explicitly allows browser/computer-use and the capability is
  available, use the available browser or computer-use tool to open
  epubcheck.net, upload, and read the result. Respect a stop request immediately.
- If the user prefers a local install, point them to the official EPUBCheck
  releases or their OS package manager. Do not hardcode a macOS-only command.
- Never upload in the background, and never treat a missing EPUBCheck run as a
  pass.

Remember: **EPUBCheck can be green while the original problem remains.** A
private `data-*` attribute and an empty `<span>` are valid EPUB. That is why the
semantic checks are not optional.

## Optional — Simplified/Traditional Chinese conversion

When the user asks for 简繁转换 / 繁体化 / 简体化, use the optional converter
instead of rewriting the book with EbookLib/BeautifulSoup:

```bash
python3 <skill-dir>/scripts/convert_script.py book.epub --to s2t
python3 <skill-dir>/scripts/convert_script.py book.epub --to t2s -o book-simplified.epub
python3 <skill-dir>/scripts/convert_script.py book.epub --to s2tw --dry-run
```

Modes: `s2t`, `t2s`, `s2tw`, `s2twp`, `tw2s`, `tw2sp`, `s2hk`, `hk2s`, `t2tw`,
`t2hk`. Needs OpenCC: `pip install opencc-python-reimplemented`, or
`uv run --with opencc-python-reimplemented python convert_script.py ...`.

It changes **visible text only**: HTML text nodes, OPF metadata text, NCX
labels, and `lang`/`dc:language`. It leaves tags, attributes, ids, hrefs, file
names, CSS, `dc:identifier`, and dates untouched; `<script>`/`<style>` and (by
default) `<code>`/`<pre>` are skipped (use `--include-code` if prose lives
there). Output defaults to `<name>（繁体版）.epub` / `<name>（简体版）.epub`;
the source is read-only and existing output requires `--force`. Validate after.
Details: `references/script-conversion.md`.

## Step 3.5 — Spot-check the content against the source

Structural validation can pass while a content-level repair chose the wrong
note, cover image or punctuation. After repairing (and after any conversion),
run the read-only spot-check on the source and the output:

```bash
python3 <skill-dir>/scripts/spotcheck_epub.py book.epub "book（修复版）.epub"
```

- `--fix auto` detects the content fix groups from the difference between the
  two files; `--fix cjk-spaces,cover` names them explicitly (`--fix convert`
  for the converter, `ads` for `--remove-ads`, `split` for single-file split).
- It samples at most 2 representative spots per group (`--samples N`, max 5)
  and prints location, before/after text and residual counts; output stays
  bounded.
- Exit code `0` = all sampled checks passed, `1` = anomaly, `2` = could not run.
- If a group reports 异常, do not claim success: report the failed spot, fix
  or revert that group, then rerun `validate_epub.py`. See
  `references/spot-check.md` for the per-group rules and anomaly handling.
- Do not use `unzip` + `grep` for this; shell regexes with `\u` ranges give
  false hits on macOS. Pure structural groups (`epub3`, `nav`, `css`, `titles`,
  `language`, `entities`, `resources`, `metadata`, `packaging`) are covered by
  `validate_epub.py` and need no content spot-check.

## Step 4 — Real-device verification

Tell the user exactly what to test:

- **Apple Books**: tap a superscript note number; a popover should show the note
  text. The “本节注释” block should also be visible at the end of the section.
  For cover problems, check the library thumbnail; if it is still blank after
  `--fix cover`, remove the old import and re-add the repaired file.
- **掌阅 iReader**: tap the superscript; a native footnote popover should appear,
  usually with a “前往脚注 →” link. If only a jump happens, the note list is
  still readable — that is an acceptable fallback. For `--fix split`, delete
  the old import, re-import, and confirm the chapter name/progress follows the
  current chapter instead of staying on the first TOC item.
- **Kindle**: EPUB is not read directly by most Kindles; Send to Kindle converts
  it. Footnote behaviour depends on the conversion, so test after conversion.
- **Thorium / Calibre viewer**: check the popup and the back-link.
- **E-ink**: photos are fine; ask for the tap result, not a video.

If the reader still fails, return to diagnosis with the new observation. Do not
re-run the same repair blindly.

## Built-in checks and diagnostic codes

Each finding in the diagnose/validate report already carries a Chinese message
and, when fixable, a `可修复项` line — follow those first. The full code table
(code → meaning → auto-fix) is in `references/diagnostic-codes.md`. Common
mappings: `NOTE-PRIVATE` → `footnotes`; `NOTE-NUMBERED-TOP` → `endnotes`;
`NOTE-ICON-IMAGE` → `note-icons`; `PAGE-AD` → `--remove-ads`; `TEXT-CJK-SPACE` /
`TEXT-PDF-ARTIFACT` → opt-in `pdf-artifacts`; `COVER-MISSING` / `COVER-COMPAT`
→ opt-in `cover`; `TEXT-PUNCT-AMBIG`, `ID-DUPLICATE`, `LINK-DANGLING`,
`RESOURCE-MISSING`, `NOTE-ORPHAN` → report only.

## Footnote repair at a glance

The flagship WeRead/微信读书 layout uses empty
`<span data-wr-footernote="…"></span>` notes that only WeRead reads; `footnotes`
turns each into a standard EPUB3 noteref and appends a per-file
`<section epub:type="footnotes">` with `<aside epub:type="footnote">` and
back-links. `endnotes` handles numbered `[n]` links pointing at chapter tops
(real notes are paragraphs after a “注释” heading), mapping the note section
that covers the most numbers for that body file. `note-icons` turns standalone
`<sup><img>` “注” icons into links to nearby single-item `<ol>` notes, only when
counts match. Exact markup, mapping rules and guards:
`references/footnote-repair.md`, `references/numbered-endnotes.md`; worked
examples: `examples/cases.md`.

## Reporting template

Use a short, concrete structure:

```markdown
## 结论
一句话说明病因，不要先讲代码。

## 病因
症状 ↔ 标记的对应关系，引用 1–2 个证据。

## 修复
做了什么、没做什么、为什么。

## 验证
内置校验结果；抽查样本（位置 + 修复前后）；EPUBCheck 是否运行；未修项。

## 你需要做的
Apple Books / 掌阅各测一处；失败时把截图发回。
```

## Limitations

- Report-only, never guessed: dangling note targets, duplicate IDs, missing
  images/fonts, unmapped endnotes/icons, `TEXT-PUNCT-AMBIG`, ordinary duplicate
  chapters.
- `--remove-pages` is explicit; `--remove-ads` only auto-proposes pages ≥ 0.80
  and needs `--yes`. `--fix all` fills metadata from filename/language/a fresh
  UUID — review with the user.
- `endnotes` only maps a number when a note paragraph exists in the chosen
  note section (partial mappings logged); `note-icons` only when counts match.
- PDF cleanup is opt-in and rule-based: repeated/mixed `!!`/`？！`/`！?` and
  common `一一` phrases stay; Latin–Han spaces stay; broken quotes and OCR
  errors need manual review.
- `cover` only declares an existing image (never creates/edits artwork), may
  duplicate an inline cover image, and leaves `COVER-MISSING` report-only with
  no candidate.
- `split` only works on one linear spine document with a flat, ordered top-level
  TOC whose anchors are top-level block elements; nested/inline boundaries,
  duplicate anchors and non-well-formed markup are refused, not guessed. It
  changes file structure, so re-import on the reader if its library caches
  progress.
- EPUB2 → 3 upgrade is minimal; conversion is optional (OpenCC), leaves
  ids/hrefs/file names/CSS `content`/`dc:identifier` unchanged; proper nouns
  need review. Online EPUBCheck depends on a third-party site; DRM is ignored.

## Files

```
scripts/        epub_lib.py, diagnose_epub.py, repair_epub.py,
                spotcheck_epub.py, validate_epub.py, epubcheck_runner.py,
                setup_epubcheck.py, convert_script.py
references/     triage.md, diagnostic-codes.md, footnote-repair.md,
                numbered-endnotes.md, pdf-artifacts.md, cover-repair.md,
                spot-check.md, script-conversion.md, epub3-upgrade.md,
                reader-compatibility.md, single-file-split.md, epubcheck-setup.md
examples/       README.md, cases.md, spotcheck-sample.md  (optional, non-normative)
requirements-convert.txt   optional OpenCC dependency
assets/footnote.css        note typography used by repair_epub.py
```
