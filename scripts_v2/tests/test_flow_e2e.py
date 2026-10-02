"""End-to-end flow tests using a synthetic 200-file Fortran project.

These tests intentionally exercise the real EDD control flow (config loading,
``EddContext`` construction, dependency indexing, ``find_bad_apples`` flow,
mixed build orchestration, benchmark subprocess, final all-C++ probe, and
``f2c_state.json`` synchronization).  Only the *runtime* behavior is stubbed:

* ``dummy_build.py`` returns instantly,
* ``dummy_benchmark.py`` returns ``PASS`` instantly,
* the bad-stem fix step is faked by the tests (no external agent runs).

This makes the flow checks deterministic and fast while keeping every
orchestration boundary identical to the real NASTRAN/MYSTRAN runs.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import build  # noqa: E402
from edd import config  # noqa: E402
from edd import state as st  # noqa: E402
from edd.context import EddContext  # noqa: E402
from edd.mod import EXIT, NEXT, run_flow  # noqa: E402
from edd.modules import bisect_mods as bm  # noqa: E402
from edd.modules import edd_mods  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_git(monkeypatch):
    """bisect_flow now starts with edd_git_critical; the synthetic tests run
    on a tmp_path dummy project and must not be gated by the real repo's
    git status (which may legitimately be dirty during development)."""
    monkeypatch.setattr(edd_mods, 'check_critical_clean', lambda *a, **k: [])
    monkeypatch.setattr(edd_mods, 'git_status_all',
                        lambda *a, **k: {'all': [], 'untracked': [],
                                         'deleted': [], 'staged': []})

from dummy_project import generate_dummy_project  # noqa: E402


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SEED_SCRIPT = PROJECT_ROOT / '.github' / 'skills' / 'bisect-seed' / 'scripts' / \
    'bisect_seed.py'
PROMOTE_SCRIPT = PROJECT_ROOT / '.github' / 'skills' / 'bisect-promote' / \
    'scripts' / 'bisect_promote.py'


class _Args:
    all_cpp = True
    fix = False
    resume = False
    reset = False
    retry = False
    target = ["PASS"]
    batches = 4
    jobs = 1
    mode = "release"
    agent = "dummy"
    incremental = False
    strategy = "overwrite"
    keep_going = False
    advance = None


def _ctx(root: Path):
    cfg = config.load_config(root / "dummy.json")
    return EddContext(cfg, _Args())


def _state(root: Path) -> dict[str, str]:
    return json.loads((root / "f2c_state.json").read_text())["stem_status"]


def test_probe_records_full_converted_set_for_first_batch(tmp_path,
                                                          monkeypatch):
    """The all-cpp probe converts EVERY stem in the overlay and — on
    failure — leaves it that way.  It must record the full converted set so
    the first batch's targeted restore (``prev_converted - pass_wip``)
    undoes the probe: with ``prev_converted=None`` the restore no-ops and
    every batch build compiles the full C++ tree, failing on unrelated
    TODO-stem compile errors (observed 2026-08-28: batches 229→77→26→9→3→1
    all FAIL, innocent PASS stem CHK_OGEL_ZEROS_USE_IFs misjudged bad
    apple, EDD fix flow crashed)."""
    root = tmp_path / "dummy"
    generate_dummy_project(root, n_files=20)
    ctx = _ctx(root)
    ctx.args.all_cpp = True

    def fake_build(c, **kw):
        return False, 'compile error', ['BUILD_FAIL'], 0.0

    ctx.bisect_log_seq = 0
    ctx.bisect_log_dir = root / 'bisect_logs'
    ctx.bisect_log_dir.mkdir()
    ctx.suspect = list(ctx.stem_status)
    ctx.clean = set()
    ctx.bad = set()
    monkeypatch.setattr(build, 'build_and_bench', fake_build)
    sig = bm.bisect_all_cpp_probe(ctx)
    assert sig == NEXT
    # the full stem population (the probe converted all of them), so the
    # next batch sees prev_converted != None
    assert ctx.cur_converted == set(ctx.stem_status)


def test_find_bad_apples_all_cpp_isolates_bad_stems(tmp_path):
    root = tmp_path / "dummy"
    bad = [
        "Source/f020.f90",
        "Source/f021.f90",
        "Source/f022.f90",
    ]
    generate_dummy_project(root, n_files=200, bad_stems=bad)

    ctx = _ctx(root)
    sig = run_flow(ctx, bm.bisect_flow(ctx))

    # fix=False → nothing is in the fix target: every bad apple falls back
    # to Fortran (its .cpp retired) and the final probe stays green.
    assert sig == NEXT
    state = _state(root)
    assert all(v == "PASS" for v in state.values())
    # The retired stems' .cpp are gone; every other stem keeps its .cpp.
    for key in bad:
        stem = Path(key).stem
        assert not (root / "cpp_candidates" / "Source" /
                    f"{stem}.cpp").exists()
    kept = [k for k in state if k not in bad]
    assert all((root / "cpp_candidates" / "Source" /
                f"{Path(k).stem}.cpp").exists() for k in kept)


def test_find_bad_apples_fix_then_final_probe_passes(tmp_path, monkeypatch):
    root = tmp_path / "dummy"
    bad = ["Source/f020.f90", "Source/f021.f90"]
    generate_dummy_project(root, n_files=200, bad_stems=bad)

    ctx = _ctx(root)
    ctx.args.fix = True

    def fake_fix(c, key):
        # A fix must make the build pass again, and the fault IS a source that
        # does not compile: the conversion output for *key*.  Rewriting only
        # `dummy_faults.json` was enough while the fixture drove a stub
        # builder that read that file; under a real build the stem is
        # recompiled, fails again, and the flow re-fixes it forever.
        faults_path = root / "dummy_faults.json"
        data = json.loads(faults_path.read_text())
        data["bad"] = [s for s in data.get("bad", []) if s != key]
        faults_path.write_text(json.dumps(data))
        sub, name = key.split("/", 1)
        cpp = root / "cpp_candidates" / sub / (Path(name).stem + ".cpp")
        if cpp.exists():
            cpp.write_text("// dummy cpp\n")
        c.stem_status[key] = "WIP"
        return "done"

    monkeypatch.setattr(bm, "_fix_bad_stem", fake_fix)
    sig = run_flow(ctx, bm.bisect_flow(ctx))

    assert sig == NEXT
    state = _state(root)
    # n_files + 1: the fixture also emits the PROGRAM unit an executable needs.
    assert len(state) == 201
    assert all(v == "PASS" for v in state.values())


def test_find_bad_apples_syncs_state_as_it_progresses(tmp_path):
    root = tmp_path / "dummy"
    bad = ["Source/f020.f90"]
    generate_dummy_project(root, n_files=200, bad_stems=bad)

    ctx = _ctx(root)
    sig = run_flow(ctx, bm.bisect_flow(ctx))

    assert sig == NEXT
    state = _state(root)
    # The bad apple fell back to Fortran (PASS) rather than staying a
    # failure; everything else was proven clean during the layered DFS and
    # must have been synced to PASS.
    assert all(v == "PASS" for v in state.values())
    assert not (root / "cpp_candidates" / "Source" /
                "f020.cpp").exists()


def test_stale_module_purge_is_invoked_by_flow(tmp_path, monkeypatch):
    root = tmp_path / "dummy"
    generate_dummy_project(root, n_files=200)

    ctx = _ctx(root)
    calls = []

    def spy_purge(c):
        calls.append(1)

    monkeypatch.setattr(build, "_purge_stale_module_files", spy_purge)
    run_flow(ctx, bm.bisect_flow(ctx))

    # The first all-C++ probe plus the final probe both go through
    # build_and_bench, which owns stale-.mod purging.
    assert calls


def test_dependency_gate_blocks_producer_until_consumers_pass(tmp_path):
    # A small hand-built dependency graph is clearer than deriving one from
    # the generated fixture.  The production indexer is still exercised.
    from edd import dependency

    cpp = tmp_path / "cpp_candidates"
    parse_json = cpp / ".f2c_work" / "parse.json"
    parse_json.parent.mkdir(parents=True)
    parse_json.write_text(json.dumps({"files": [
        {
            "source_path": str(tmp_path / "consumer" / "a.f"),
            "units": [{
                "__type__": "Subroutine",
                "name": "a",
                "body": [{"__type__": "UseStmt", "module_name": "B"}],
            }],
        },
        {
            "source_path": str(tmp_path / "producer" / "b.f90"),
            "units": [{"__type__": "Module", "name": "B", "body": []}],
        },
    ]}))

    statuses = {"consumer/a.f": "TODO", "producer/b.f90": "TODO"}
    deps = dependency.build_index(cpp, statuses, [], {})
    assert not deps.producer_ready("producer/b.f90", statuses)

    statuses["consumer/a.f"] = "PASS"
    assert deps.producer_ready("producer/b.f90", statuses)


def test_bisect_seed_promote_roundtrip_respects_module_dependencies(tmp_path):
    """Seed/promote round-trip with a producer that is not dependency-closed.

    ``bisect_seed`` must treat the producer as clean, but ``bisect_promote``
    must demote it to TODO because one of its Fortran consumers is still
    suspect.  This exercises both CLI scripts and the shared dependency
    authority end-to-end.
    """
    root = tmp_path / "dummy"
    generate_dummy_project(root, n_files=40)

    producer = "Source/f000.f90"
    consumer = "Source/f005.f90"
    plain = "Source/f006.f90"
    state = {
        "stem_status": {
            producer: "PASS",
            consumer: "TODO",
            plain: "PASS",
        },
        "updated": "dummy",
    }
    (root / "f2c_state.json").write_text(json.dumps(state, indent=2))

    ckpt = root / "bisect_ckpt.json"
    seed = subprocess.run(
        [sys.executable, str(SEED_SCRIPT),
         "--state", str(root / "f2c_state.json"),
         "--ckpt", str(ckpt)],
        capture_output=True, text=True, cwd=PROJECT_ROOT,
    )
    assert seed.returncode == 0, seed.stderr
    seeded = json.loads(ckpt.read_text())
    assert set(seeded["clean"]) == {plain, producer}
    assert set(seeded["suspect"]) == {consumer}

    out_state = root / "promoted_state.json"
    promoted = subprocess.run(
        [sys.executable, str(PROMOTE_SCRIPT),
         "--ckpt", str(ckpt),
         "--state", str(out_state)],
        capture_output=True, text=True, cwd=PROJECT_ROOT,
    )
    assert promoted.returncode == 0, promoted.stderr
    final = json.loads(out_state.read_text())["stem_status"]
    assert final[plain] == "PASS"
    assert final[consumer] == "TODO"
    assert final[producer] == "TODO"


def test_full_cpp_sweep_repairs_bad_stems_with_dummy_fix(tmp_path, monkeypatch):
    """Run ``full_cpp_sweep.main`` against the dummy project.

    The real sweep loop, backup/sync logic, and dummy mixed build all run.
    Only the external agent fix is replaced by a deterministic dummy fix that
    removes one bad stem per sweep round.
    """
    root = tmp_path / "dummy"
    bad = ["Source/f020.f90", "Source/f021.f90"]
    generate_dummy_project(root, n_files=40, bad_stems=bad)

    import full_cpp_sweep as sweep

    monkeypatch.setattr(sweep.log, "install_tee", lambda p: None)
    monkeypatch.setattr(
        sweep.reconcile, "check_and_reconcile", lambda ctx: False)

    def dummy_fix(ctx, build_output, fail_status):
        # Repairs one stem per round, and the repair is a SOURCE repair: the
        # fault is a conversion output that does not compile, so rewriting the
        # faults file alone leaves the build red and the sweep burns its
        # iteration budget.
        faults_path = root / "dummy_faults.json"
        data = json.loads(faults_path.read_text())
        remaining = data.get("bad", [])
        if remaining:
            fixed = remaining[0]
            data["bad"] = remaining[1:]
            faults_path.write_text(json.dumps(data))
            sub, name = fixed.split("/", 1)
            cpp = root / "cpp_candidates" / sub / (Path(name).stem + ".cpp")
            if cpp.exists():
                cpp.write_text("// dummy cpp\n")
        return "done" if data["bad"] else "retry"

    monkeypatch.setattr(sweep, "_run_baseline_fix", dummy_fix)
    monkeypatch.setattr(
        sys, "argv",
        ["full_cpp_sweep.py", "-c", str(root / "dummy.json"),
         "--all-pass", "--max-iterations", "10"],
    )
    assert sweep.main() == 0

    state = json.loads((root / "f2c_state.json").read_text())["stem_status"]
    assert all(v == "PASS" for v in state.values())
    assert (root / sweep.BACKUP_SUFFIX).exists()


def test_edd_loop_advances_dependency_ready_stem_first(tmp_path, monkeypatch):
    """Run the EDD flow with the dummy project.

    The only external side effects stubbed are git critical-path validation,
    log/build-test-dir cleanup, and cpp_candidates staleness reconciliation.
    Everything else (state load, dependency ordering, baseline build,
    benchmark, WIP selection, mixed build, PASS application) is the real
    control flow.
    """
    root = tmp_path / "dummy"
    generate_dummy_project(root, n_files=40)
    ctx = _ctx(root)
    ctx.args.all_cpp = False  # _Args defaults all_cpp=True for the
                              # find_bad_apples tests; the EDD loop's normal
                              # (mode=resume/reset) flow is all_cpp False.
    ctx.args.advance = 1

    monkeypatch.setattr(edd_mods, "edd_git_critical", lambda c: NEXT)
    monkeypatch.setattr(edd_mods, "edd_prepare", lambda c: NEXT)
    monkeypatch.setattr(
        edd_mods.reconcile, "check_and_reconcile", lambda c: False)

    sig = run_flow(ctx, edd_mods.edd_flow(ctx))
    assert sig == EXIT

    state = json.loads((root / "f2c_state.json").read_text())["stem_status"]
    passed = {k for k, v in state.items() if v == st.STATE_PASS}
    assert len(passed) == 1
    producers = {
        "Source/f000.f90", "Source/f001.f90", "Source/f002.f90",
        "Source/f003.f90", "Source/f004.f90",
    }
    assert not (passed & producers)


def test_edd_loop_allcpp_green_baseline_exits_all_pass(tmp_path, monkeypatch):
    """mode=allcpp: every stem starts PASS, so the baseline builds +
    benchmarks the WHOLE tree as C++.  A green full-C++ baseline is the pass
    signal — advance_next finds no TODO stem, the loop exits, and every stem
    stays PASS (the fast pure-C++ regression check)."""
    root = tmp_path / "dummy"
    generate_dummy_project(root, n_files=12)
    ctx = _ctx(root)
    ctx.args.all_cpp = True

    monkeypatch.setattr(edd_mods, "edd_git_critical", lambda c: NEXT)
    monkeypatch.setattr(edd_mods, "edd_prepare", lambda c: NEXT)
    monkeypatch.setattr(
        edd_mods.reconcile, "check_and_reconcile", lambda c: False)

    sig = run_flow(ctx, edd_mods.edd_flow(ctx))
    assert sig == EXIT

    state = json.loads((root / "f2c_state.json").read_text())["stem_status"]
    passed = {k for k, v in state.items() if v == st.STATE_PASS}
    # allcpp on a clean dummy (every stem converts + benchmarks correctly)
    # must leave the whole project PASS — the full-C++ regression is green.
    assert len(passed) == len(state)
    assert all((root / "cpp_candidates" / "Source" /
                f"{Path(k).stem}.cpp").exists() for k in state)
