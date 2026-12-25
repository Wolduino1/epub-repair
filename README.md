# epub-repair

Diagnose and repair EPUB e-books that misbehave in readers: private-attribute
footnotes, numbered endnotes that jump to the chapter start, “注” image icons
that are not links, ad pages, PDF-conversion artefacts (extra spaces inside
Chinese words, `----`/`ーー` dashes, ASCII punctuation, mismatched quotes),
dangling anchors, duplicate IDs, EPUB2 structure,
missing EPUB3 nav, legacy encodings, undeclared entities, case-mismatched
resource paths, missing or EPUB3-only cover metadata (Apple Books or 掌阅 iReader
shows no cover), and
packaging problems. It also includes an optional Simplified/Traditional Chinese
converter.

- `SKILL.md` — symptom-first workflow, safety rules, fix matrix.
- `scripts/` — read-only diagnosis, conservative repair, validation, optional
  EPUBCheck detection/setup.
- Ad/duplicate pages are scored by the diagnosis; `--remove-ads` previews the
  high-confidence removal and `--remove-ads --yes` executes it. Copyright and
  publisher-contact pages are suppressed even when they mention “公众号”.
- `--fix cjk-spaces` (opt-in) removes PDF-wrap spaces inside Chinese words;
  `--fix pdf-artifacts` (opt-in) also normalises dashes, ellipses, common
  middle dots, straight/reversed quotes and Chinese-context punctuation.
  Repeated/mixed `!!`/`？！` are reported only (`TEXT-PUNCT-AMBIG`).
- `--fix cover` (opt-in) declares an existing cover image, adds `cover.xhtml`
  as the first spine item, and writes `meta name="cover"` + guide reference
  (plus EPUB3 `cover-image`). For EPUB3-only covers it adds the legacy
  `meta name="cover"` and reuses an existing cover page when present. It never
  creates artwork.
- `scripts/convert_script.py` — optional `s2t`/`t2s` and regional variants via
  OpenCC; core repair stays stdlib-only.
- `scripts/spotcheck_epub.py` — read-only content spot-check comparing source
  and output (`auto` or explicit `--fix` groups); samples before/after text
  and residual counts for cjk-spaces, pdf-artifacts, footnotes, endnotes,
  note-icons, cover, encoding, pages and conversion. Bounded output, exit 1 on
  anomaly; documented in `references/spot-check.md`.
- `references/` — triage, diagnostic codes, footnote repair, numbered endnotes,
  PDF artifacts, cover repair, spot-check, script conversion, EPUB3 upgrade,
  reader compatibility, EPUBCheck setup.
- `examples/` — optional non-normative worked cases and annotated spot-check
  output (`README.md`, `cases.md`, `spotcheck-sample.md`).
- `assets/` — note typography.

Install by copying or symlinking the skill folder into Cherry Studio's managed
skills directory (`$CHERRY_STUDIO_SKILLS_DIR`).

