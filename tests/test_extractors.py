"""Extractors on small hand-written CSVs: column resolution, derived fields, ordering."""

import csv
from pathlib import Path

import pytest

from wipertrace import ARTIFACTS
from wipertrace.config import COLUMNS, load_column_overrides
from wipertrace.extractors import REGISTRY, ExtractorError
from wipertrace.extractors.amcache import AmcacheExtractor
from wipertrace.extractors.logfile import LogFileExtractor
from wipertrace.extractors.mft import MftExtractor
from wipertrace.extractors.prefetch import PrefetchExtractor
from wipertrace.extractors.usnjrnl import UsnJrnlExtractor


def write_csv(path: Path, header, rows, encoding="utf-8") -> Path:
    with open(path, "w", newline="", encoding=encoding) as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return path


def extract(cls, path, columns=None):
    return cls((columns or COLUMNS)[cls.artifact]).extract([path])


def test_registry_covers_every_artifact():
    assert set(REGISTRY) == set(ARTIFACTS)
    assert all(REGISTRY[a].artifact == a for a in ARTIFACTS)


# --------------------------------------------------------------------------- #
def test_usnjrnl_parses_and_orders_by_usn(tmp_path):
    p = write_csv(tmp_path / "j.csv",
                  ["Name", "EntryNumber", "SequenceNumber", "ParentEntryNumber", "UpdateSequenceNumber",
                   "UpdateTimestamp", "UpdateReasons", "FileAttributes"],
                  [["b.txt", "10", "2", "5", "200", "2026-10-14 09:00:01.0000000", "RenameNewName|Close", "Archive"],
                   ["dir", "11", "1", "5", "100", "2026-10-14 09:00:00.0000000", "FileCreate", "Directory"]])
    evs = extract(UsnJrnlExtractor, p)
    assert [e.name for e in evs] == ["dir", "b.txt"]        # sorted by USN, not row
    first, second = evs
    assert first.attrs["is_directory"] is True and second.attrs["is_directory"] is False
    assert second.ops == {"RENAME_NEW_NAME", "CLOSE"}
    assert (second.file_ref, second.seq, second.parent_ref) == (10, 2, 5)
    assert second.origin.row == 1 and second.order == 200


def test_usnjrnl_falls_back_to_row_order_without_usn(tmp_path):
    p = write_csv(tmp_path / "j.csv", ["Name", "UpdateReasons"], [["a", "FileCreate"], ["b", "FileDelete"]])
    evs = extract(UsnJrnlExtractor, p)
    assert [e.order for e in evs] == [1, 2]
    assert evs[0].timestamp is None and evs[0].file_ref is None


def test_missing_required_column_raises_with_hint(tmp_path):
    p = write_csv(tmp_path / "j.csv", ["Name", "Whatever"], [["a", "x"]])
    with pytest.raises(ExtractorError) as exc:
        extract(UsnJrnlExtractor, p)
    assert "reasons" in str(exc.value) and "--columns" in str(exc.value)


def test_headers_are_case_insensitive_and_bom_tolerated(tmp_path):
    p = write_csv(tmp_path / "j.csv", ["NAME", "updatereasons"], [["a", "FileCreate"]], encoding="utf-8-sig")
    (e,) = extract(UsnJrnlExtractor, p)
    assert e.name == "a" and e.ops == {"FILE_CREATE"}


def test_empty_and_header_only_files_yield_nothing(tmp_path):
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    header_only = write_csv(tmp_path / "h.csv", ["Name", "UpdateReasons"], [])
    assert extract(UsnJrnlExtractor, empty) == []
    assert extract(UsnJrnlExtractor, header_only) == []


def test_blank_cells_read_as_none(tmp_path):
    p = write_csv(tmp_path / "j.csv", ["Name", "UpdateReasons", "EntryNumber"], [["a", "", ""]])
    (e,) = extract(UsnJrnlExtractor, p)
    assert e.ops == frozenset() and e.file_ref is None


def test_multiple_files_are_merged_and_sorted(tmp_path):
    hdr = ["Name", "UpdateReasons", "UpdateSequenceNumber"]
    a = write_csv(tmp_path / "a.csv", hdr, [["late", "Close", "900"]])
    b = write_csv(tmp_path / "b.csv", hdr, [["early", "Close", "100"]])
    evs = UsnJrnlExtractor(COLUMNS["usnjrnl"]).extract([a, b])
    assert [e.name for e in evs] == ["early", "late"]
    assert {Path(e.origin.path).name for e in evs} == {"a.csv", "b.csv"}


# --------------------------------------------------------------------------- #
MFT_HDR = ["EntryNumber", "SequenceNumber", "InUse", "ParentPath", "FileName", "FileSize", "IsDirectory",
           "Created0x10", "LastModified0x10", "LastRecordChange0x10", "LastAccess0x10",
           "Created0x30", "LastModified0x30", "LastRecordChange0x30", "LastAccess0x30"]
REAL = "2026-10-14 09:00:00.0000000"
OLD = "1601-01-01 00:00:00.0000000"


