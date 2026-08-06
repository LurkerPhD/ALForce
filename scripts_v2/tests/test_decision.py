"""Tests for decision blocks (edd/decision.py): stem selection, status
classification, advancement."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import decision  # noqa: E402
from edd import state as st  # noqa: E402


# ── select_next_stem ──────────────────────────────────────────
def test_select_todo_first():
    ss = {'a': st.STATE_PASS, 'b': st.STATE_TODO, 'c': st.STATE_WIP}
    assert decision.select_next_stem(ss) == 'b'  # TODO beats WIP by order


def test_select_wip_when_no_todo():
    ss = {'a': st.STATE_PASS, 'b': st.STATE_WIP}
    assert decision.select_next_stem(ss) == 'b'


def test_select_skips_f2c_fail():
    ss = {'a': st.STATE_F2C_FAIL, 'b': st.STATE_TODO}
    assert decision.select_next_stem(ss) == 'b'


def test_select_build_fail_fallback():
    ss = {'a': st.STATE_PASS, 'b': st.STATE_BUILD, 'c': st.STATE_DIFF}
    assert decision.select_next_stem(ss) == 'b'


def test_select_none():
    ss = {'a': st.STATE_PASS, 'b': st.STATE_F2C_FAIL}
    assert decision.select_next_stem(ss) is None


# ── classify ──────────────────────────────────────────────────
def test_classify_build_fail():
    assert decision.classify(False, '', {}) == st.STATE_BUILD


def test_classify_pass():
    assert decision.classify(True, '', {}) == st.STATE_PASS


def test_classify_timeout_wins():
    assert decision.classify(True, 'TIMEOUT T03-13-1A 10.0s', {}) \
        == st.STATE_TIMEOUT


def test_classify_crashed():
    assert decision.classify(True, 'CRASHED(exit=-11) D11-01-1A 0.5s', {}) \
        == st.STATE_CRASHED


def test_classify_fail_line_is_diff():
    assert decision.classify(True, 'FAIL D11-01-1B 10 diffs', {}) \
        == st.STATE_DIFF


def test_classify_unknown_line_defaults_diff():
    assert decision.classify(True, 'WEIRD something happened', {}) \
        == st.STATE_DIFF


# ── advance_next ──────────────────────────────────────────────
def test_advance_marks_first_todo(tmp_path):
    (tmp_path / 'mis').mkdir()
    ss = {'mis/a.f': st.STATE_PASS, 'mis/b.f': st.STATE_TODO,
          'mis/c.f': st.STATE_TODO}
    assert decision.advance_next(ss, tmp_path) == 'mis/b.f'
    assert ss['mis/b.f'] == st.STATE_WIP


def test_advance_none_when_no_todo(tmp_path):
    ss = {'mis/a.f': st.STATE_PASS, 'mis/b.f': st.STATE_WIP}
    assert decision.advance_next(ss, tmp_path) is None


def test_advance_removes_stale_o(tmp_path):
    (tmp_path / 'mis').mkdir()
    stale = tmp_path / 'mis' / 'x.o'
    stale.write_text('')
    ss = {'mis/x.f': st.STATE_TODO}
    decision.advance_next(ss, tmp_path)
    assert not stale.exists()
