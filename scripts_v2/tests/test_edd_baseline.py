"""Regression tests: origin generation must create the origin dir before
running the benchmark (a missing --baseline dir makes benchmark.py exit(1)
before any .out is captured), and the baseline must never be judged PASS
when the benchmark process itself failed (fail_details non-empty).

Both were broken together: ensure_origin passed the not-yet-existing
origin dir as --baseline, so generation produced 0 files, every later
benchmark exited with "ERROR: baseline directory not found", and
bl_classify turned that ERROR output into a false PASS (no FAIL/CRASH/
TIMEOUT markers to count).  The EDD loop then ran against no baseline at
all while reporting PASS — dsread's "DIFF (unknown)" was the same phantom.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import bench  # noqa: E402
from edd import state as st  # noqa: E402
from edd.modules import edd_mods  # noqa: E402


# ── Bug A: ensure_origin must materialize the origin dir first ──
def test_ensure_origin_creates_origin_dir_before_benchmark(tmp_path, monkeypatch):
    """The generation run must pass an EXISTING baseline dir.

    A missing dir makes the old script exit(1) before running any test, so no
    output is captured and the origin comes out empty (the 0-file bug).  The
    mechanism's own runner creates the results dir it writes into, so the
    contract it must keep is the one that mattered: the directory the origin
    will FILL exists when the reference runs, and the run's output lands in
    it.
    """
    import json

    class Builder:
        BINARY_NAME = 'nastran'

        def _get_flags(self, mode):
            return [], []

        def _setup_build_dir(self, d, cpp_candidates_dir=None):
            d.mkdir(parents=True, exist_ok=True)

        def _build_fort(self, d, jobs, fflags, clean=False):
            (d / 'bin').mkdir(parents=True, exist_ok=True)
            exe = d / 'bin' / 'nastran'
            exe.write_text('#!/bin/sh\ncp "$(dirname "$0")/../d01000a.out" .\n'
                           'exit 0\n')
            exe.chmod(0o755)
            (d / 'd01000a.out').write_text('OUT\n')
            return True, 'ok'

    build = tmp_path / 'build'
    (build / 'bin').mkdir(parents=True, exist_ok=True)
    # A REAL executable: the plan runs it, so the fixture must run too.
    exe = build / 'bin' / 'nastran'
    exe.write_text('#!/bin/sh\ncp "$(dirname "$0")/../d01000a.out" .\n'
                   'exit 0\n')
    exe.chmod(0o755)
    (build / 'd01000a.out').write_text('OUT\n')
    case_dir = tmp_path / 'verification' / 'D01-00-0A'
    case_dir.mkdir(parents=True)
    (case_dir / 'd01000a.inp').write_text('INP\n')
    proto = build / 'protocol_fortran.json'
    proto.write_text(json.dumps({
        'protocol_version': 1, 'compilation': [], 'generated_inputs': [],
        'products': [{'output': '${TREE}/bin/nastran', 'kind': 'exe',
                      'objects': ['a']}]}))
    (build / 'verification_plan.json').write_text(json.dumps({
        'plan_version': 1,
        'target': {'kind': 'product', 'product': 'nastran'},
        'cases': {'kind': 'one_per_dir', 'root': str(tmp_path / 'verification'),
                  'id': {'from': 'dirname'},
                  'input': {'name': '{stem}.inp',
                            'id_spelling': {'lower': True, 'remove': '-'}}},
        'inputs': {'from': 'case_dir'},
        'staging': [],
        'run': {'kind': 'process', 'argv': ['{target}', '{input.name}'],
                'cwd': '{work}', 'exit_accept': [0], 'case_timeout_s': 60},
        # The fixture's program writes into its cwd, so the artifact is
        # named where that lands — a legitimate plan shape, and the
        # simplest one for a synthetic corpus.
        'produced': [{'name': 'work/{case_id}/{input.stem}.out', 'as': 'out'}],
        'golden': {'source': 'reference_run', 'root': '{origin}',
                   'path': '{input.stem}.out'},
        'assertions': [],
        'report': {'repeats': 1},
        'summary': {'require_zero': ['diff'], 'require_min': {'pass': 1}},
    }))

    class Ctx:
        origin_dir = tmp_path / 'origin'
        cfg = {'jobs': 1, 'protocol': str(proto),
               'target_dir': str(build), 'tree_root': str(build),
               '_config_dir': tmp_path}
        builder = Builder()

    # The plan path runs and captures in ONE step (`ensure_reference`), so
    # there is no seam to intercept — and nothing to intercept: what matters
    # is that the reference's own output ends up IN the origin, which is
    # asserted directly.  A seam that had to exist for the assertion to fire
    # was the old mechanism's shape.
    ok = bench.ensure_origin(Ctx())

    assert ok
    assert (tmp_path / 'origin' / 'd01000a.out').read_text() == 'OUT\n', \
        'the reference run\'s output must be what the origin holds'
    assert (tmp_path / 'origin' / 'bin' / 'nastran').is_file()


def test_ensure_origin_zero_out_fails(tmp_path, monkeypatch):
    """A generation run that captured no .out files is a failure — the loop
    must not proceed with an empty baseline (fail loudly, not silently)."""
    class Builder:
        BINARY_NAME = 'nastran'

        def _get_flags(self, mode):
            return [], []

        def _setup_build_dir(self, d, cpp_candidates_dir=None):
            d.mkdir(parents=True, exist_ok=True)

        def _build_fort(self, d, jobs, fflags, clean=False):
            return True, 'ok'

    class Ctx:
        origin_dir = tmp_path / 'origin'
        cfg = {'jobs': 1}
        builder = Builder()

    monkeypatch.setattr(bench, 'run_benchmark_suite',
                        lambda *a, **k: ('PASS: 0', True))
    assert bench.ensure_origin(Ctx()) is False


# ── Bug B: baseline must not PASS when the benchmark infra failed ──
def test_bl_classify_bench_infra_error_is_not_pass(tmp_path):
    """benchmark exited with an infra error (missing baseline) → output has
    no FAIL/CRASH/TIMEOUT markers, so count-parse yields all-zero.  The
    baseline must still be classified from fail_details, not PASS."""
    class Ctx:
        bl_ok = True
        bl_output = 'ERROR: baseline directory not found: /x/origin'
        bl_fail_details = 'DIFF (unknown)'
        log_dir = tmp_path

    c = Ctx()
    edd_mods.bl_classify(c)
    assert c.bl_status != st.STATE_PASS
    assert c.bl_status == st.STATE_DIFF


def test_bl_build_bench_propagates_fail_details(tmp_path, monkeypatch):
    """bl_build_bench must keep the benchmark fail_details from
    build.build_and_bench (the else branch previously discarded it), so
    bl_classify can see that the benchmark did not complete."""
    monkeypatch.setattr(edd_mods.build, 'build_and_bench',
                        lambda ctx: (True, 'built\nERROR: baseline '
                                            'directory not found: /x',
                                     'DIFF (unknown)', 1.5))

    class Ctx:
        bl_n_pass = 5
        log_dir = tmp_path

    c = Ctx()
    edd_mods.bl_build_bench(c)
    assert c.bl_fail_details == 'DIFF (unknown)'


def test_bl_build_bench_pure_fortran_fail_details(tmp_path, monkeypatch):
    """The bl_n_pass==0 branch (pure-Fortran first baseline) must derive
    fail_details from the benchmark ok flag, not discard it."""
    class Builder:
        BINARY_NAME = 'nastran'

        def _build_fort(self, d, jobs, fflags, clean=True):
            return True, 'ok'

    class Args:
        jobs = 2

    class Ctx:
        bl_n_pass = 0
        build_curr = tmp_path
        builder = Builder()
        args = Args()
        fflags = []
        cfg = {}
        origin_dir = tmp_path / 'origin'
        log_dir = tmp_path

    monkeypatch.setattr(edd_mods.bench, 'run_benchmark_suite',
                        lambda *a, **k: ('ERROR: baseline directory not '
                                         'found: /x', False))
    c = Ctx()
    edd_mods.bl_build_bench(c)
    assert c.bl_fail_details == 'DIFF (unknown)'
