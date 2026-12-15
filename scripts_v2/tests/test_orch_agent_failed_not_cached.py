"""Regression tests: failed agent units must be persisted as 'failed', not 'completed'."""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS_V2 = Path(__file__).resolve().parents[1]
REPO_ROOT = SCRIPTS_V2.parent
if str(SCRIPTS_V2) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_V2))
if str(REPO_ROOT / "ALCorpora") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "ALCorpora"))
if str(SCRIPTS_V2 / "util") not in sys.path:
    sys.path.insert(0, str(SCRIPTS_V2 / "util"))

import agent_runner  # noqa: E402
from edd import store as store_mod  # noqa: E402
from orch import fix_activities  # noqa: E402
from orch.fix_types import EtAgentInput  # noqa: E402


def test_et_agent_failure_not_cached_as_completed(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "configs").mkdir(parents=True)
    (repo / "edd_log").mkdir(parents=True)
    (repo / "configs" / "config.json").write_text(
        json.dumps({"prompt": {"error_to_test": ["extract {stem} {subdir} {src_file} {fail_summary} {build_log}"]}}),
        encoding="utf-8",
    )
    db_path = tmp_path / "state.db"

    calls = {"n": 0}

    def fake_agent_run(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise agent_runner.AgentCallFailed("preflight: agent failed rc=1")
        return 0

    monkeypatch.setattr(fix_activities.agent_mod, "run", fake_agent_run)

    inp = EtAgentInput(
        repo_root=str(repo),
        db_path=str(db_path),
        corpus="build_dummy",
        key="src/foo.f90",
        stem="foo",
        fail_summary="F2C_FAIL",
        src_file="src/foo.f90",
        log_path="dummy.log",
        fix_round=1,
        verify_attempt=1,
        agent="agy",
    )

    res1 = fix_activities.u_et_agent(inp)
    assert res1.agent_failed is True
    assert res1.ok is False

    unit_key = "fix:et_agent:dummy:src/foo.f90:1:1"
    with store_mod.Store(db_path) as s:
        row = s.units.get(unit_key)
    assert row is not None
    assert row["status"] == "failed"
    assert row["corpus"] == "dummy"

    res2 = fix_activities.u_et_agent(inp)
    assert calls["n"] == 2
    assert res2.skipped is False
    assert res2.ok is True
    assert res2.agent_failed is False
