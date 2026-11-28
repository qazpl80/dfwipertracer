"""Unit tests for the generic matchers, driven by hand-built events (no CSVs)."""

from datetime import datetime, timedelta, timezone

import pytest

from wipertrace.engine.context import EvalContext
from wipertrace.engine.matchers import (
    KINDS,
    CorrelateMatcher,
    MatchMatcher,
    PerFileCountMatcher,
    RenameChainMatcher,
    RuleParamError,
)
from wipertrace.models import Event, RuleResult

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def ev(source="usnjrnl", ops=(), name=None, ref=1, seq=1, secs=0.0, **attrs):
    return Event(
        source=source,
        ops=frozenset(ops),
        timestamp=T0 + timedelta(seconds=secs) if secs is not None else None,
        name=name,
        file_ref=ref,
        seq=seq,
        attrs=attrs,
    )


def chain(ref, original, new_names, step=1.0, start=0.0):
    """USN events for one file renamed through `new_names`."""
    out, current, t = [], original, start
    for nm in new_names:
        out.append(ev(ops={"RENAME_OLD_NAME"}, name=current, ref=ref, secs=t))
        out.append(ev(ops={"RENAME_NEW_NAME"}, name=nm, ref=ref, secs=t))
        current, t = nm, t + step
    return out


def ctx_of(*events, available=None):
    store = {}
    for e in events:
        store.setdefault(e.source, []).append(e)
    return EvalContext(store, set(available) if available is not None else set(store))


# --------------------------------------------------------------------------- #
# EvalContext


def test_rename_chain_dedups_mftecmd_double_new_name():
    evs = [
        ev(ops={"RENAME_OLD_NAME"}, name="a.txt"),
        ev(ops={"RENAME_NEW_NAME"}, name="b.txt"),
        ev(ops={"RENAME_NEW_NAME", "CLOSE"}, name="b.txt"),
    ]
    ch = ctx_of(*evs).rename_chains()[(1, 1)]
    assert ch.original == "a.txt"
    assert ch.names == ["b.txt"]


def test_rename_chains_ignore_unavailable_source_and_missing_ref():
    evs = chain(1, "a.txt", ["b.txt"]) + [ev(ops={"RENAME_NEW_NAME"}, name="x", ref=None)]
    assert ctx_of(*evs, available=set()).rename_chains() == {}
    assert list(ctx_of(*evs).rename_chains()) == [(1, 1)]


def test_by_file_groups_by_entry_and_skips_none():
    c = ctx_of(ev(ref=1), ev(ref=1), ev(ref=2), ev(ref=None))
    groups = c.by_file("usnjrnl")
    assert {k: len(v) for k, v in groups.items()} == {1: 2, 2: 1}


def test_times_sorted_and_skips_none():
    evs = [ev(secs=5), ev(secs=None), ev(secs=1)]
    assert EvalContext.times(evs) == [T0 + timedelta(seconds=1), T0 + timedelta(seconds=5)]


# --------------------------------------------------------------------------- #
# rename_chain


def test_rename_letter_progression():
    names = ["AAAA.AAA", "BBBB.BBB", "CCCC.CCC"]
    c = ctx_of(*chain(1, "abcd.txt", names))
    assert RenameChainMatcher({"min_renames": 3, "letter_progression": 3}).evaluate(c).matched
    assert not RenameChainMatcher({"letter_progression": 4}).evaluate(c).matched


def test_longest_progression_resets():
    assert RenameChainMatcher._longest_progression(["A", "B", "D", "E", "F"]) == 3
    assert RenameChainMatcher._longest_progression([]) == 0


def test_rename_min_and_max_renames():
    c = ctx_of(*chain(1, "a.txt", ["b", "c", "d"]))
    assert RenameChainMatcher({"min_renames": 3, "max_renames": 3}).evaluate(c).matched
    assert not RenameChainMatcher({"min_renames": 4}).evaluate(c).matched
    assert not RenameChainMatcher({"max_renames": 2}).evaluate(c).matched


def test_rename_name_regex_and_min_regex_matches():
    c = ctx_of(*chain(1, "a.txt", ["ZZZZ", "abc", "ZZZZ2"]))
    # by default every new name must match
    assert not RenameChainMatcher({"name_regex": "Z+\\d?"}).evaluate(c).matched
    assert RenameChainMatcher({"name_regex": "Z+\\d?", "min_regex_matches": 2}).evaluate(c).matched


