"""Pipeline behaviour (filters, artifact states, thresholds), evaluator, signature
validation edge cases, report writers, synthetic generator and the evaluation script."""

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from wipertrace.case import Case
from wipertrace.cli import main
from wipertrace.engine.context import EvalContext
from wipertrace.engine.evaluator import _missing, evaluate
from wipertrace.engine.signatures import SignatureError, default_path, load_signatures
from wipertrace.models import Event, Rule
from wipertrace.pipeline import STATIC_LIMITATIONS, analyze, extract_all
from wipertrace.report import render_markdown, write_reports
from wipertrace.testing.synth import SCENARIOS, write_case

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def sdelete_case(tmp_path):
    out = tmp_path / "sdelete"
    write_case("sdelete", out, n_files=5)
    return out


# --------------------------------------------------------------------------- #
# pipeline


def test_since_filter_empties_timestamped_artifacts(sdelete_case):
    future = datetime(2030, 1, 1, tzinfo=timezone.utc)
    store, statuses = extract_all(Case.discover(sdelete_case), since=future)
    state = {s.artifact: s.state for s in statuses}
    assert state["usnjrnl"] == "empty" and state["prefetch"] == "empty"
    # the synthetic $LogFile has no timestamps, and untimed events are kept
    assert state["logfile"] == "present"
    assert state["amcache"] == "missing"


def test_until_filter_keeps_everything_before(sdelete_case):
    far = datetime(2030, 1, 1, tzinfo=timezone.utc)
    _, filtered = extract_all(Case.discover(sdelete_case), until=far)
    _, plain = extract_all(Case.discover(sdelete_case))
    assert [s.events for s in filtered] == [s.events for s in plain]


def test_unreadable_artifact_is_error_not_crash(sdelete_case):
    bad = sdelete_case / "LogFile.csv"
    bad.write_text("nothing,useful\n1,2\n", encoding="utf-8")
    r = analyze(Case.discover(sdelete_case))
    lf = next(a for a in r.artifacts if a.artifact == "logfile")
    assert lf.state == "error" and "missing columns" in lf.message
    assert any(lim.startswith("logfile: error") for lim in r.limitations)
    assert r.verdicts[0].tool == "sdelete"


def test_empty_artifact_makes_rules_not_evaluable(sdelete_case):
    (sdelete_case / "LogFile.csv").write_text("lf_RedoOperation\n", encoding="utf-8")
    r = analyze(Case.discover(sdelete_case))
    lf = next(a for a in r.artifacts if a.artifact == "logfile")
    assert lf.state == "empty"
    sdel_log = next(x for x in r.rule_results if x.rule_id == "SDEL-LOG-001")
    assert sdel_log.status == "not_evaluable"


def test_threshold_override_changes_conclusion(sdelete_case):
    r = analyze(Case.discover(sdelete_case), thresholds={"attribute_threshold": 1.01})
    assert r.conclusion["status"] == "no_wiper_indicated"


def test_analysis_is_deterministic(sdelete_case):
    a = analyze(Case.discover(sdelete_case))
    b = analyze(Case.discover(sdelete_case))
    assert [v.to_dict() for v in a.verdicts] == [v.to_dict() for v in b.verdicts]
    assert [r.to_dict() for r in a.rule_results] == [r.to_dict() for r in b.rule_results]


def test_result_metadata(sdelete_case):
    r = analyze(Case.discover(sdelete_case))
    assert r.limitations[: len(STATIC_LIMITATIONS)] == STATIC_LIMITATIONS
    assert r.case["time_filter"] == {"since": None, "until": None}
    assert r.signature_db["rules"] == len(r.rule_results)
    json.dumps(r.to_dict(), default=str)   # serialisable


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_attribution_is_stable_across_seeds(run_case, seed):
    r = run_case("eraser", seed=seed)
    assert r.conclusion["tools"] == ["eraser"]


@pytest.mark.parametrize("n_files", [1, 3])
def test_small_cases_still_attribute(run_case, n_files):
    r = run_case("sdelete", n_files=n_files)
    assert r.verdicts[0].tool == "sdelete"


