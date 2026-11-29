# WiperTrace — Architecture

WiperTrace attributes NTFS file-wiping activity to the tool that performed it.
It reads file-system journals, $MFT residue and Windows execution artifacts,
evaluates them against a database of per-tool signatures, and produces a ranked,
confidence-scored attribution with an auditable evidence trail.

This document describes how the software is structured, the data contracts
between its components, how signatures and scoring work, and how the
signatures were derived from lab data with machine learning.

---

## 1. Design principles

| Principle | What it means in code |
|---|---|
| **Read-only** | Nothing writes to the evidence. `collect` copies artifacts out of an image and SHA-256 hashes them into `acquisition_manifest.json`; `analyze` hashes every input CSV into the report's manifest. |
| **Parse with established tools, interpret in WiperTrace** | WiperTrace does not re-implement $MFT/$J/Prefetch parsing. MFTECmd, PECmd, AmcacheParser and a $LogFile parser produce CSV; WiperTrace normalises that CSV. |
| **Signatures are data, not code** | Per-tool behaviour lives in `signatures/default.yaml`. Supporting a new tool means adding YAML rules, not Python. |
| **Every rule declares the artifacts it needs** | If an artifact is missing, empty or failed to parse, the rules that need it are `not_evaluable` rather than `not_matched`, so the result degrades gracefully. |
| **Every verdict carries its evidence** | Each rule result stores the rows (CSV file + row number) that satisfied it, so every conclusion traces back to the parser output. |
| **Explicit scope** | Known limitations (offline wipers, metadata corruption, journal roll-over, indistinguishable overwrite modes, provisional rules) are printed in every report. |

---

## 2. Pipeline

```
  ┌─────────────────────┐   raw / E01 image
  │ 1. ACQUISITION      │──► pytsk3 (+ pyewf for E01) copies out          (optional: parser CSVs
  │  acquisition/       │    $MFT, $LogFile, $J, Prefetch\*.pf,             can be supplied directly)
  │  (`collect`)        │    Amcache.hve ──► runs MFTECmd / PECmd / AmcacheParser
  └─────────┬───────────┘
            │  case directory of parser CSVs  + acquisition_manifest.json (SHA-256)
            ▼
  ┌─────────────────────┐
  │ 2. EXTRACTORS       │  case.py finds CSVs by name pattern (or explicit --<artifact>)
  │  extractors/        │  one extractor per artifact class; tolerant column mapping
  │                     │  CSV row ──► Event(source, ops, timestamp, file_ref, name, attrs, origin)
  └─────────┬───────────┘
            │  event store  dict{ usnjrnl: [Event…], mft: […], logfile: […], prefetch: […], amcache: […] }
            │  + ArtifactStatus per class (present / empty / missing / error)
            ▼
  ┌─────────────────────┐
  │ 3. RULE ENGINE      │  load + validate signatures YAML
  │  engine/            │  for each rule: requirements available? ──► matcher.evaluate() ──► RuleResult
  │                     │  correlate rules run last (they read other rules' results)
  └─────────┬───────────┘
            │  [RuleResult(rule, status, strength, evidence[])]
            ▼
  ┌─────────────────────┐
  │ 4. SCORING / REPORT │  per-tool support, coverage, confidence; ranking; conclusion
  │  scoring.py         │  (attributed / ambiguous / no_wiper_indicated / insufficient_artifacts)
  │  report/            │  ──► wipertrace_report.json  +  wipertrace_report.md
  └─────────────────────┘
```

`pipeline.analyze()` runs stages 2–4; `cli.py` wires stage 1 to `collect` and
stages 2–4 to `analyze`. The optional `--since/--until` filter is applied in
stage 2 and keeps events that have no timestamp (most $LogFile records).

---

## 3. Repository map

