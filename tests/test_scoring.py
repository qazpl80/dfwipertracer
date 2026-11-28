"""Scoring maths and conclusion logic, on hand-built rule results."""

import math

import pytest

from wipertrace.config import SCORING
from wipertrace.engine.signatures import SignatureDB
from wipertrace.models import ArtifactStatus, RuleResult, ToolVerdict
from wipertrace.scoring import _label, conclude, score

DB = SignatureDB(meta={}, tools={"a": {"display_name": "Tool A"}, "b": {}, "c": {}}, rules=[])
PRESENT = [ArtifactStatus("usnjrnl", "present")]


def rr(tool, status, weight=1.0, strength=1.0, rid=None):
    return RuleResult(rule_id=rid or f"{tool}-{status}-{weight}", tool=tool, description="",
                      status=status, weight=weight, strength=strength if status == "matched" else 0.0)


def v(tool, support, coverage=1.0):
    conf = support * math.sqrt(coverage)
    return ToolVerdict(tool, tool.upper(), support, coverage, conf, _label(conf), [], 1, 1)


@pytest.mark.parametrize("conf,label", [(1.0, "high"), (0.75, "high"), (0.7499, "medium"),
                                        (0.5, "medium"), (0.49, "low"), (0.0001, "low"), (0.0, "none")])
def test_label_boundaries(conf, label):
    assert _label(conf) == label


def test_score_formula():
    results = [
        rr("a", "matched", weight=2, rid="a1"),
        rr("a", "not_matched", weight=1, rid="a2"),
        rr("a", "not_evaluable", weight=1, rid="a3"),
    ]
    (va,) = score(DB, results)
    assert va.display_name == "Tool A"
    assert va.support == round(2 / 3, 4)
    assert va.coverage == 0.75
    assert va.confidence == round((2 / 3) * math.sqrt(0.75), 4)
    assert va.label == "medium"
    assert va.matched_rules == ["a1"]
    assert (va.evaluable_rules, va.total_rules) == (2, 3)


def test_score_partial_strength():
    (va,) = score(DB, [rr("a", "matched", weight=1, strength=0.5)])
    assert va.support == 0.5


def test_score_all_not_evaluable_is_zero():
    (va,) = score(DB, [rr("a", "not_evaluable")])
    assert va.support == 0.0 and va.coverage == 0.0 and va.label == "none"


def test_score_skips_tools_without_rules_and_ranks_by_support():
    results = [rr("a", "not_matched", rid="a1"), rr("b", "matched", rid="b1")]
    verdicts = score(DB, results)
    assert [x.tool for x in verdicts] == ["b", "a"]
    assert verdicts[1].display_name == "Tool A"
    assert verdicts[0].display_name == "b"     # falls back to the tool id


def test_conclude_insufficient_when_nothing_present():
    out = conclude([v("a", 1.0)], [ArtifactStatus("mft", "missing"), ArtifactStatus("usnjrnl", "empty")])
    assert out["status"] == "insufficient_artifacts" and out["tools"] == []


def test_conclude_no_wiper_lists_detected_but_unattributed():
    out = conclude([v("a", 0.4), v("b", 0.1)], PRESENT)
    assert out["status"] == "no_wiper_indicated"
    assert out["tools"] == ["a"]           # above detect, below attribute
    assert out["thresholds"] == SCORING


def test_conclude_attributed_alone():
    out = conclude([v("a", 0.9), v("b", 0.2)], PRESENT)
    assert out["status"] == "attributed" and out["tools"] == ["a"]
    assert "Also consistent" not in out["summary"]


def test_conclude_attributed_with_other_detected_tool():
    out = conclude([v("a", 1.0), v("b", 0.5)], PRESENT)
    assert out["status"] == "attributed" and out["tools"] == ["a", "b"]
    assert "Also consistent" in out["summary"]


def test_conclude_ambiguous_lists_all_tied():
    out = conclude([v("a", 0.9), v("b", 0.85), v("c", 0.8), ], PRESENT)
    assert out["status"] == "ambiguous"
    assert out["tools"] == ["a", "b", "c"]


def test_conclude_threshold_override():
    out = conclude([v("a", 0.9)], PRESENT, {"attribute_threshold": 0.95})
    assert out["status"] == "no_wiper_indicated"
    assert out["thresholds"]["attribute_threshold"] == 0.95
    assert out["thresholds"]["detect_threshold"] == SCORING["detect_threshold"]


def test_conclude_does_not_mutate_defaults():
    conclude([v("a", 0.9)], PRESENT, {"attribute_threshold": 0.99})
    assert SCORING["attribute_threshold"] == 0.50
