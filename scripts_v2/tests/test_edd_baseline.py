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
    """The generation run must pass an EXISTING baseline dir to benchmark.
    A missing dir makes benchmark.py exit(1) before running any test, so no
    .out is captured and origin comes out empty (the 0-file bug)."""
    class Builder:
        BINARY_NAME = 'nastran'

        def _get_flags(self, mode):
            return [], []

        def _setup_build_dir(self, d, cpp_candidates_dir=None):
            d.mkdir(parents=True, exist_ok=True)

        def _build_fort(self, d, jobs, fflags, clean=False):
            (d / 'bin').mkdir(parents=True, exist_ok=True)
            (d / 'bin' / 'nastran').write_text('exe')
            return True, 'ok'

    class Ctx:
        origin_dir = tmp_path / 'origin'
        cfg = {'jobs': 1}
        builder = Builder()

    seen = {}

    def fake_run(exe_path, origin_dir=None, timeout=1800, cfg=None,
                 keep_going=False, build_dir=None):
        seen['origin_exists'] = Path(origin_dir).is_dir()
        if not seen['origin_exists']:
            return ('ERROR: baseline directory not found: '
                    f'{origin_dir}', False)
        res = Path(exe_path).parent.parent / 'benchmark_results'
        (res / 'D11-01-1A').mkdir(parents=True, exist_ok=True)
        (res / 'D11-01-1A' / 'D11-01-1A.out').write_text('{}')
        return 'PASS: 1', True

    monkeypatch.setattr(bench, 'run_benchmark_suite', fake_run)
    ok = bench.ensure_origin(Ctx())
    assert ok
    assert seen['origin_exists']   # the regression: dir existed when benchmark ran
    assert (tmp_path / 'origin' / 'D11-01-1A' / 'D11-01-1A.out').exists()
    # the origin executable must be preserved alongside the .out baseline
    assert (tmp_path / 'origin' / 'bin' / 'nastran').read_text() == 'exe'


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
