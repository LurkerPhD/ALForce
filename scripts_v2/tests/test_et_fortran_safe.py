"""Hard guard tests: gap tests that break the Fortran reference build are
rejected at extraction time (edd/modules/error_to_test_mods.py).

The CMake/ninja build preprocesses every .f with ``gfortran -cpp``, so a
``/*`` / ``*/`` byte sequence anywhere in a source file is treated as a C
comment opener/closer — a ``/*`` with no matching ``*/`` fails the Fortran
build with "unterminated comment" (the gap_blockdata_multiple_init
incident: a provenance comment citing ``dir/*.f``).  Legal Fortran never
contains ``/*``/``*/`` as a token sequence, so their presence is always a
defect in the extracted case.  This guard is HARD and agent-independent:
it inspects the files statically, so the extractor agent cannot "verify"
a case that cannot build.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.mod import FlowCtx, NEXT, RETRY  # noqa: E402
from edd.modules import error_to_test_mods as et  # noqa: E402


def _ctx(tmp_path, fake_args, et_tests, monkeypatch):
    monkeypatch.setattr(et, 'PROJECT_ROOT', tmp_path)
    ctx = FlowCtx(args=fake_args, root=tmp_path,
                  todo_path=tmp_path / 'todo_v2.md')
    ctx.et_tests = et_tests
    return ctx


def test_rejects_single_file_with_c_comment_open(tmp_path, fake_args,
                                                 monkeypatch):
    f = tmp_path / 'tests' / 'e2e_single' / 'gap_bad.f'
    f.parent.mkdir(parents=True)
    f.write_text('C Source: dir/*.f\n      PROGRAM MAIN\n      END\n')
    ctx = _ctx(tmp_path, fake_args,
               {'e2e_single': {'gap_bad': 'tests/e2e_single/gap_bad.f'}},
               monkeypatch)
    assert et.et_verify_fortran_safe(ctx) == RETRY


def test_rejects_multi_dir_file_with_c_comment_open(tmp_path, fake_args,
                                                    monkeypatch):
    d = tmp_path / 'tests' / 'e2e_multi' / 'gap_bad'
    d.mkdir(parents=True)
    (d / 'bd1.f').write_text('      BLOCK DATA BD1\n      END\n')
    (d / 'bd2.f').write_text('C note /*\n      PROGRAM MAIN\n      END\n')
    ctx = _ctx(tmp_path, fake_args,
               {'e2e_multi': {'gap_bad': 'tests/e2e_multi/gap_bad/'}},
               monkeypatch)
    assert et.et_verify_fortran_safe(ctx) == RETRY


def test_accepts_bare_star_slash(tmp_path, fake_args, monkeypatch):
    """A bare `*/` (e.g. a Hollerith DATA value `4H****`, as in the
    tracked test data_trans.f) is legal Fortran and does NOT break
    gfortran -cpp — it must not be rejected."""
    f = tmp_path / 'tests' / 'e2e_single' / 'gap_hollerith.f'
    f.parent.mkdir(parents=True)
    f.write_text('      PROGRAM MAIN\n'
                 '      Data STARS /4H****/\n'
                 '      PRINT *, STARS\n'
                 '      END\n')
    ctx = _ctx(tmp_path, fake_args,
               {'e2e_single': {'gap_hollerith':
                               'tests/e2e_single/gap_hollerith.f'}},
               monkeypatch)
    assert et.et_verify_fortran_safe(ctx) == NEXT


def test_accepts_clean_files(tmp_path, fake_args, monkeypatch):
    f = tmp_path / 'tests' / 'e2e_single' / 'gap_ok.f'
    f.parent.mkdir(parents=True)
    f.write_text('C Source: dir\n      PROGRAM MAIN\n      END\n')
    ctx = _ctx(tmp_path, fake_args,
               {'e2e_single': {'gap_ok': 'tests/e2e_single/gap_ok.f'}},
               monkeypatch)
    assert et.et_verify_fortran_safe(ctx) == NEXT


def test_accepts_unit_and_missing_file(tmp_path, fake_args, monkeypatch):
    """unit tests have no .f to scan; a stale path must not crash."""
    ctx = _ctx(tmp_path, fake_args,
               {'unit': {'test_gap_abc': 'tests/unit/test_gap_abc.py'}},
               monkeypatch)
    assert et.et_verify_fortran_safe(ctx) == NEXT
    ctx2 = _ctx(tmp_path, fake_args,
                {'e2e_single': {'gap_ghost': 'tests/e2e_single/gap_ghost.f'}},
                monkeypatch)
    assert et.et_verify_fortran_safe(ctx2) == NEXT


# ── Flow-level pinning: et_verify_fails rejects FORTRAN_BUILD_FAIL ──
# Even if the static scan misses an unknown build breaker, the real
# build-based gate (verify_test_fails → FORTRAN_BUILD_FAIL) must make the
# extraction node RETRY — never commit a case whose Fortran reference
# cannot build.


def _flow_ctx(tmp_path, fake_args, fmt, test_name, cpath):
    ctx = FlowCtx(args=fake_args, root=tmp_path,
                  todo_path=tmp_path / 'todo_v2.md')
    ctx.et_tests = {fmt: {test_name: cpath}}
    return ctx


def test_et_verify_fails_retries_on_fortran_build_fail(
        tmp_path, fake_args, monkeypatch):
    """verify_test_fails=False (FORTRAN_BUILD_FAIL) ⇒ RETRY, no commit."""
    monkeypatch.setattr(et.verify, 'verify_test_fails',
                        lambda *a, **k: False)
    monkeypatch.setattr(et.verify, 'verify_test_passes_fortran',
                        lambda *a, **k: True)
    ctx = _flow_ctx(tmp_path, fake_args, 'e2e_single', 'gap_bad',
                    'tests/e2e_single/gap_bad.f')
    assert et.et_verify_fails(ctx) == RETRY


def test_et_verify_fails_next_on_valid_gap(tmp_path, fake_args, monkeypatch):
    """A legal gap (alforce fails, Fortran builds) passes the node."""
    monkeypatch.setattr(et.verify, 'verify_test_fails',
                        lambda *a, **k: True)
    monkeypatch.setattr(et.verify, 'verify_test_passes_fortran',
                        lambda *a, **k: True)
    ctx = _flow_ctx(tmp_path, fake_args, 'e2e_single', 'gap_ok',
                    'tests/e2e_single/gap_ok.f')
    assert et.et_verify_fails(ctx) == NEXT


def test_et_verify_fails_rejects_missing_fortran_binary(
        tmp_path, fake_args, monkeypatch):
    """alforce fails but no Fortran baseline ⇒ RETRY (false positive)."""
    monkeypatch.setattr(et.verify, 'verify_test_fails',
                        lambda *a, **k: True)
    monkeypatch.setattr(et.verify, 'verify_test_passes_fortran',
                        lambda *a, **k: False)
    ctx = _flow_ctx(tmp_path, fake_args, 'e2e_single', 'gap_no_base',
                    'tests/e2e_single/gap_no_base.f')
    assert et.et_verify_fails(ctx) == RETRY
