"""Tests for stem state machine I/O (edd/state.py)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import state as st  # noqa: E402


def test_load_missing_file(tmp_path):
    assert st.load_state(tmp_path / 'nope.json') == {}


def test_load_normalizes_fail_and_filters_baseline(tmp_path):
    p = tmp_path / 'f2c_state.json'
    p.write_text(json.dumps({'stem_status': {
        'a.f': 'PASS', 'b.f': 'FAIL',  # legacy FAIL → BUILD_FAIL
        'c.f': 'DIFF', 'baseline/baseline': 'FAIL',
    }}))
    loaded = st.load_state(p)
    assert loaded == {'a.f': 'PASS', 'b.f': st.STATE_BUILD, 'c.f': 'DIFF'}


def test_save_roundtrip(tmp_path):
    p = tmp_path / 'f2c_state.json'
    st.save_state(p, {'a.f': 'PASS'})
    data = json.loads(p.read_text())
    assert data['stem_status'] == {'a.f': 'PASS'}
    assert 'updated' in data


def test_reset_all():
    ss = {'a': 'PASS', 'b': 'DIFF', 'c': 'TODO'}
    assert st.reset_all(ss) == 3
    assert set(ss.values()) == {'TODO'}


def test_reset_retry_only_selected():
    ss = {'a': 'PASS', 'b': 'WIP', 'c': 'BUILD_FAIL', 'd': 'DIFF'}
    n = st.reset_retry(ss, ('WIP', 'BUILD_FAIL'))
    assert n == 2
    assert ss['a'] == 'PASS'       # untouched
    assert ss['b'] == 'TODO'
    assert ss['c'] == 'TODO'
    assert ss['d'] == 'DIFF'       # not in the reset list


def test_retry_reset_states_default_contains_all_fails():
    from edd.config import Tuning
    for s in ('WIP', 'BUILD_FAIL', 'CRASHED', 'DIFF', 'SLOW', 'TIMEOUT'):
        assert s in Tuning().retry_reset_states


def test_fix_trigger_states_default():
    from edd.config import Tuning
    assert st.STATE_PASS not in Tuning().fix_trigger_states
    for s in ('BUILD_FAIL', 'CRASHED', 'DIFF', 'SLOW', 'TIMEOUT'):
        assert s in Tuning().fix_trigger_states


def test_color_status_known_and_unknown():
    assert st.color_status('PASS')  # colored
    assert st.color_status('UNKNOWN') == 'UNKNOWN'  # passthrough


# ── StemState predicates ─────────────────────────────────────
def test_is_pass_identity():
    assert st.StemState.PASS.is_pass()
    assert not st.StemState.DIFF.is_pass()
    assert not st.StemState.WIP.is_pass()
    assert not st.StemState.TODO.is_pass()


def test_is_fail():
    for s in st.StemState:
        assert s.is_fail() == (s in st.ALL_FAILS)


def test_is_runtime_fail():
    assert st.StemState.DIFF.is_runtime_fail()
    assert st.StemState.TIMEOUT.is_runtime_fail()
    assert st.StemState.CRASHED.is_runtime_fail()
    assert st.StemState.SLOW.is_runtime_fail()
    assert not st.StemState.BUILD.is_runtime_fail()   # build fail, not runtime
    assert not st.StemState.F2C_FAIL.is_runtime_fail()
    assert not st.StemState.PASS.is_runtime_fail()


def test_is_terminal():
    assert st.StemState.PASS.is_terminal()
    assert st.StemState.DIFF.is_terminal()
    assert st.StemState.BUILD.is_terminal()
    assert not st.StemState.TODO.is_terminal()
    assert not st.StemState.WIP.is_terminal()


def test_str_enum_is_plain_string():
    """A StemState member behaves as its string everywhere that matters:
    equality, membership, hashing, json serialization."""
    import json
    assert st.StemState.PASS == 'PASS'
    assert st.StemState.DIFF in ('DIFF', 'TIMEOUT')
    assert 'PASS' in {st.StemState.PASS, st.StemState.WIP}
    assert json.dumps({'a': st.StemState.PASS}) == '{"a": "PASS"}'
    assert st.StemState('PASS') is st.StemState.PASS
