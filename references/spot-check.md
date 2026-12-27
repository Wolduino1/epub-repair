# Spot-check after repair

`validate_epub.py` proves the package is structurally consistent: XML is
well-formed, anchors exist, noterefs and footnotes pair up, paths resolve.
It cannot prove that the **right** note was linked, the **right** image was
chosen as the cover, or the **right** spaces were removed. That is what the
read-only spot-check covers.

## When and how

After `repair_epub.py` (and after `convert_script.py` when used), run:

```bash
python3 <skill-dir>/scripts/spotcheck_epub.py book.epub "book（修复版）.epub"
```

- `--fix auto` (default) detects the content-level groups from the actual
  difference between source and output. Pass `--fix cjk-spaces,cover` to name
  groups explicitly; aliases: `ads` / `remove-pages` → `pages`,
  `script-conversion` → `convert`.
- `--samples N` caps samples per group (default 2, maximum 5).
- Both files are opened read-only. Nothing is written.
- Exit code: `0` all sampled groups passed, `1` at least one anomaly,
  `2` the script could not run.
- Do not replace this step with `unzip` + `grep`. Shell regexes with `\u`
  ranges behave differently across macOS/Linux and often return false hits
  (for example Latin words such as `D X`). The script does all matching in
  Python and reads UTF-8 directly.

The output is bounded: one short section per applied group, with location,
before/after snippets and residual counts. Only sample these groups; never
dump whole chapters into the conversation to "check by reading".

## What to sample per fix group

| Group | What the spot-check verifies |
|---|---|
| `cjk-spaces` | Residual `汉字 空格 汉字` count is 0; 1–2 real locations show the before and after text; spaces between Latin words are still present. |
| `pdf-artifacts` | Residual artifact count is 0 (broken down by dash/ellipsis/ASCII punctuation/middle dot/quotes); sampled replacements appear in the output; protected repeated punctuation (`!!`, `？！`, `！?`) is untouched. |
| `footnotes` | Private-attribute note count dropped; a leftover source note text now exists inside a footnote element, a `noteref` resolves to it, and a back-link exists. |
| `endnotes` | Links pointing at the chapter top dropped; a numbered note paragraph became an `<aside>` and the body link with the same number resolves to it. |
| `note-icons` | Standalone `<sup><img>` icons dropped; the former icon opens a footnote element containing the matching inline note text. |
| `cover` | `<meta name="cover">` points at an existing image; it agrees with the declared cover image; a spine page displays that image (first spine page when `cover.xhtml` was created); guide reference is shown if present. |
| `encoding` | Documents that were not UTF-8 are UTF-8 now and their text sample is preserved. |
| `pages` (ads / explicit removal) | Removed pages are listed with a snippet, the source diagnosis score/reason, and must be in the source removal plan. |
| `split` | Concatenated visible text of all spine documents is unchanged; spine document count increased; content/NCX/nav links and anchors resolve; sample part titles are shown. |
| `convert` | Manifest paths and `id` sets are unchanged; a visible-text before/after sample is shown. |

Structural groups (`epub3`, `nav`, `css`, `titles`, `language`, `entities`,
`resources`, `metadata`, `packaging`) are not content-spot-checked: they are
covered by `validate_epub.py` and reported as "交给 validate_epub.py".

## Handling anomalies

When a group reports **异常**:

1. Do not tell the user the repair succeeded.
2. Quote the specific failed spot (location and before/after) in the reply.
3. Leave the output file in place unless the user asked to remove it; explain
   which fix is unconfirmed.
4. Likely causes:
   - `cjk-spaces` / `pdf-artifacts` sample absent: the file may have been
     changed by another fix or the wrong output path was passed; rerun the
     repair on the intended file and spot-check again.
   - `footnotes` / `endnotes` / `note-icons` mapping mismatch: do not guess;
     revert that group or ask the user, and report the unmapped item.
   - `cover` wrong image or no page: list the cover page and image actually
     chosen; the user can reject it or replace the cover manually.
   - `pages` not in the removal plan: do not accept the removal; restore the
     page or rerun without `--remove-ads`.
5. Re-run `validate_epub.py` after any corrective action.

## Reporting snippet

Add one line per sampled group to the report's **验证** section, for example:

```markdown
- 抽查：`OEBPS/ch1.xhtml` “周 围” → “周围”；残留 0（cjk-spaces 通过）
- 抽查：编号 [1] 正文链接 → `ch1.xhtml#en_ch1_1`，注释文本一致（endnotes 通过）
- 抽查：封面 `cover1.jpeg`，首屏 `titlepage.xhtml`（cover 通过）
```

If any group is 异常, replace 通过 with the concrete failure and move the
unconfirmed item into 未修项.
