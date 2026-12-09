"""At an agent failure, the EDD scan stops and the extraction keeps its files."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import mod  # noqa: E402
from edd import state as st  # noqa: E402
from edd.config import Tuning  # noqa: E402
from edd.modules import edd_mods  # noqa: E402
from edd.modules import error_to_test_mods as et  # noqa: E402


# ── #2: F2C_FAIL scan must stop on agent_failure ──────────────────────
class _ScanCtx:
    def __init__(self, tmp_path, pending):
        self.target_dir = tmp_path
        self.state_path = tmp_path / 'f2c_state.json'
        self.cpp_candidates = tmp_path / 'cpp_candidates'
        self.cpp_candidates.mkdir(exist_ok=True)
        self.log_path = tmp_path / 'pipeline.log'
        self.fix = True
        self.tuning = Tuning()
        self.fix_attempts = {}
        self.baseline = False
        self.stem_status = {}
        st.save_state(self.state_path,
                      {k: st.STATE_F2C_FAIL for k in pending})


def test_f2c_scan_stops_on_agent_failure_and_does_not_dispatch_second_stem(
        tmp_path, monkeypatch):
    """The scan cycles stems in turn; once one reports agent_failure exhaustion the
    whole scan must stop — never dispatch the next stem, never return NEXT
    (which would let the flow continue as if all were repaired)."""
    ctx = _ScanCtx(tmp_path, ['Source/A.f90', 'Source/B.f90'])
    dispatched = []

    def fake_run_fix(c):
        dispatched.append(c.key)
        c.fix_outcome = mod.AGENT_FAILED
        return mod.AGENT_FAILED

    # nothing ever gets a .cpp (so the loop would otherwise keep cycling)
    monkeypatch.setattr(edd_mods, '_run_fix', fake_run_fix)
    monkeypatch.setattr(edd_mods, '_translated', lambda c, k: False)
    monkeypatch.setattr(edd_mods.f2c_mod, 'parse_pipeline_errors',
                        lambda p: {})
    monkeypatch.setattr(edd_mods.f2c_mod, 'pipeline_log_path',
                        lambda p: tmp_path / 'x')
    monkeypatch.setattr(edd_mods.f2c_mod, 'translated', lambda cand, k: False)

    sig = edd_mods.edd_fix_f2c_failures(ctx)
    assert sig == mod.AGENT_FAILED
    assert dispatched == ['Source/A.f90']          # B never dispatched


# ── #3: agent_failure stop must not delete unrelated untracked tests ──
def _git(root, *args):
    return subprocess.run(['git', '-C', str(root), *args],
                          capture_output=True, text=True)


@pytest.mark.parametrize('raised', [False, True])
def test_et_agent_failure_preserves_unrelated_untracked_test(
        tmp_path, monkeypatch, raised):
    """An agent failure must leave the working scene intact — an
    untracked tests/ file that has nothing to do with this attempt must NOT
    be swept up by the failure cleanup."""
    root = tmp_path / 'repo'
    (root / 'tests' / 'unit').mkdir(parents=True)
    (root / 'edd_log').mkdir()
    _git(root, 'init', '-q')
    unrelated = root / 'tests' / 'unit' / 'test_someone_elses_wip.py'
    unrelated.write_text('def test_x():\n    assert True\n')
    monkeypatch.setattr(et, 'PROJECT_ROOT', root)
    monkeypatch.setattr(et.gap_mod, 'PROJECT_ROOT', root)
    monkeypatch.setattr(et, 'et_task_prompt', lambda **k: 'prompt')
    from edd import agent as agent_mod

    def run(*a, **k):
        if raised:
            raise agent_mod.AgentCallFailed('test backend failed')
        return 3

    monkeypatch.setattr(agent_mod, 'run', run)

    ctx = type('C', (), {
        'key': 'Source/A.f90', 'stem': 'A', 'fail_status': 'DIFF',
        'fail_details': 'boom', 'fail_summary': 'boom', 'src_file': '',
        'baseline': False, 'verify_attempt': 0, 'log_path': tmp_path / 'l',
        'args': type('A', (), {'agent': None})(),
    })()

    sig = et.et_agent(ctx)
    assert sig == mod.AGENT_FAILED
    assert unrelated.exists(), 'agent_failure stop must not delete unrelated files'
    assert unrelated.read_text().startswith('def test_x')


# ── #4: need_help must not commit/dispatch before the guard ───
# (driven through the real flow in test_tdd_flow.py, which owns flow_env;
#  see test_need_help_with_staged_new_test_stops_before_commit)
