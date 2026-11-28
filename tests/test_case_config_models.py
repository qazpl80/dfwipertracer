"""Case discovery, column-override config, data models and the remaining util helpers."""

import hashlib
from datetime import datetime, timezone
from pathlib import Path

import pytest

from wipertrace import ARTIFACTS
from wipertrace.case import Case
from wipertrace.config import COLUMNS, load_column_overrides
from wipertrace.models import Event, Origin, RuleResult
from wipertrace.util import iso, parse_ts, sha256_file, to_bool, to_int


def touch(d: Path, name: str, text: str = "h\n") -> Path:
    p = d / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


# --------------------------------------------------------------------------- #
# Case


def test_discover_finds_ez_tool_names_recursively(tmp_path):
    touch(tmp_path, "20261105_MFTECmd_$J_Output.csv")
    touch(tmp_path, "sub/20261105_MFTECmd_$MFT_Output.csv")
    touch(tmp_path, "LogFile.csv")
    touch(tmp_path, "x_PECmd_Output.csv")
    touch(tmp_path, "x_PECmd_Output_Timeline.csv")
    touch(tmp_path, "amcache_UnassociatedFileEntries.csv")
    touch(tmp_path, "notes.txt")
    case = Case.discover(tmp_path)
    names = {a: [p.name for p in ps] for a, ps in case.inputs.items()}
    assert names["usnjrnl"] == ["20261105_MFTECmd_$J_Output.csv"]
    assert names["mft"] == ["20261105_MFTECmd_$MFT_Output.csv"]
    assert names["logfile"] == ["LogFile.csv"]
    assert names["prefetch"] == ["x_PECmd_Output.csv"]          # timeline skipped
    assert names["amcache"] == ["amcache_UnassociatedFileEntries.csv"]
    assert case.name == tmp_path.name


def test_discover_file_is_claimed_by_one_artifact_only(tmp_path):
    touch(tmp_path, "usn_logfile.csv")     # matches usnjrnl "usn*.csv" and logfile "*logfile*.csv"
    case = Case.discover(tmp_path)
    assert [p.name for p in case.inputs["usnjrnl"]] == ["usn_logfile.csv"]
    assert case.inputs["logfile"] == []


def test_discover_explicit_overrides_and_drop(tmp_path):
    touch(tmp_path, "LogFile.csv")
    touch(tmp_path, "mft.csv")
    other = touch(tmp_path / "elsewhere", "my_log.csv")
    case = Case.discover(tmp_path, explicit={"logfile": [other], "mft": []}, drop=["mft"])
    assert case.inputs["logfile"] == [other]
    assert case.inputs["mft"] == []
    assert set(case.inputs) == set(ARTIFACTS)


def test_discover_without_root(tmp_path):
    f = touch(tmp_path, "anything.csv")
    case = Case.discover(None, explicit={"prefetch": [f]})
    assert case.name == "ad-hoc" and case.inputs["prefetch"] == [f]
    assert case.describe()["root"] is None


def test_discover_missing_dir_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        Case.discover(tmp_path / "nope")


def test_manifest_hashes_inputs(tmp_path):
    p = touch(tmp_path, "LogFile.csv", "lf_RedoOperation\nNoop\n")
    (m,) = Case.discover(tmp_path).manifest()
    assert m["artifact"] == "logfile" and m["size"] == p.stat().st_size
    assert m["sha256"] == hashlib.sha256(p.read_bytes()).hexdigest()
    assert datetime.fromisoformat(m["mtime"]).tzinfo is not None


def test_describe_fields(tmp_path):
    d = Case.discover(tmp_path).describe()
    assert set(d) == {"name", "root", "analysed_at", "host"}
    assert datetime.fromisoformat(d["analysed_at"]).tzinfo is not None


# --------------------------------------------------------------------------- #
# config


def test_column_overrides_default_is_a_copy():
    cols = load_column_overrides(None)
    cols["mft"]["name"].append("MUTATED")
    assert "MUTATED" not in COLUMNS["mft"]["name"]


