# WiperTrace

WiperTrace answers a second-order forensic question: **not "what was deleted?"
but "which wiping tool did the deleting, and when?"**

Secure-deletion tools leave no recoverable content, but each one destroys
files in its own way, and NTFS and Windows record both the destruction and the
program that ran. WiperTrace reads those records from a disk image and reports
which tool was used, with a confidence score and the exact evidence rows behind
every conclusion.

**Docs:** [User Manual](docs/USER_MANUAL.md) (install, run, customise, test) ·
[Architecture](docs/ARCHITECTURE.md) (design, signatures, ML development)

## What it does

* Extracts NTFS and Windows artifacts from a raw or E01 disk image, read-only,
  with SHA-256 hashes.
* Matches them against a signature database of per-tool wiping behaviour.
* Reports a conclusion (`attributed`, `ambiguous`, `no_wiper_indicated` or
  `insufficient_artifacts`), a ranked score per tool, the evidence for every
  matched rule, and the limitations that apply. Output is Markdown and JSON.

Supported tools (signature DB 0.2.0):

| Tool | Version | Distinctive trace |
|---|---|---|
| Sysinternals SDelete | 2.05 | 26 letter renames per file (AAAA.AAA … ZZZZ.ZZZ) |
| cipher.exe /w | Windows built-in | EFSTMPWP free-space fill folder |
| BleachBit | 6.x, 4.x | One same-length random rename (6.x); ~226-char then 1-char rename (4.x) |
| Eraser | 6.2 | 7 random renames, timestamps set to 1601 |
| CCleaner (secure deletion) | 6.x | One rename to an all-Z name (`ZZZZZZ.ZZZ`) |
| Jetico BCWipe | 7.60 | Random lower-case rename, stream wipe, $LogFile flood |

New tools can be added as YAML rules without writing Python.

## How it works

| Evidence | Lives on | Proves |
|---|---|---|
| $UsnJrnl:$J, $MFT, $LogFile | The volume the wiped files were on | *How* the files were destroyed (rename and overwrite patterns) |
| Prefetch, Amcache | The Windows (system) volume | *Which program ran*, and when |

1. **`collect`** opens the image, copies out the artifacts and parses them to
   CSV with Eric Zimmerman's tools.
2. **`analyze`** turns the CSVs into normalised events and evaluates each
   tool's signature rules: journal patterns (`-USN-`, `-LOG-`), $MFT residue
   (`-MFT-`), execution evidence (`-PF-`) and their correlation in time
   (`-COR-`).
3. Each tool gets a **support** (weighted share of its testable rules that
   matched), **coverage** (share of its rules the available artifacts allow
   testing) and **confidence** (support × √coverage). Missing artifacts lower
   coverage instead of counting as negative evidence.

```powershell
python -m wipertrace collect image.E01 --out case --mftecmd MFTECmd.exe --pecmd PECmd.exe --amcacheparser AmcacheParser.exe
python -m wipertrace analyze case --out report
```

## What it uses

| Component | Used for |
|---|---|
| Python 3.10+, PyYAML | WiperTrace itself and its signature database |
| pytsk3, libewf-python | Reading raw and E01 images (`collect`) |
| MFTECmd, PECmd, AmcacheParser (+ .NET 10) | Parsing $MFT/$J, Prefetch, Amcache |
| LogFileParser (optional) | Parsing $LogFile |
| pytest | Test suite |
| pandas, scikit-learn, regipy (notebook only) | Deriving the signatures (below) |

Windows 10/11 is the recommended platform.

## How the signatures were built

The rules come from a labelled lab dataset: **72 VM runs** (`raw data/`) of
the 7 tools and 2 controls, clean and hard shutdown, 40 target files each.
`archive/WiperTrace_Analysis.ipynb` parses those runs and trains interpretable
models (decision trees, random forests), evaluated leave-one-configuration-out:

* Per wiped file, $UsnJrnl features identify the tool with macro-F1 1.00.
  Per run: journal 1.00, Prefetch alone 0.87, $LogFile alone 0.985.
* The decision-tree splits (rename count, overwrites, name shape) and the
  $MFT / $LogFile findings (1601 timestamps, `$Extend\$Deleted`, BCWipe's log
  flood) were written as explicit YAML rules.

The ML is used during development only; WiperTrace ships transparent rules so
every verdict can be explained. Run on the same 72 cases, WiperTrace
attributes all 72 correctly (66/72 with $UsnJrnl removed). See
[Architecture §7](docs/ARCHITECTURE.md#7-development-from-lab-data-to-signatures-machine-learning).

## Limitations

* Attribution is at tool level: overwrite settings are indistinguishable in metadata.
* Full-disk offline wipers (e.g. DBAN) and tools that corrupt NTFS metadata are out of scope.
* Journals roll over; late acquisition loses evidence.
* On busy system volumes some BleachBit 6 and Eraser rules match routine
  Windows activity; weigh any tool whose execution rule (`-PF-`) did not match.
* CCleaner execution alone (`CCL-PF-001`) shows it ran, not that it wiped.
* Signatures come from one build per tool in a lab; real-world accuracy is not
  yet measured.