```
dfwipertracer/
├── pyproject.toml                 package metadata; extras: image (pytsk3, libewf-python), dev (pytest)
├── README.md                      purpose, what it does, how, what it uses
├── USER_MANUAL.md                 installation, running, customisation, testing, troubleshooting
├── ARCHITECTURE.md                this file
├── wipertrace/
│   ├── __init__.py                version, ARTIFACTS (the five artifact class names)
│   ├── cli.py                     `wipertrace collect | analyze | rules | demo`
│   ├── models.py                  Event, Origin, ArtifactStatus, Rule, RuleResult, ToolVerdict, AnalysisResult
│   ├── util.py                    op-name canonicalisation, timestamp / int / bool parsing, hashing
│   ├── config.py                  COLUMNS (header candidates), DISCOVERY (file patterns), SCORING thresholds
│   ├── case.py                    find input CSVs, apply explicit paths / --drop, hash them into a manifest
│   ├── pipeline.py                case → extract → evaluate → score → AnalysisResult (+ limitations)
│   ├── acquisition/
│   │   ├── image.py               open raw/E01, list NTFS volumes, copy out artifacts (pytsk3, pyewf)
│   │   └── eztools.py             run MFTECmd / PECmd / AmcacheParser (.exe, or .dll via dotnet)
│   ├── extractors/
│   │   ├── base.py                CSV reader, column resolution, Extractor ABC
│   │   ├── usnjrnl.py             MFTECmd $J CSV
│   │   ├── mft.py                 MFTECmd $MFT CSV (+ derived: all_si_ts_1601, all_fn_ts_1601, …)
│   │   ├── logfile.py             $LogFile CSV (LogFileParser column names by default)
│   │   ├── prefetch.py            PECmd CSV (one EXECUTION event per recorded run time)
│   │   └── amcache.py             AmcacheParser *FileEntries CSV
│   ├── engine/
│   │   ├── signatures.py          YAML loading + validation
│   │   ├── context.py             EvalContext: event store + cached groupings (rename chains, per file)
│   │   ├── matchers.py            rename_chain, per_file_count, match, correlate
│   │   └── evaluator.py           availability check, evaluation order, RuleResult
│   ├── scoring.py                 support / coverage / confidence, ranking, conclusion
│   ├── report/                    json_report.py, markdown_report.py, write_reports()
│   ├── testing/synth.py           synthetic case generator (tests and `wipertrace demo`)
│   └── signatures/default.yaml    bundled signature database (DB 0.2.0, 7 tools, 38 rules)
├── tests/                         pytest suite (`python -m pytest`)
│   ├── conftest.py                run_case fixture: write a synthetic case and analyse it
│   ├── test_attribution.py        end-to-end attribution per tool and control, ablations, evidence rows
│   ├── test_matchers.py           each matcher kind and EvalContext groupings on hand-built events
│   ├── test_scoring.py            support / coverage / confidence maths, labels, conclusion logic
│   ├── test_extractors.py         column resolution, derived fields and ordering on small CSVs
│   ├── test_case_config_models.py case discovery, column overrides, data models, util helpers
│   ├── test_pipeline_and_engine.py  time filters, artifact states, evaluator, signature validation,
│   │                              reports, synthetic generator, CLI errors, evaluate_cases.py
│   ├── test_signatures.py         bundled DB loads; invalid DBs report every error
│   ├── test_cli_and_reports.py    demo → analyze → JSON/Markdown reports, rules command
│   └── test_util.py               op canonicalisation, timestamp and integer parsing
├── scripts/
│   ├── harness_to_case.py         lab harness run (raw $J/$MFT/$LogFile + Prefetch) → case CSVs
│   └── evaluate_cases.py          run WiperTrace over labelled cases, report accuracy
├── raw data/                      72 lab harness runs (the dataset; see §7)
└── archive/
    ├── WiperTrace_Analysis.ipynb  ML analysis that derived the signatures (see §7)
    ├── dataset-scripts/           in-VM dataset generator (Generate-WiperDataset.ps1) + installers
    └── dataset/                   generator logs and ground truth for the CCleaner and BCWipe runs
```

---

## 4. Data contracts

### 4.1 Event (common schema produced by every extractor)