def test_column_overrides_prepend_user_names(tmp_path):
    cfg = tmp_path / "c.yaml"
    cfg.write_text("mft:\n  name: [A, B]\n  brand_new: Z\n", encoding="utf-8")
    cols = load_column_overrides(cfg)
    assert cols["mft"]["name"][:2] == ["A", "B"]
    assert cols["mft"]["name"][2:] == COLUMNS["mft"]["name"]
    assert cols["mft"]["brand_new"] == ["Z"]


def test_column_overrides_empty_file_and_unknown_artifact(tmp_path):
    empty = tmp_path / "e.yaml"
    empty.write_text("", encoding="utf-8")
    assert load_column_overrides(empty) == load_column_overrides(None)
    bad = tmp_path / "b.yaml"
    bad.write_text("registry:\n  x: y\n", encoding="utf-8")
    with pytest.raises(ValueError, match="registry"):
        load_column_overrides(bad)


# --------------------------------------------------------------------------- #
# models


def _event(**kw):
    base = dict(source="usnjrnl", ops=frozenset({"CLOSE", "FILE_DELETE"}),
                timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc), name="abc.txt",
                file_ref=5, seq=2, attrs={"usn": 9})
    base.update(kw)
    return Event(**base)


def test_event_get():
    e = _event()
    assert e.get("name_len") == 7
    assert e.get("name") == "abc.txt" and e.get("file_ref") == 5 and e.get("source") == "usnjrnl"
    assert e.get("ops") == {"CLOSE", "FILE_DELETE"}
    assert e.get("usn") == 9 and e.get("missing") is None
    assert _event(name=None).get("name_len") == 0
    assert e.file_key == (5, 2)


def test_event_to_evidence():
    e = _event(origin=Origin("usnjrnl", "x.csv", 3))
    d = e.to_evidence()
    assert d["ops"] == ["CLOSE", "FILE_DELETE"]            # sorted
    assert d["timestamp"] == "2026-01-01T00:00:00Z"
    assert (d["csv"], d["row"]) == ("x.csv", 3)
    assert _event().to_evidence()["csv"] is None


def test_rule_result_to_dict_drops_internal_times():
    r = RuleResult("R", "t", "d", "matched", 1.0, evidence_times=[datetime.now(timezone.utc)])
    d = r.to_dict()
    assert "evidence_times" not in d and d["rule_id"] == "R"


# --------------------------------------------------------------------------- #
# util (helpers not covered by test_util.py)


@pytest.mark.parametrize("raw,expected", [("True", True), (" yes ", True), ("1", True), ("Y", True),
                                          ("false", False), ("0", False), ("No", False),
                                          ("maybe", None), ("", None), (None, None)])
def test_to_bool(raw, expected):
    assert to_bool(raw) is expected


def test_to_int_more():
    assert to_int(7) == 7 and to_int("3.9") == 3 and to_int("  ") is None
    assert to_int("abc") is None and to_int(None) is None


def test_parse_ts_offsets_and_formats():
    assert parse_ts("2026-10-14T09:00:00Z") == datetime(2026, 10, 14, 9, tzinfo=timezone.utc)
    assert parse_ts("2026-10-14 10:30:00+01:30") == datetime(2026, 10, 14, 9, tzinfo=timezone.utc)
    assert parse_ts("2026-10-14 07:00:00-0200") == datetime(2026, 10, 14, 9, tzinfo=timezone.utc)
    assert parse_ts("2026-02-30 00:00:00") is None        # impossible date
    assert parse_ts(None) is None


def test_iso_and_sha256(tmp_path):
    assert iso(None) is None
    assert iso(datetime(2026, 1, 1, tzinfo=timezone.utc)) == "2026-01-01T00:00:00Z"
    p = tmp_path / "f.bin"
    p.write_bytes(b"x" * 10_000)
    assert sha256_file(p, chunk=1000) == hashlib.sha256(b"x" * 10_000).hexdigest()