# --------------------------------------------------------------------------- #
# evaluator


def test_missing_requirements_honour_alternatives():
    rule = Rule("R", "t", "", "match", ["usnjrnl", "prefetch|amcache"], 1.0, {})
    assert _missing(rule, {"usnjrnl", "amcache"}) == []
    assert _missing(rule, {"usnjrnl"}) == ["prefetch|amcache"]
    assert _missing(rule, set()) == ["usnjrnl", "prefetch|amcache"]


def _db(tmp_path, body):
    p = tmp_path / "db.yaml"
    p.write_text(body, encoding="utf-8")
    return load_signatures(p)


MINI_DB = """
schema_version: 1
db_version: test
tools: {x: {display_name: X}}
rules:
  - id: X-COR
    tool: x
    kind: correlate
    weight: 1
    params: {rules: [X-PF, X-USN], window_seconds: 60}
  - id: X-PF
    tool: x
    kind: match
    requires: [prefetch]
    weight: 1
    params: {sources: [prefetch], where: {name: X.EXE}}
  - id: X-USN
    tool: x
    kind: match
    requires: [usnjrnl]
    weight: 1
    calibrated: false
    params: {sources: [usnjrnl], ops: [FileDelete]}
"""


def test_evaluator_runs_correlate_last_and_keeps_file_order(tmp_path):
    db = _db(tmp_path, MINI_DB)
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store = {
        "prefetch": [Event("prefetch", frozenset({"EXECUTION"}), t, "X.EXE")],
        "usnjrnl": [Event("usnjrnl", frozenset({"FILE_DELETE"}), t, "a", file_ref=1)],
    }
    results = evaluate(db, EvalContext(store, {"prefetch", "usnjrnl"}))
    assert [r.rule_id for r in results] == ["X-COR", "X-PF", "X-USN"]
    assert all(r.status == "matched" for r in results)
    assert results[2].calibrated is False
    assert db.rules[0].requires == ["prefetch", "usnjrnl"]   # inherited
    assert db.meta["uncalibrated_rules"] == 1 and db.meta["db_version"] == "test"


def test_evaluator_not_evaluable_without_artifact(tmp_path):
    db = _db(tmp_path, MINI_DB)
    results = {r.rule_id: r for r in evaluate(db, EvalContext({}, {"prefetch"}))}
    assert results["X-USN"].status == "not_evaluable"
    assert results["X-COR"].status == "not_evaluable"
    assert results["X-PF"].status == "not_matched"


# --------------------------------------------------------------------------- #
# signature validation edge cases


@pytest.mark.parametrize(
    "body,fragment",
    [
        ("schema_version: 2\ntools: {x: {}}\nrules: []\n", "schema_version"),
        ("schema_version: 1\nrules: []\n", "no tools"),
        ("""schema_version: 1
tools: {x: {}}
rules:
  - {id: A, tool: x, kind: match, requires: [mft], params: {sources: [mft]}}
  - {id: A, tool: x, kind: match, requires: [mft], params: {sources: [mft]}}
""", "duplicate id"),
        ("""schema_version: 1
tools: {x: {}}
rules:
  - {id: A, tool: x, kind: match, params: {sources: [mft]}}
""", "'requires' must list"),
        ("""schema_version: 1
tools: {x: {}, y: {}}
rules:
  - {id: A, tool: x, kind: match, requires: [mft], params: {sources: [mft]}}
  - {id: B, tool: y, kind: match, requires: [mft], params: {sources: [mft]}}
  - {id: C, tool: x, kind: correlate, params: {rules: [A, B], window_seconds: 1}}
""", "different tool"),
        ("""schema_version: 1
tools: {x: {}}
rules:
  - {id: A, tool: x, kind: match, requires: [mft], params: {sources: [mft]}}
  - {id: B, tool: x, kind: match, requires: [mft], params: {sources: [mft]}}
  - {id: C, tool: x, kind: correlate, params: {rules: [A, B], window_seconds: 1}}
  - {id: D, tool: x, kind: correlate, params: {rules: [A, C], window_seconds: 1}}
""", "another correlate"),
        ("""schema_version: 1
tools: {x: {}}
rules:
  - {id: A, tool: x, kind: match, requires: [mft], params: {sources: [mft], bogus: 1}}
""", "unknown params"),
    ],
)
def test_invalid_signature_dbs(tmp_path, body, fragment):
    p = tmp_path / "bad.yaml"
    p.write_text(body, encoding="utf-8")
    with pytest.raises(SignatureError) as exc:
        load_signatures(p)
    assert fragment in str(exc.value)
    assert exc.value.errors


