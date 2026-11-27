# WiperTrace User Manual

Sections 1 and 2 are enough to install WiperTrace and analyse a disk image.
The later sections cover the same steps in detail, customisation, testing and
troubleshooting. For what the tool is, see the [README](../README.md); for how
it works internally, see [ARCHITECTURE.md](ARCHITECTURE.md).

All commands are **PowerShell**, run from the repository root (the
`dfwipertracer` folder that contains `pyproject.toml`).

**Contents**

1. [Quick installation](#1-quick-installation)
2. [Quick run](#2-quick-run)
3. [Detailed installation](#3-detailed-installation)
4. [Detailed run](#4-detailed-run)
5. [Evidence and tool customisation](#5-evidence-and-tool-customisation)
6. [Testing](#6-testing)
7. [Command reference](#7-command-reference)
8. [Troubleshooting](#8-troubleshooting)

---

## 1. Quick installation

Needs Windows 10/11 and Python 3.10+.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev,image]"
winget install Microsoft.DotNet.Runtime.10
```

Then get the three Eric Zimmerman tools. Download `Get-ZimmermanTools.zip` from
<https://ericzimmerman.github.io/>, unzip it, and in that folder run:

```powershell
Unblock-File .\Get-ZimmermanTools.ps1
powershell -ExecutionPolicy Bypass -File .\Get-ZimmermanTools.ps1 -Dest C:\Tools\ezt
```

`MFTECmd.exe`, `PECmd.exe` and `AmcacheParser.exe` end up in
`C:\Tools\ezt\net`. Open a new terminal (for .NET), activate the venv again,
and check:

```powershell
python -m wipertrace demo sdelete --out demo_case
python -m wipertrace analyze demo_case --out demo_report
```

The output should start with `ATTRIBUTED: Attributed to Sysinternals SDelete`.
If anything fails, see [section 3](#3-detailed-installation).

---

## 2. Quick run

Set three paths, then run the block in one terminal:

| Variable | Set it to |
|---|---|
| `$ez` | Folder containing `MFTECmd.exe`, `PECmd.exe`, `AmcacheParser.exe` |
| `$work` | Output folder for this case (created if missing) |
| `$image` | The disk image to analyse (`.E01`, `.dd`, `.raw`, `.img`) |

```powershell
# Step 0: set paths
.\.venv\Scripts\Activate.ps1
$ez    = "C:\Tools\ezt\net"
$work  = "C:\Cases\ccleaner"
$image = "$env:USERPROFILE\Downloads\CCleaner-evidence.E01"
New-Item -ItemType Directory -Force $work | Out-Null
Test-Path "$ez\MFTECmd.exe", "$ez\PECmd.exe", "$ez\AmcacheParser.exe"   # True True True

# Step 1: extract and parse the artifacts
python -m wipertrace collect $image --out "$work\sys" `
    --mftecmd "$ez\MFTECmd.exe" --pecmd "$ez\PECmd.exe" --amcacheparser "$ez\AmcacheParser.exe"
# If it warns that Prefetch/Amcache are missing: re-run with --volume 1 into "$work\sys_v1"

# Step 2: analyse
python -m wipertrace analyze "$work\sys" --out "$work\report"

# Read the report
notepad "$work\report\wipertrace_report.md"
```

When reading the result:

1. Check the `artifacts:` line printed at the end. `usnjrnl`, `mft` and
   `prefetch` should be `present`.
2. Look at the conclusion (`ATTRIBUTED`, `AMBIGUOUS`, `NO_WIPER_INDICATED` or
   `INSUFFICIENT_ARTIFACTS`) and which rules matched. The strongest result is
   the tool's journal rule (`-USN-`), execution rule (`-PF-`) and correlation
   rule (`-COR-`) all matching, e.g. `CCL-USN-001`, `CCL-PF-001`,
   `CCL-COR-001` for CCleaner.

[Section 4.6](#46-reading-the-report) explains the report in full.

---

## 3. Detailed installation

### 3.1 Requirements

| Item | Why |
|---|---|
| Windows 10 or 11 | PECmd can only decompress Windows 10/11 Prefetch on Windows. |
| Python 3.10+ | WiperTrace is a Python package (only dependency: PyYAML). |
| `pytsk3`, `libewf-python` (the `image` extra) | Read raw/E01 images in `collect`. |
| .NET 10 runtime | Needed by the EZ tools. |
| MFTECmd, PECmd, AmcacheParser | Parse $MFT, $J, Prefetch, Amcache into CSV. |
| [LogFileParser](https://github.com/jschicht/LogFileParser) (optional) | Parses $LogFile; raises coverage. |
| [FTK Imager](https://www.exterro.com/ftk-product-downloads/ftk-imager) (optional) | Makes E01 images. |

### 3.2 Python environment

```powershell
py -m venv .venv                          # `py`, because `python` may open the Microsoft Store
.\.venv\Scripts\Activate.ps1              # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
python -m pip install --upgrade pip
python -m pip install -e ".[dev,image]"   # WiperTrace + pytest + image readers
```

Activate the venv again in every new terminal. To uninstall, delete `.venv`
and `wipertrace.egg-info`.

This manual writes `python -m pip`, `python -m wipertrace` and
`python -m pytest` because Smart App Control can block the `.exe` launchers pip
installs. If `wipertrace …` works on your PC, the arguments are the same.

### 3.3 .NET 10 and the EZ tools

1. `winget install Microsoft.DotNet.Runtime.10`, or download the x64 ".NET
   Runtime 10" from <https://dotnet.microsoft.com/download/dotnet/10.0>. Open a
   new terminal afterwards.
2. Run `Get-ZimmermanTools.ps1` as in [section 1](#1-quick-installation). It
   downloads every EZ tool; WiperTrace uses three.
3. Find where they landed; that folder is `$ez`:

   ```powershell
   Get-ChildItem C:\Tools\ezt -Recurse -Filter MFTECmd.exe | Select-Object FullName
   ```

4. Check one runs:

   ```powershell
   & "C:\Tools\ezt\net\MFTECmd.exe" --version
   ```

   | Result | Meaning |
   |---|---|
   | A version number | Ready. |
   | `You must install or update .NET … version '10.0.0'` | Repeat step 1, then open a new terminal. |
   | `An Application Control policy has blocked this file` | Use the `.dll` builds: pass `"$ez\MFTECmd.dll"` etc.; WiperTrace runs them through `dotnet`. |

### 3.4 Linux / macOS

```bash
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -e ".[dev,image]"   # image extra needs a C compiler and zlib headers
```

`demo`, `analyze`, `rules` and the tests work the same. Pass the EZ tools'
`.dll` builds to `collect`. PECmd cannot decompress Windows 10/11 Prefetch off
Windows, so either parse Prefetch on Windows and copy the CSV across, or accept
lower coverage.

---

## 4. Detailed run

```
 evidence disk ──(4.2 acquire)──► image.E01 ──(4.3 collect)──► case folder of CSVs
                                                                   │ (4.4 optional $LogFile CSV)
                                                                   ▼
                                        wipertrace_report.md/.json ◄──(4.5 analyze)
```

### 4.1 Which disk holds which evidence

| Evidence | Lives on | Proves |
|---|---|---|
| $UsnJrnl:$J, $MFT, $LogFile | The volume the wiped files were on | *How* the files were destroyed |
| Prefetch, Amcache | The Windows (system) volume, usually C: | *Which program ran*, and when |

* Wiped files on C: → one image (the system disk).
* Wiped files on another disk (D:, USB, second virtual disk) → image **both**
  that disk and the system disk.

Not sure? Image the system disk, run `collect`, and look at the wiper's
Prefetch entry: PECmd's `FilesLoaded` column lists the files the tool touched.

### 4.2 Acquire an image

Skip this if you already have an `.E01` or raw image. Image with the machine
**off**, and never run imaging tools inside the machine under investigation.

| Source | How |
|---|---|
| VMware VM | Power off (not suspend). In *VM → Settings → Hard Disk → Disk file*, note the **current** disk (e.g. `…-000002.vmdk` if there are snapshots; the base `.vmdk` misses everything after the first snapshot). Merge the chain: `& "C:\Program Files\VMware\VMware Workstation\vmware-vdiskmanager.exe" -r "<disk file>" -t 0 "$work\sys.vmdk"`, then image the `.vmdk` with FTK Imager. |
| VirtualBox VM | Power off. `& "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe" clonemedium disk "<current .vdi or UUID>" "$work\sys.raw" --format RAW`; the `.raw` goes straight to `collect`. |
| Physical drive / USB | Through a write blocker, FTK Imager *Source: Physical Drive*. |

**FTK Imager:** *File → Create Disk Image* → select source → *Add… → E01* →
put the ground truth (tool, command, UTC time) in **Notes** → **Image Fragment
Size = 0** → tick **Verify images** → **Start**. Keep the `.E01.txt` hash log.

`collect` reads `.E01`, `.dd`, `.raw` and `.img`. VMDK, VDI and VHD files must
be converted first.

### 4.3 Extract and parse (`collect`)

Use a **new, empty** `--out` folder per image:

```powershell
python -m wipertrace collect $image --out "$work\sys" `
    --mftecmd "$ez\MFTECmd.exe" --pecmd "$ez\PECmd.exe" --amcacheparser "$ez\AmcacheParser.exe"
```

`collect` opens the image read-only, copies the artifacts to `<out>\raw\`,
records their SHA-256 in `<out>\acquisition_manifest.json`, and runs the EZ
tools:

```
sys\
├── raw\  $MFT  $J  $LogFile  Prefetch\*.pf  Amcache\Amcache.hve(.LOG1/.LOG2)
├── acquisition_manifest.json
├── mftecmd_$MFT_Output.csv
├── mftecmd_$J_Output.csv
├── pecmd_PECmd_Output.csv
└── amcache_*FileEntries.csv  (+ other AmcacheParser tables)
```

**Warnings:**

| Warning | System disk | Data-only disk |
|---|---|---|
| `not found in image: …Amcache.hve` | Wrong volume | Expected |
| `Prefetch folder not found on NTFS volume N` | Wrong volume, or Prefetch disabled | Expected |
| `not found in image: /$Extend/$UsnJrnl:$J` | Journal disabled/deleted; strongest rules lost | Same |

**Choosing the volume.** `collect` reads the first NTFS volume
(`--volume 0`), which on many Windows installs is the Recovery partition. If
Prefetch/Amcache are missing on a system disk, re-run with `--volume 1`,
`--volume 2`, … into a fresh folder (the warning lists the volume numbers):

```powershell
python -m wipertrace collect $image --out "$work\sys_v1" --volume 1 `
    --mftecmd "$ez\MFTECmd.exe" --pecmd "$ez\PECmd.exe" --amcacheparser "$ez\AmcacheParser.exe"
```

A **data disk** needs only MFTECmd:

```powershell
python -m wipertrace collect "$work\data.E01" --out "$work\data" --mftecmd "$ez\MFTECmd.exe"
```

### 4.4 Parse $LogFile (optional)

No EZ tool parses $LogFile, so `collect` only extracts it to
`<out>\raw\$LogFile`. Without it the `-LOG-` rules show as *n/a* and coverage
drops (SDelete's maximum confidence ≈ 0.80 instead of 1.00), but attribution
still works.

Run LogFileParser on `<out>\raw\$LogFile` and copy **only its main CSV**
(columns `lf_LSN`, `lf_RedoOperation`, `lf_FileName` …) into the case folder as
`logfile.csv`. Any CSV with `logfile` in its name is picked up, so leave its
other CSVs out. For other parsers, see [5.3](#53-different-csv-column-names).

### 4.5 Analyse

**One case folder** (wiped files on the system disk):

```powershell
python -m wipertrace analyze "$work\sys" --out "$work\report"
```

**Two images** (wiped files on a data disk): analyse the data-disk folder and
add the system disk's execution evidence:

```powershell
python -m wipertrace analyze "$work\data" `
    --prefetch "$work\sys\pecmd_PECmd_Output.csv" `
    --amcache  (Get-ChildItem "$work\sys\*FileEntries*.csv") `
    --out "$work\report"
```

### 4.6 Reading the report

`analyze` prints a summary and writes `wipertrace_report.md` and
`wipertrace_report.json` (same content).

**Artifact line first:**

```
artifacts: usnjrnl=present, mft=present, logfile=missing, prefetch=present, amcache=empty
```

| State | Meaning |
|---|---|
| `present` | Parsed and contains records |
| `missing` | No CSV found or given; its rules are *n/a* |
| `empty` | CSV found but no usable rows (header only, wrong file, rolled over) |
| `error` | CSV could not be parsed (e.g. missing columns) |

**Conclusion:**

| Conclusion | Meaning |
|---|---|
| `attributed` | One tool fits clearly best; other tools above the detection threshold are listed as *also consistent* |
| `ambiguous` | Two or more tools fit equally well (all named) |
| `no_wiper_indicated` | No tool's signature matched enough |
| `insufficient_artifacts` | No usable artifact at all |

**Scores per tool:**

* **Support**: share of the tool's *evaluable* rules (by weight) that matched.
* **Coverage**: share of the tool's rules the available artifacts allow testing.
* **Confidence**: support × √coverage (≥ 0.75 high, ≥ 0.5 medium).

**Rule results** list every rule as MATCH / – / n/a with evidence rows
(`file.csv:row`) you can open in Timeline Explorer. The rule ID shows the
evidence type:

| ID part | Evidence |
|---|---|
| `-USN-` | $UsnJrnl pattern |
| `-LOG-` | $LogFile pattern |
| `-MFT-` | $MFT residue |
| `-PF-` | Execution (Prefetch or Amcache) |
| `-COR-` | Execution and journal pattern within 15 min of each other |

The report ends with the **limitations** that apply and an **input manifest**
(SHA-256 of every CSV analysed).

**How much to trust it:**

* **Strongest:** `-USN-`, `-PF-` and `-COR-` rules of the same tool all match.
* **Caution:** an *also consistent* tool whose `-PF-` rule did not match. On
  busy system volumes, routine Windows activity can satisfy some BleachBit 6
  and Eraser journal/$MFT rules.
* **CCleaner:** if only `CCL-PF-001` matches, CCleaner ran, but that does not
  show it securely deleted anything.
* **Unexpected `no_wiper_indicated`:** check you analysed the journals of the
  volume the files were on, and that any `--since/--until` window covers the wipe.

---

## 5. Evidence and tool customisation

### 5.1 Supplying your own CSVs

Use this when `collect` cannot read the image, or the artifacts were already
exported (FTK Imager *Export Files*, KAPE). Export `$MFT`, `$LogFile`,
`$Extend\$UsnJrnl:$J`, `Windows\Prefetch\*.pf` and
`Windows\appcompat\Programs\Amcache.hve` (+ `.LOG1`, `.LOG2`), then parse them
into one folder:

```powershell
$raw = "$work\export"; $out = "$work\manual"
& "$ez\MFTECmd.exe" -f "$raw\`$MFT" --csv $out --csvf mft.csv
& "$ez\MFTECmd.exe" -f "$raw\`$J" -m "$raw\`$MFT" --csv $out --csvf usnjrnl.csv
& "$ez\PECmd.exe" -d "$raw\Prefetch" --csv $out --csvf prefetch.csv
& "$ez\AmcacheParser.exe" -f "$raw\Amcache.hve" -i --csv $out --csvf amcache.csv
python -m wipertrace analyze $out --out "$work\report"
```

(The backtick in `` `$MFT `` stops PowerShell reading `$MFT` as a variable.)

`analyze` finds CSVs in a case folder by name (case-insensitive):

| Artifact | Recognised names |
|---|---|
| $UsnJrnl:$J | `*$J_Output*.csv`, `*usnjrnl*.csv`, `usn*.csv` |
| $MFT | `*$MFT_Output*.csv`, `mft.csv` |
| $LogFile | `*logfile*.csv` |
| Prefetch | `*PECmd_Output.csv`, `prefetch.csv` (`*_Timeline.csv` skipped) |
| Amcache | `*FileEntries*.csv`, `amcache.csv` |

Other names, or CSVs in different places: pass them explicitly. Each
`--<artifact>` option takes one or more files, replaces discovery for that
artifact only, and works without a case folder:

```powershell
python -m wipertrace analyze --usnjrnl X:\a\usn.csv --mft X:\a\mft.csv --prefetch Y:\b\pf.csv --out "$work\report"
```

### 5.2 EZ tools as `.dll`

`collect` accepts `.exe` or `.dll` for `--mftecmd`, `--pecmd` and
`--amcacheparser`. A `.dll` is run through `dotnet` (needed on Linux/macOS, or
when Application Control blocks the `.exe`). Leaving a tool out skips that
parser; its artifact is still extracted to `raw\`.

### 5.3 Different CSV column names

If a parser names columns differently, write a YAML file and pass
`--columns cols.yaml`. Your names are tried before the defaults:

```yaml
logfile:
  redo_op: RedoOperation
  file_ref: TargetMftRef
  name: FileName
```

The logical column names per artifact are in `wipertrace/config.py`
(`COLUMNS`).

### 5.4 Narrowing the analysis

| Option | Purpose |
|---|---|
| `--since "2026-10-14 08:00:00"` / `--until …` | Only events in this **UTC** window (cuts noise on busy disks; events without a timestamp are kept) |
| `--drop logfile` | Ignore an artifact class (ablation / robustness tests); repeatable |
| `--format json` | Write only the JSON report (default `json,md`) |
| `--quiet` | No console summary |

### 5.5 Adding or tuning a signature

Rules live in `wipertrace/signatures/default.yaml`. A new tool usually needs
no Python: declare it under `tools:` and combine the four matcher kinds
(`rename_chain`, `per_file_count`, `match`, `correlate`):

```yaml
- id: NEW-USN-001
  tool: newtool
  description: Three renames to 8-char hex names
  requires: [usnjrnl]           # "prefetch|amcache" means either one
  weight: 4
  calibrated: false             # provisional threshold
  kind: rename_chain
  params: {min_renames: 3, max_renames: 3, name_regex: '^[0-9A-F]{8}$'}
```

Validate and list with `python -m wipertrace rules --signatures my.yaml`, and
use it with `analyze --signatures my.yaml`. Each kind's parameters are
documented in `wipertrace/engine/matchers.py`; see also
[ARCHITECTURE.md §4.2](ARCHITECTURE.md#42-rule-signature-database-entry).

---

## 6. Testing

### 6.1 Unit and attribution tests

```powershell
python -m pytest
```

Generates a synthetic case for every tool and control, checks attribution
under clean and hard shutdown, and runs ablations (journal lost, Prefetch only,
no artifacts).

### 6.2 Synthetic demo cases

```powershell
python -m wipertrace demo bcwipe --out demo_case --hard-shutdown
python -m wipertrace analyze demo_case --out demo_report
```

Scenarios: `sdelete`, `cipher`, `bleachbit6`, `bleachbit4`, `eraser`,
`ccleaner`, `bcwipe`, and the controls `explorer_delete` and `rename_churn`
(expected: `no_wiper_indicated`).

### 6.3 Accuracy on the lab dataset

`raw data/` holds the 72 VM harness runs (7 tools + 2 controls, clean and hard
shutdown, 3 repeats). Convert them to case folders and score WiperTrace on all
of them:

```powershell
python -m pip install dissect.util                      # Prefetch decompression
python scripts\harness_to_case.py "raw data" cases --all
python scripts\evaluate_cases.py cases                  # expected: 72/72
python scripts\evaluate_cases.py cases --drop usnjrnl   # journal lost: 66/72
```

`harness_to_case.py` approximates LogFileParser's output, so treat `-LOG-`
results from these cases as indicative.

### 6.4 Making your own test cases

Run wipers only in a **disposable VM**: they destroy data, and running them on
your own PC fills its Prefetch and journals with test noise.

1. Snapshot a clean Windows VM and restore it before each run (one tool per
   case). Check Prefetch is on: `EnablePrefetcher` = 3 under
   `HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters`.
2. Record ground truth: tool, version, command, UTC start/end
   (`(Get-Date).ToUniversalTime()`).
3. Run the wiper on test files (> 1 KB so they are not MFT-resident), e.g.
   `C:\Tools\SDelete\sdelete64.exe -accepteula -p 1 C:\WipeTest\secret.txt`.
4. Wait at least a minute (Prefetch is written ~10 s after launch), then shut
   down (clean case) or power off (hard-shutdown case), and continue at
   [4.2](#42-acquire-an-image).

To automate this inside the VM, `archive/dataset-scripts/` has elevated
PowerShell scripts: `Install-EZTools.ps1` and `Install-Wipers.ps1` set the VM
up, and `Generate-WiperDataset.ps1 -Scenario <tool> -ToolsDir C:\Tools\EZ`
plants a corpus, runs the wiper, parses the artifacts with the EZ tools and
writes a case folder with `ground_truth.json` that `analyze` and
`evaluate_cases.py` read directly.

---

## 7. Command reference

Global options: `--version`, `-v/--verbose` (full traceback on errors).

### `collect`: extract artifacts from an image

```
python -m wipertrace collect IMAGE --out DIR [--volume N] [--mftecmd PATH] [--pecmd PATH] [--amcacheparser PATH]
```

| Option | Default | Meaning |
|---|---|---|
| `IMAGE` | | `.E01`, `.dd`, `.raw` or `.img` |
| `--out` | required | New, empty case folder |
| `--volume` | 0 | Index of the NTFS volume to read |
| `--mftecmd`, `--pecmd`, `--amcacheparser` | | Path to the tool's `.exe` or `.dll`; a tool left out is not run |

### `analyze`: attribute wiping activity

```
python -m wipertrace analyze [CASE_DIR] [--usnjrnl CSV…] [--mft CSV…] [--logfile CSV…]
        [--prefetch CSV…] [--amcache CSV…] [--drop ARTIFACT] [--since T] [--until T]
        [--signatures YAML] [--columns YAML] [--out DIR] [--format json,md] [--quiet]
```

| Option | Default | Meaning |
|---|---|---|
| `CASE_DIR` | | Folder of parser CSVs (optional if every CSV is given explicitly) |
| `--usnjrnl` … `--amcache` | discovered | One or more CSVs for that artifact; repeatable |
| `--drop` | | Ignore an artifact class; repeatable |
| `--since`, `--until` | | UTC window, `YYYY-MM-DD HH:MM:SS` |
| `--signatures` | bundled | Signature database YAML |
| `--columns` | | CSV column-name overrides |
| `--out` | `wipertrace_out` | Report folder |
| `--format` | `json,md` | Report formats |
| `--quiet` | off | No console summary |

### `rules`: validate and list the signature database

```
python -m wipertrace rules [--signatures YAML]
```

### `demo`: write a synthetic case

```
python -m wipertrace demo SCENARIO --out DIR [--files N] [--hard-shutdown] [--seed N]
```

| Option | Default | Meaning |
|---|---|---|
| `SCENARIO` | | See [6.2](#62-synthetic-demo-cases) |
| `--out` | required | Folder to write the case to |
| `--files` | 10 | Number of wiped files |
| `--hard-shutdown` | off | Drop the records written at shutdown (power cut) |
| `--seed` | 1 | Random seed |

---

## 8. Troubleshooting

### Setup

| Symptom | Fix |
|---|---|
| `An Application Control policy has blocked this file` (`pip.exe`, `wipertrace.exe`, `pytest.exe`) | Use `python -m pip`, `python -m wipertrace`, `python -m pytest`. |
| `Python was not found; run without arguments to install from the Microsoft Store` | Create the venv with `py`, or install Python with *Add to PATH*. |
| `Activate.ps1 cannot be loaded because running scripts is disabled` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, then activate again. |
| `…\wipertrace does not appear to be a Python project` | You are in the inner `wipertrace` folder; `cd ..`. |
| `No module named wipertrace` / `wipertrace` not recognised | The venv is not active: `.\.venv\Scripts\Activate.ps1`. |
| `dotnet` not recognised / `You must install or update .NET … '10.0.0'` | Install .NET 10 ([3.3](#33-net-10-and-the-ez-tools)) and open a new terminal. |
| `pytsk3 is not installed` / `E01 support needs libewf-python` | `python -m pip install -e ".[image]"`. |

### `collect` and `analyze`

| Symptom | Fix |
|---|---|
| `Test-Path` prints `False` / `error: --mftecmd … does not exist` | `$ez` is wrong. Find the tools with `Get-ChildItem C:\Tools\ezt -Recurse -Filter MFTECmd.exe`. |
| `error: Case directory not found` | The `collect` before it failed; fix that first. |
| `No NTFS volume found in image` | Image is encrypted (BitLocker in the guest, or encrypted VM disks) or of the wrong disk. |
| Prefetch / Amcache not found | Wrong `--volume`, or a data-only disk (expected). See [4.3](#43-extract-and-parse-collect). |
| `vmware-vdiskmanager`: `A file was not found (0x4)` | The destination folder does not exist, or the source name is wrong. |
| Image shows files as before the test | You imaged a base `.vmdk`/`.vdi` of a VM with snapshots; merge the chain first ([4.2](#42-acquire-an-image)). |
| No wipe found, but Prefetch shows the wiper ran | You analysed the wrong volume's journals; use the volume the wiped files were on. |
| `amcache=empty` although `*FileEntries*.csv` has rows | AmcacheParser wrote blank `FullPath`/`Name` (seen with Windows 11 hives). Prefetch covers the same rule. |
| `not a recognised <artifact> CSV — missing columns` | Map the headers with `--columns` ([5.3](#53-different-csv-column-names)). |