def test_rename_same_length_as_original():
    ok = ctx_of(*chain(1, "abc.txt", ["xyz.txt"]))
    longer = ctx_of(*chain(1, "abc.txt", ["xyzw.txt"]))
    unchanged = ctx_of(*chain(1, "abc.txt", ["abc.txt"]))
    m = RenameChainMatcher({"same_length_as_original": True})
    assert m.evaluate(ok).matched
    assert not m.evaluate(longer).matched
    assert not m.evaluate(unchanged).matched


def test_rename_exclude_name_regex():
    c = ctx_of(*chain(1, "a.txt", ["$RAB12CD.txt"]))
    assert RenameChainMatcher({}).evaluate(c).matched
    assert not RenameChainMatcher({"exclude_name_regex": "^\\$R"}).evaluate(c).matched


def test_rename_length_sequence():
    c = ctx_of(*chain(1, "a.txt", ["x" * 226, "y"]))
    assert RenameChainMatcher({"length_sequence": [[200, None], [1, 1]]}).evaluate(c).matched
    assert not RenameChainMatcher({"length_sequence": [[1, 10], [1, 1]]}).evaluate(c).matched
    # more positions than renames
    assert not RenameChainMatcher({"length_sequence": [[1, None]] * 3}).evaluate(c).matched


def test_rename_max_span_seconds():
    c = ctx_of(*chain(1, "a.txt", ["b", "c", "d"], step=10))
    assert RenameChainMatcher({"max_span_seconds": 20}).evaluate(c).matched
    assert not RenameChainMatcher({"max_span_seconds": 19}).evaluate(c).matched


def test_rename_min_files_and_evidence():
    c = ctx_of(*chain(1, "a.txt", ["b"]), *chain(2, "c.txt", ["d"]))
    out = RenameChainMatcher({"min_files": 2}).evaluate(c)
    assert out.matched and out.strength == 1.0
    assert len(out.events) == 4   # old+new for each file
    assert not RenameChainMatcher({"min_files": 3}).evaluate(c).matched


def test_rename_bad_params():
    with pytest.raises(RuleParamError):
        RenameChainMatcher({"bogus": 1})
    with pytest.raises(RuleParamError):
        RenameChainMatcher({"length_sequence": [[1, 2, 3]]})


# --------------------------------------------------------------------------- #
# per_file_count


def test_per_file_count_ranges_and_alternatives():
    evs = [ev(ops={"DATA_OVERWRITE"}, ref=1) for _ in range(3)] + [ev(ops={"CLOSE"}, ref=1)]
    evs += [ev(ops={"DATA_OVERWRITE"}, ref=2)]
    c = ctx_of(*evs)
    m = PerFileCountMatcher({"source": "usnjrnl", "counts": {"DataOverwrite": [2, None]}})
    out = m.evaluate(c)
    assert out.matched and "1 file(s)" in out.detail
    assert all(e.file_ref == 1 for e in out.events)
    # "A|B" sums events having either op
    both = PerFileCountMatcher({"source": "usnjrnl", "counts": {"DataOverwrite|Close": [4, 4]}})
    assert both.evaluate(c).matched
    capped = PerFileCountMatcher({"source": "usnjrnl", "counts": {"DataOverwrite": [None, 2]}, "min_files": 2})
    assert not capped.evaluate(c).matched


def test_per_file_count_bad_params():
    with pytest.raises(RuleParamError):
        PerFileCountMatcher({"source": "disk", "counts": {"X": [1, 1]}})
    with pytest.raises(RuleParamError):
        PerFileCountMatcher({"source": "mft", "counts": {}})
    with pytest.raises(RuleParamError):
        PerFileCountMatcher({"source": "mft", "counts": {"X": 3}})


# --------------------------------------------------------------------------- #
# match + predicates


@pytest.mark.parametrize(
    "where,expected",
    [
        ({"name": "SDELETE64.EXE"}, True),                      # bare value = eq
        ({"name": {"eq": "OTHER.EXE"}}, False),
        ({"name": {"ne": "OTHER.EXE"}}, True),
        ({"name": {"regex": "^SDELETE"}}, True),
        ({"name": {"regex": "^sdelete"}}, False),
        ({"name": {"iregex": "^sdelete"}}, True),
        ({"name": {"in": ["A.EXE", "SDELETE64.EXE"]}}, True),
        ({"name": {"prefix": "SDEL"}}, True),
        ({"name": {"contains": "delete"}}, True),               # contains is case-insensitive
        ({"name_len": {"range": [13, 13]}}, True),
        ({"name_len": {"range": [None, 5]}}, False),
        ({"size": {"range": [100, None]}}, True),
        ({"pf_file": {"exists": True}}, False),
        ({"pf_file": {"exists": False}}, True),
        ({"pf_file": {"prefix": "C:"}}, False),                 # None fails value predicates
        ({"name": {"prefix": "SDEL", "contains": "64"}}, True),  # all predicates must hold
    ],
)
def test_match_predicates(where, expected):
    c = ctx_of(ev(source="prefetch", ops={"EXECUTION"}, name="SDELETE64.EXE", size=500))
    out = MatchMatcher({"sources": ["prefetch"], "where": where}).evaluate(c)
    assert out.matched is expected