def test_default_db_sanity():
    db = load_signatures()
    assert default_path().is_file()
    assert db.meta["sha256"] and db.meta["schema_version"] == 1
    for r in db.rules:
        assert r.tool in db.tools and r.weight > 0 and r.requires, r.id
        assert r.id in db.matchers
    for tool in db.tools:
        assert db.rules_for(tool), f"{tool} has no rules"
        assert db.display_name(tool)


# --------------------------------------------------------------------------- #
# reports


def test_write_reports_respects_formats(sdelete_case, tmp_path):
    r = analyze(Case.discover(sdelete_case))
    assert [p.name for p in write_reports(r, tmp_path / "j", {"json"})] == ["wipertrace_report.json"]
    assert [p.name for p in write_reports(r, tmp_path / "m", {"md"})] == ["wipertrace_report.md"]
    assert write_reports(r, tmp_path / "none", set()) == []
    assert (tmp_path / "none").is_dir()


def test_markdown_sections_and_escaping(sdelete_case):
    r = analyze(Case.discover(sdelete_case))
    r.limitations.append("pipe | inside")
    md = render_markdown(r)
    for heading in ("# WiperTrace report", "## Conclusion", "## Ranked candidates", "## Artifacts",
                    "## Rule results", "## Limitations", "## Input manifest"):
        assert heading in md
    assert "**ATTRIBUTED**" in md and "<details>" in md
    assert "gap" in md                         # correlate evidence rendered as pairs
    sha = r.case["inputs"][0]["sha256"]
    assert f"`{sha}`" in md


def test_json_report_round_trips(sdelete_case, tmp_path):
    r = analyze(Case.discover(sdelete_case))
    (p,) = write_reports(r, tmp_path, {"json"})
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["conclusion"] == json.loads(json.dumps(r.conclusion, default=str))
    assert {"case", "signature_db", "verdicts", "artifacts", "rule_results", "limitations"} <= set(data)


# --------------------------------------------------------------------------- #
# synthetic generator


def test_write_case_is_deterministic_per_seed(tmp_path):
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    write_case("bleachbit6", a, seed=7)
    write_case("bleachbit6", b, seed=7)
    write_case("bleachbit6", c, seed=8)
    for p in a.glob("*.csv"):
        assert p.read_text() == (b / p.name).read_text()
    assert any(p.read_text() != (c / p.name).read_text() for p in a.glob("*.csv"))


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_write_case_ground_truth(tmp_path, scenario):
    paths = write_case(scenario, tmp_path / scenario, n_files=2, hard_shutdown=True)
    gt = json.loads((tmp_path / scenario / "ground_truth.json").read_text())
    assert gt["scenario"] == scenario and gt["expected_tool"] == SCENARIOS[scenario][0]
    assert gt["hard_shutdown"] is True and gt["files"] == 2
    assert all(p.exists() for p in paths)


def test_hard_shutdown_drops_sdelete_final_delete(tmp_path):
    write_case("sdelete", tmp_path / "clean", n_files=2)
    write_case("sdelete", tmp_path / "hard", n_files=2, hard_shutdown=True)
    j = "synth_MFTECmd_$J_Output.csv"
    clean = (tmp_path / "clean" / j).read_text()
    hard = (tmp_path / "hard" / j).read_text()
    # one final FILE_DELETE per wiped file, only at clean shutdown
    assert clean.count("FileDelete|Close") - hard.count("FileDelete|Close") == 2


# --------------------------------------------------------------------------- #
# CLI edge cases