| Field | Type | Notes |
|---|---|---|
| `source` | str | `usnjrnl`, `mft`, `logfile`, `prefetch`, `amcache` |
| `ops` | frozenset[str] | Canonical UPPER_SNAKE operations: `RENAME_NEW_NAME`, `FILE_DELETE`, `CREATE_ATTRIBUTE`, `EXECUTION`, `MFT_RECORD` … |
| `timestamp` | datetime (UTC) or None | $MFT events use $SI LastRecordChange; $LogFile records usually have none |
| `name` | str or None | File name / executable name |
| `file_ref` / `seq` / `parent_ref` | int or None | MFT entry, sequence, parent entry |
| `attrs` | dict | Source-specific extras (size, in_use, parent_path, redo/undo op, run_count, 1601-timestamp flags …) |
| `origin` | Origin(artifact, path, row) | Audit pointer back to the parser CSV |
| `order` | int | USN / LSN / row order inside the source (sequence matters for rename chains) |

Operation names are canonicalised (`SetBitsInNonresidentBitMap` →
`SET_BITS_IN_NONRESIDENT_BIT_MAP`), so rules can be written in either spelling.

Each extractor resolves logical columns (e.g. `redo_op`) against a list of
candidate headers in `config.COLUMNS`; `--columns` prepends user-supplied
names. A CSV missing a required column raises an error and the artifact's
state becomes `error`; a CSV with no usable rows is `empty`.

### 4.2 Rule (signature database entry)

```yaml
- id: SDEL-USN-001
  tool: sdelete
  description: Letter renames per file (AAAA.AAA … ZZZZ.ZZZ)
  requires: [usnjrnl]            # each entry may be "a|b" = any of
  weight: 4.0
  calibrated: true               # false = provisional threshold
  kind: rename_chain
  params: { min_renames: 20, letter_progression: 20, ... }
```

Matcher kinds (all generic; new tools reuse them):

| kind | Checks | Typical use |
|---|---|---|
| `rename_chain` | Per file ($UsnJrnl): number of renames, name regex, alphabetic progression, same length as original, positional length pattern, time span, exclusions | SDelete letter renames, BleachBit 6 same-length rename, BleachBit 4 long→short, Eraser ×7, CCleaner Z-name |
| `per_file_count` | Per file: counts of given operations within ranges (`A|B` sums alternatives) | $LogFile Create/DeleteAttribute pairs, Eraser BASIC_INFO_CHANGE ×16, cipher bitmap operations, BCWipe stream wipe |
| `match` | Events whose fields satisfy predicates (`regex`, `iregex`, `eq`, `ne`, `in`, `range`, `prefix`, `contains`, `exists`), optionally counted per file | Prefetch/Amcache executable names, EFSTMPWP folder, $MFT residue |
| `correlate` | Two or more referenced rules of the same tool matched **and** the closest timestamps of each pair lie within `window_seconds` | "rename burst within 15 min (900 s) of an SDELETE64.EXE run" |