def test_match_ops_filter_and_min_count():
    c = ctx_of(ev(ops={"FILE_DELETE"}), ev(ops={"FILE_DELETE", "CLOSE"}), ev(ops={"CLOSE"}))
    assert MatchMatcher({"sources": ["usnjrnl"], "ops": ["FileDelete"], "min_count": 2}).evaluate(c).matched
    assert not MatchMatcher({"sources": ["usnjrnl"], "ops": ["FileDelete"], "min_count": 3}).evaluate(c).matched


def test_match_per_file():
    evs = [ev(ops={"X"}, ref=1), ev(ops={"X"}, ref=1), ev(ops={"X"}, ref=2)]
    c = ctx_of(*evs)
    out = MatchMatcher({"sources": ["usnjrnl"], "ops": ["X"], "per_file": True, "min_count": 2}).evaluate(c)
    assert out.matched and {e.file_ref for e in out.events} == {1}
    many = MatchMatcher({"sources": ["usnjrnl"], "ops": ["X"], "per_file": True, "min_count": 2, "min_files": 2})
    assert not many.evaluate(c).matched


def test_match_ignores_unavailable_source():
    c = ctx_of(ev(source="mft", ops={"MFT_RECORD"}), available=set())
    assert not MatchMatcher({"sources": ["mft"]}).evaluate(c).matched


def test_match_bad_params():
    with pytest.raises(RuleParamError):
        MatchMatcher({"sources": []})
    with pytest.raises(RuleParamError):
        MatchMatcher({"sources": ["disk"]})
    with pytest.raises(RuleParamError):
        MatchMatcher({"sources": ["mft"], "where": {"name": {"glob": "*"}}})


# --------------------------------------------------------------------------- #
# correlate


def _rr(rule_id, status="matched", secs=()):
    return RuleResult(
        rule_id=rule_id, tool="t", description="", status=status, weight=1.0,
        evidence_times=[T0 + timedelta(seconds=s) for s in secs],
    )


def _ctx_with_results(*results):
    c = EvalContext({}, set())
    c.results = {r.rule_id: r for r in results}
    return c


def test_correlate_within_and_outside_window():
    c = _ctx_with_results(_rr("A", secs=[0, 100]), _rr("B", secs=[95]))
    out = CorrelateMatcher({"rules": ["A", "B"], "window_seconds": 5}).evaluate(c)
    assert out.matched and out.extra[0]["gap_seconds"] == 5.0
    assert not CorrelateMatcher({"rules": ["A", "B"], "window_seconds": 4}).evaluate(c).matched


def test_correlate_uses_worst_pair():
    c = _ctx_with_results(_rr("A", secs=[0]), _rr("B", secs=[1]), _rr("C", secs=[50]))
    out = CorrelateMatcher({"rules": ["A", "B", "C"], "window_seconds": 10}).evaluate(c)
    assert not out.matched and len(out.extra) == 3


def test_correlate_prerequisite_not_matched_or_missing():
    c = _ctx_with_results(_rr("A", secs=[0]), _rr("B", status="not_matched"))
    out = CorrelateMatcher({"rules": ["A", "B", "Z"], "window_seconds": 10}).evaluate(c)
    assert not out.matched and "B" in out.detail and "Z" in out.detail


def test_correlate_no_timestamps():
    c = _ctx_with_results(_rr("A", secs=[0]), _rr("B", secs=[]))
    out = CorrelateMatcher({"rules": ["A", "B"], "window_seconds": 10}).evaluate(c)
    assert not out.matched and "no timestamps" in out.detail


def test_correlate_closest():
    a = [T0 + timedelta(seconds=s) for s in (0, 10, 20)]
    b = [T0 + timedelta(seconds=s) for s in (14, 40)]
    gap, ta, tb = CorrelateMatcher._closest(a, b)
    assert gap == 4.0 and ta == a[1] and tb == b[0]
    assert CorrelateMatcher._closest([], b)[1] is None


def test_correlate_bad_params():
    with pytest.raises(RuleParamError):
        CorrelateMatcher({"rules": ["A"], "window_seconds": 1})
    with pytest.raises(RuleParamError):
        CorrelateMatcher({"rules": ["A", "B"]})


def test_kinds_registry():
    assert set(KINDS) == {"rename_chain", "per_file_count", "match", "correlate"}