def test_cli_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0 and "0.1.0" in capsys.readouterr().out


@pytest.mark.parametrize(
    "extra,needle",
    [(["--format", "pdf"], "unknown format"), (["--since", "yesterday"], "--since/--until")],
)
def test_cli_analyze_bad_options(sdelete_case, tmp_path, capsys, extra, needle):
    assert main(["analyze", str(sdelete_case), "--out", str(tmp_path / "o"), *extra]) == 2
    assert needle in capsys.readouterr().err


def test_cli_analyze_missing_case_dir(tmp_path, capsys):
    assert main(["analyze", str(tmp_path / "nope"), "--out", str(tmp_path / "o")]) == 2
    assert "not found" in capsys.readouterr().err


def test_cli_analyze_drop_and_explicit_csv(sdelete_case, tmp_path):
    out = tmp_path / "o"
    j = sdelete_case / "synth_MFTECmd_$J_Output.csv"
    assert main(["analyze", "--usnjrnl", str(j), "--out", str(out), "--quiet", "--format", "json"]) == 0
    data = json.loads((out / "wipertrace_report.json").read_text())
    states = {a["artifact"]: a["state"] for a in data["artifacts"]}
    assert states["usnjrnl"] == "present" and states["mft"] == "missing"
    assert not (out / "wipertrace_report.md").exists()

    out2 = tmp_path / "o2"
    assert main(["analyze", str(sdelete_case), "--drop", "mft", "--out", str(out2), "--quiet"]) == 0
    data = json.loads((out2 / "wipertrace_report.json").read_text())
    assert {a["artifact"]: a["state"] for a in data["artifacts"]}["mft"] == "missing"


def test_cli_collect_rejects_missing_paths(tmp_path, capsys):
    assert main(["collect", str(tmp_path / "img.E01"), "--out", str(tmp_path / "c")]) == 2
    assert "does not exist" in capsys.readouterr().err
    img = tmp_path / "img.raw"
    img.write_bytes(b"")
    assert main(["collect", str(img), "--out", str(tmp_path / "c"),
                 "--mftecmd", str(tmp_path / "MFTECmd.exe")]) == 2
    assert "--mftecmd" in capsys.readouterr().err


def test_cli_demo_rejects_unknown_scenario(tmp_path):
    with pytest.raises(SystemExit) as exc:
        main(["demo", "dban", "--out", str(tmp_path)])
    assert exc.value.code == 2


def test_cli_rules_with_bad_db(tmp_path, capsys):
    bad = tmp_path / "bad.yaml"
    bad.write_text("schema_version: 9\n", encoding="utf-8")
    assert main(["rules", "--signatures", str(bad)]) == 2
    assert "invalid" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# scripts/evaluate_cases.py (loaded by path; scripts/ is not a package)


def _load_script(name):
    path = ROOT / "scripts" / f"{name}.py"
    if not path.is_file():
        pytest.skip(f"{path} not present")
    spec = importlib.util.spec_from_file_location(f"_wt_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize(
    "gt,want",
    [
        ({"tool_id": "sdelete"}, "sdelete"),
        ({"expected_tool": "eraser"}, "eraser"),
        ({"scenario": "cipher"}, "cipher"),
        ({"tool_id": "control_idle"}, None),
        ({"scenario": "explorer_delete"}, None),
        ({"scenario": "rename_churn"}, None),
        ({}, None),
    ],
)
def test_evaluate_cases_expected_tool(gt, want):
    assert _load_script("evaluate_cases").expected_tool(gt) == want


def test_evaluate_cases_end_to_end(tmp_path, capsys):
    mod = _load_script("evaluate_cases")
    for s in ("sdelete", "eraser", "explorer_delete"):
        write_case(s, tmp_path / "cases" / s, n_files=3)
    csv_out = tmp_path / "res.csv"
    assert mod.main([str(tmp_path / "cases"), "--csv", str(csv_out)]) == 0
    assert "3/3 cases correct" in capsys.readouterr().out
    assert csv_out.read_text().count("\n") == 4   # header + 3 rows