Validation happens at load time and all errors are reported together:
schema version, unknown kinds, tools, artifacts or parameters, duplicate ids,
missing `requires`, non-positive weights, and invalid `correlate` references
(unknown, another `correlate`, or another tool's rule). A `correlate` rule
inherits the `requires` of the rules it references.

### 4.3 RuleResult → ToolVerdict

Each rule ends in one of three states: `matched`, `not_matched`, or
`not_evaluable` (a required artifact is not `present`). Up to 40 evidence rows
are kept per matched rule (`config.EVIDENCE_CAP`).

For each tool *T*:

* **support** = Σ(weight × strength of matched rules) / Σ(weight of evaluable rules)
* **coverage** = Σ(weight of evaluable rules) / Σ(weight of all rules)
* **confidence** = support × √coverage — labelled high (≥ 0.75), medium (≥ 0.5), low (> 0)

Support measures how much of the tool's *testable* signature is present;
coverage measures how much of the signature could be tested at all; confidence
discounts verdicts that rest on few artifacts. Tools are ranked by support,
then confidence.

Conclusion logic (thresholds in `config.SCORING`: detect 0.35, attribute 0.50,
ambiguity margin 0.15):

| Condition | Conclusion |
|---|---|
| No artifact `present` | `insufficient_artifacts` |
| No tool reaches `detect_threshold`, or the top support < `attribute_threshold` | `no_wiper_indicated` |
| Second tool's support within `ambiguity_margin` of the top | `ambiguous` (all tied tools named) |
| Otherwise | `attributed`; other tools ≥ `detect_threshold` listed as "also consistent" |

Several tools can be "also consistent" because more than one wiper may have
run on the same volume.

---

## 5. Signature rationale

The bundled database (DB 0.2.0) encodes the following observed behaviours
(Windows 10/11 NTFS, one build per tool). Most were first surfaced by the
analysis in §7, then written as explicit rules.

| Tool | Behaviour | Rule(s) |
|---|---|---|
| SDelete 2.05 | 26 single-letter renames per file, then a file-ID name | `SDEL-USN-001` |
| | Letter names and ~27 Create/DeleteAttribute pairs per file in $LogFile | `SDEL-LOG-001`, `SDEL-LOG-002` |
| | 24-char file-ID name left in `$Extend\$Deleted`, original size kept | `SDEL-MFT-001` |
| | Final FILE_DELETE absent after a hard shutdown | no SDelete rule requires `FILE_DELETE` |
| cipher /w | EFSTMPWP fill directory; hundreds of bitmap operations per fill file | `CIPH-USN-001`, `CIPH-MFT-001`, `CIPH-LOG-001` |
| BleachBit 6.0.4 | One same-length random rename per file; size truncated to 0 | `BB6-USN-001`, `BB6-MFT-001` |
| BleachBit 4.6.0 | ~226-char rename, then 1-char rename; record overflow in $LogFile | `BB4-USN-001`, `BB4-MFT-001`, `BB4-LOG-001` |
| Eraser 6.2 | 7 random renames, ~16 BASIC_INFO_CHANGE, size 0, timestamps set to 1601-01-01 (the $FILE_NAME ones too) | `ERA-USN-001`, `ERA-USN-002`, `ERA-MFT-001`, `ERA-LOG-001` |
| CCleaner 6.x (secure deletion, 1 pass) | One rename per file to a same-length all-Z name (`ZZZZZZ.ZZZ`), overwrite, delete; Z name left in $MFT, size kept (rounded up to 512 bytes) | `CCL-USN-001`, `CCL-MFT-001` |
| BCWipe 7.60 | Rename to a random lower-case name (8.3 style for 8.3 names); data **and** an alternate data stream wiped (NamedDataExtend), truncated, deleted; $SI times set to 1601, $FN kept; `~BCWipe.tmp\LOGFILEWIPER` floods $LogFile | `BCW-USN-001..003`, `BCW-MFT-001`, `BCW-MFT-002`, `BCW-LOG-001` |
| All | Executable name in Prefetch / Amcache | `*-PF-001` (`requires: [prefetch\|amcache]`) |
| All | Journal pattern within 15 min of the tool's execution | `*-COR-001` |

Design decisions that follow from these behaviours:

* **Tool-level attribution only.** Overwrite settings (e.g. SDelete `-p1` vs
  `-p3`, Eraser Gutmann vs pseudorandom) leave identical metadata traces.
* **Amcache is never required.** It is filled by a scheduled inventory task
  and often lacks short-lived executions, so it is only an alternative to
  Prefetch.
* **Look-alike names are separated by count and character set.** CCleaner's
  `ZZZZZZ.ZZZ` is also SDelete's 26th name, but CCleaner renames once
  (`max_renames: 1`). BleachBit 6's same-length names mix digits and
  punctuation, so `BB6-USN-001` excludes names of one repeated letter
  (CCleaner) and letters-only names (BCWipe).
* **BleachBit versions share an executable name.** With Prefetch alone the two
  versions are `ambiguous`; journal rules separate them.
* **Provisional rules.** Five rules whose thresholds come from qualitative
  observations are `calibrated: false` (`CIPH-LOG-001`, `BB6-MFT-001`,
  `BB4-LOG-001`, `ERA-LOG-001`, `BCW-LOG-001`); when they match, the report
  lists them under limitations.

---

## 6. Extension points

| To… | Change |
|---|---|
| Support a new tool | Add a `tools:` entry and rules to a signature YAML; no code change unless the behaviour cannot be expressed by the four matcher kinds. |
| Add a matcher kind | Subclass `Matcher` in `engine/matchers.py`, set `kind` and `allowed` params, add it to `KINDS`. |
| Read a different parser's CSV | Pass `--columns` with a YAML mapping of logical → actual column names, or add candidates in `config.COLUMNS`. |
| Add an artifact class | Add an `Extractor` subclass and register it in `extractors.REGISTRY`; add the name to `ARTIFACTS` (`wipertrace/__init__.py`), and entries to `config.COLUMNS` and `config.DISCOVERY`. The `--<artifact>` CLI option is generated from `ARTIFACTS`. |
| Replace scoring | `scoring.score()` consumes only `RuleResult`s; a learned model (§7) could replace it without touching extractors or the engine. |
| Add a report format | Add a writer in `report/`, add its name to `report.WRITERS` and a branch in `write_reports()`. |

---

## 7. Development: from lab data to signatures (machine learning)

The rules in §5 were not hand-guessed: they were derived from a labelled lab
dataset and checked with interpretable machine-learning models in
`archive/WiperTrace_Analysis.ipynb`. The ML is a **development tool**: the
shipped program uses only the explicit YAML rules and the scoring in §4.3, so
every verdict stays explainable.

### 7.1 Dataset

* **`raw data/`**: 72 runs from a VMware harness (`00NN_<tool>_<mode>_<shutdown>_rN`):
  SDelete, cipher /w, BleachBit 6 and 4, Eraser, CCleaner, BCWipe, plus two
  controls (ordinary delete, rename churn); clean and hard shutdown; 3 repeats
  per configuration (24 configurations). 40 target files per run. Each run
  holds the cold-carved `$J`, `$MFT`, `$LogFile` (`evidence/*.gz`), the
  guest's Prefetch and Amcache (`artifacts/`), and `manifest.json` with the
  ground truth (tool, mode, UTC times, MFT record and sequence of every target).
* **`archive/dataset-scripts/`**: a single-VM alternative used while building
  the CCleaner and BCWipe profiles. `Generate-WiperDataset.ps1` plants a corpus,
  runs a wiper headlessly, parses the artifacts with the EZ tools and writes a
  case folder with `ground_truth.json`. `archive/dataset/` keeps those runs'
  logs and ground truth.
* `scripts/harness_to_case.py` converts harness runs into MFTECmd/PECmd-style
  CSVs (and an approximate LogFileParser CSV) so WiperTrace itself can be
  scored on them with `scripts/evaluate_cases.py`.

### 7.2 Notebook method

The notebook runs on Google Colab (pandas, NumPy, scikit-learn, matplotlib,
regipy; none are WiperTrace dependencies). It parses the raw artifacts in pure
Python (USN_RECORD_V2 records from `$J`, 1 KB `FILE` records from `$MFT`,
`RCRD` pages from `$LogFile`, Amcache via regipy), so it needs no Windows tools.

| Part | Unit | Question | Features |
|---|---|---|---|
| Task A | One wiped file (MFT record + sequence) | Which tool removed this file? | From that file's $J records: rename count, overwrite / extend / truncate / BASIC_INFO_CHANGE counts, delete flag, time span, shape of new names (length vs original, single repeated letter, entropy, digits, non-alphanumerics) |
| Task B | One run (whole volume) | Which tool ran? | Journal summary (renames per file, deletes, overwrites, EFSTMPWP, long / tilde / single-letter names) and one column per Prefetch executable |
| Part 2 | Per tool / run | What do $MFT, $LogFile and Amcache add? | $MFT residue of each target (name, parent, size, 1601 timestamps, $ATTRIBUTE_LIST); $LogFile operation counts per wiped file; Amcache tool entries |

Models are a depth-limited decision tree (readable rules) and a random forest
(feature importance). Evaluation is **leave-one-configuration-out**: the three
repeats of a configuration are near-duplicates, so each fold holds out a whole
`tool | mode | shutdown` configuration rather than using a random split.

### 7.3 Results (macro-F1, leave-one-configuration-out)

| Model | Score |
|---|---|
| Task A, per file, decision tree (depth 6) and random forest | 1.000 |
| Task B, journal only | 1.000 |
| Task B, Prefetch only | 0.867 |
| Task B, journal + Prefetch | 1.000 |
| $LogFile only (journal deleted or rolled over) | 0.985 |

### 7.4 How the findings became rules

* **Decision-tree splits → rule thresholds.** The per-file tree splits on
  rename count (> 16 SDelete, 5–16 Eraser, 2 BleachBit 4, 1 BleachBit 6 /
  CCleaner / BCWipe), then overwrites, BASIC_INFO_CHANGE and name entropy
  (CCleaner's all-Z names vs BCWipe's random ones). These became the
  `rename_chain` / `per_file_count` parameters in `*-USN-*` rules.
* **Per-file, not per-run.** Run-level thresholds scale with the number of
  files wiped, so the portable per-file patterns were carried into the
  database.
* **Shutdown awareness.** SDelete's final FILE_DELETE is written only at a
  clean shutdown; its file-ID name in `$Extend\$Deleted` (MFT record 29)
  survives a hard one. Hence no rule requires FILE_DELETE, and `SDEL-MFT-001`
  exists.
* **$MFT residue** (Eraser and BCWipe 1601 timestamps, BleachBit 4's
  `$ATTRIBUTE_LIST`, CCleaner's Z names) → the `*-MFT-*` rules.
* **$LogFile** keeps the original names for every tool except BCWipe, which
  floods the log via `LOGFILEWIPER` → `*-LOG-*` rules, and $LogFile as a
  fallback when $UsnJrnl is gone.
* **Amcache** recorded only Eraser in the short lab runs → Amcache is only an
  alternative to Prefetch, never required.
* **Prefetch caveats.** Installer names leak the label in the lab, and
  harness/OS executables (e.g. `VSSVC.EXE`) were excluded as spurious cues; the
  `*-PF-*` rules match only the wipers' own executables.

**Caveat.** Perfect scores describe a clean lab (one build per tool, one
Windows build, one corpus, no background users); they show the signatures are
internally consistent, not field accuracy. WiperTrace's own result on the same
72 runs (`evaluate_cases.py`) is 72/72 correct with all artifacts, and 66/72
with $UsnJrnl dropped (the six BleachBit 4 runs become ambiguous with
BleachBit 6).

---

## 8. Current limitations

* Events are held in memory. Very large `$J` exports (millions of rows) would
  benefit from an SQLite- or dataframe-backed event store; the `EvalContext`
  interface isolates this change.
* `$LogFile` column defaults match LogFileParser output (`lf_RedoOperation`,
  `lf_MFTReference`, …); other parsers need a column mapping.
* BleachBit 4.x and 6.x cannot be separated from Prefetch executable names alone.
* CCleaner is only attributable when secure deletion was on; its execution
  alone (`CCL-PF-001`) does not show a wipe.
* On real system volumes, some BleachBit 6 and Eraser journal/$MFT rules also
  match routine Windows activity, so these tools can appear as "also
  consistent" without having run.
* `BCW-LOG-001` was measured with the approximate $LogFile conversion in
  `scripts/harness_to_case.py` and is provisional.
* Full-disk offline wipers (e.g. DBAN) leave no live-OS artifacts and are out of
  scope; tools that corrupt NTFS metadata files can defeat journal-based rules.