@pytest.mark.parametrize(
    "si,fn,flags",
    [
        (OLD, OLD, dict(all_si_ts_1601=True, all_fn_ts_1601=True, all_ts_1601=True, any_ts_1601=True)),
        (OLD, REAL, dict(all_si_ts_1601=True, all_fn_ts_1601=False, all_ts_1601=False, any_ts_1601=True)),
        (REAL, REAL, dict(all_si_ts_1601=False, all_fn_ts_1601=False, all_ts_1601=False, any_ts_1601=False)),
        ("", "", dict(all_si_ts_1601=False, all_fn_ts_1601=False, all_ts_1601=False, any_ts_1601=False)),
    ],
)
def test_mft_1601_flags(tmp_path, si, fn, flags):
    p = write_csv(tmp_path / "m.csv", MFT_HDR, [["42", "3", "False", ".\\x", "f.txt", "0x200", "False"]
                                                + [si] * 4 + [fn] * 4])
    (e,) = extract(MftExtractor, p)
    for k, val in flags.items():
        assert e.attrs[k] is val, k
    assert e.ops == {"MFT_RECORD"}
    assert (e.file_ref, e.seq, e.attrs["size"], e.attrs["in_use"]) == (42, 3, 512, False)
    assert e.attrs["parent_path"] == ".\\x"


def test_mft_requires_name_and_entry(tmp_path):
    p = write_csv(tmp_path / "m.csv", ["FileName"], [["a"]])
    with pytest.raises(ExtractorError):
        extract(MftExtractor, p)


# --------------------------------------------------------------------------- #
def test_logfile_canonicalises_and_orders_by_lsn(tmp_path):
    p = write_csv(tmp_path / "LogFile.csv", ["lf_LSN", "lf_MFTReference", "lf_RedoOperation", "lf_UndoOperation",
                                             "lf_FileName"],
                  [["0x20", "7", "DeleteAttribute", "CreateAttribute", "b"],
                   ["16", "7", "CreateAttribute", "DeleteAttribute", "a"],
                   ["", "8", "", "Noop", ""]])
    evs = extract(LogFileExtractor, p)
    assert [e.attrs["lsn"] for e in evs] == [None, 16, 32]   # row-order fallback (3) < 16
    no_lsn, create, delete = evs
    assert create.ops == {"CREATE_ATTRIBUTE"} and create.attrs["undo_op"] == "DELETE_ATTRIBUTE"
    assert no_lsn.ops == frozenset() and no_lsn.order == 3
    assert delete.file_ref == 7


# --------------------------------------------------------------------------- #
PF_HDR = ["SourceFilename", "ExecutableName", "Hash", "RunCount", "LastRun", "PreviousRun0", "PreviousRun1"]


def test_prefetch_one_event_per_run(tmp_path):
    p = write_csv(tmp_path / "pf.csv", PF_HDR,
                  [["C:\\pf\\X.pf", "sdelete64.exe", "ABC", "2", "2026-10-14 09:00:10", "2026-10-13 09:00:00", ""]])
    evs = extract(PrefetchExtractor, p)
    assert [e.attrs["run_index"] for e in evs] == [0, 1]
    assert all(e.name == "SDELETE64.EXE" and e.ops == {"EXECUTION"} for e in evs)
    assert evs[0].attrs["run_count"] == 2 and evs[0].attrs["pf_file"] == "C:\\pf\\X.pf"


def test_prefetch_without_times_still_yields_event(tmp_path):
    p = write_csv(tmp_path / "pf.csv", PF_HDR, [["", "CIPHER.EXE", "", "", "", "", ""]])
    (e,) = extract(PrefetchExtractor, p)
    assert e.timestamp is None and e.name == "CIPHER.EXE" and "run_index" not in e.attrs


# --------------------------------------------------------------------------- #
def test_amcache_name_from_path_or_name_column(tmp_path):
    p = write_csv(tmp_path / "am.csv", ["FullPath", "Name", "SHA1", "FileKeyLastWriteTimestamp"],
                  [["c:\\program files\\eraser\\eraser.exe", "ignored", "abc", REAL],
                   ["", "BCWipe.exe", "", ""],
                   ["", "", "", ""]])
    evs = extract(AmcacheExtractor, p)
    assert [e.name for e in evs] == ["ERASER.EXE", "BCWIPE.EXE"]
    assert evs[0].ops == {"PRESENT"} and evs[0].attrs["sha1"] == "abc"
    assert evs[0].timestamp is not None and evs[1].timestamp is None


# --------------------------------------------------------------------------- #
def test_column_override_maps_custom_header(tmp_path):
    cfg = tmp_path / "cols.yaml"
    cfg.write_text("usnjrnl:\n  reasons: WhyChanged\n", encoding="utf-8")
    cols = load_column_overrides(cfg)
    p = write_csv(tmp_path / "j.csv", ["Name", "WhyChanged"], [["a", "FileDelete"]])
    (e,) = extract(UsnJrnlExtractor, p, cols)
    assert e.ops == {"FILE_DELETE"}
