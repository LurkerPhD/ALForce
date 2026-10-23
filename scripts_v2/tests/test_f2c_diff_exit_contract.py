"""f2c_diff judge: what a test's exit status MEANS, and what is compared.

Two things are pinned here, and both were wrong in opposite directions.

1. A FORTRAN `STOP` IS NOT A CRASH.  `STOP 2345` terminates deliberately and
   exits 41; `STOP 'Break'` exits 0.  Treating any non-zero exit as a failure
   failed `stop_integer` / `f90_no_head_space` in all four configs.  So the
   expected exit status is PER TEST (default 0) and a test declares its own
   with an `F2C_EXPECT_EXIT n` marker in the source.

2. A CRASH IS STILL A FAILURE, and detection must not be loosened to get (1).
   A test that dies from a signal has NOT produced a record: its exit status is
   negative in Python (SIGABRT -> -6, SIGSEGV -> -11), and it can never equal
   an expected status, which is a non-negative integer.  That keeps the hole
   22613f33 closed — two crashes can no longer compare as equal, whatever the
   marker says.

3. stderr IS NOT PART OF THE RECORD.  It is a compiler/runtime implementation
   detail: for `STOP 2345` gfortran writes "STOP 2345" and ifort writes "2345".
   Comparing it would demand that alforce reproduce gfortran's stderr byte for
   byte, and would let two different crashes compare equal when their messages
   resemble each other.  stdout is the record.
"""

import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'util'))

import f2c_diff  # noqa: E402


def _script(tmp_path: Path, name: str, body: str) -> str:
    """A tiny executable that behaves like a test program: stdout, stderr, exit."""
    p = tmp_path / name
    p.write_text('#!/bin/sh\n' + body + '\n')
    p.chmod(p.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    return str(p)


@pytest.fixture
def prog(tmp_path):
    return lambda name, body: _script(tmp_path, name, body)


def test_a_declared_nonzero_exit_is_a_pass(prog):
    """`STOP 2345` -> exit 41.  The test declares it; that is a pass."""
    exe = prog('stop41', 'echo "iteration 1"\necho "STOP 2345" >&2\nexit 41')
    ok, out = f2c_diff.run_exe(exe, expect=41)
    assert ok, f'a declared exit status must pass, got {out!r}'
    assert out == 'iteration 1\n', 'stdout is the record'


def test_a_nonzero_exit_without_a_declaration_still_fails(prog):
    """The default is 0: an undeclared non-zero exit is a real failure."""
    exe = prog('boom', 'echo "some output"\nexit 1')
    ok, detail = f2c_diff.run_exe(exe)
    assert not ok, 'a non-zero exit with no F2C_EXPECT_EXIT must still fail'
    assert '1' in detail


def test_a_signal_death_fails_whatever_the_marker_says(prog):
    """A crash produces no record.  -6 can never equal a declared status."""
    exe = prog('crash', 'echo "partial output"\nkill -ABRT $$')
    for expect in (0, 41, 134):
        ok, detail = f2c_diff.run_exe(exe, expect=expect)
        assert not ok, (
            f'a program killed by a signal must fail even with expect={expect}; '
            f'otherwise two similar crashes compare as equal again')
        assert 'signal' in detail.lower(), detail


def test_stderr_is_not_part_of_the_record(prog):
    """Two programs differing only in stderr compare as the same record."""
    a = prog('a', 'echo "value 1"\necho "noise A" >&2\nexit 0')
    b = prog('b', 'echo "value 1"\necho "completely different noise" >&2\nexit 0')
    ok_a, out_a = f2c_diff.run_exe(a)
    ok_b, out_b = f2c_diff.run_exe(b)
    assert ok_a and ok_b
    assert out_a == out_b == 'value 1\n', (
        'stderr must not enter the compared text; it differs per compiler '
        '(gfortran "STOP 2345" vs ifort "2345") and per crash message')


# ── the marker is how a test declares its expectation ────────────────────
#
# The marker is read from the tree the runner is pointed at, so each case here
# builds its own tree rather than depending on a named corpus file existing in
# tests/e2e_single: that directory holds only the cases currently being fixed
# (a green one is parked out of it), and an assertion that a particular case is
# red is an assertion about the tree's contents, not about this reader.

def _tree(tmp_path, body, stem='probe'):
    root = tmp_path / 'tests' / 'e2e_single'
    root.mkdir(parents=True, exist_ok=True)
    (root / f'{stem}.f90').write_text(body)
    return str(tmp_path)


def test_the_marker_is_read_from_the_test_source(tmp_path, monkeypatch):
    """`F2C_EXPECT_EXIT n` in the source is the test's own assertion."""
    monkeypatch.setattr(f2c_diff, '_test_dir',
                        lambda: _tree(tmp_path, '! F2C_EXPECT_EXIT 41\n'))
    monkeypatch.setattr(f2c_diff, '_ARGS_EXPECT_EXIT', None)
    assert f2c_diff.read_expected_exit('probe') == 41


def test_a_test_without_a_marker_expects_zero(tmp_path, monkeypatch):
    """Default 0: an ordinary test asserts a clean exit."""
    monkeypatch.setattr(f2c_diff, '_test_dir',
                        lambda: _tree(tmp_path, 'program p\nend program\n'))
    monkeypatch.setattr(f2c_diff, '_ARGS_EXPECT_EXIT', None)
    assert f2c_diff.read_expected_exit('probe') == 0


def test_a_test_that_stops_cleanly_needs_no_marker(tmp_path, monkeypatch):
    """`STOP 'Break'` exits 0, so it declares nothing and still passes."""
    monkeypatch.setattr(f2c_diff, '_test_dir',
                        lambda: _tree(tmp_path, "stop 'Break'\n"))
    monkeypatch.setattr(f2c_diff, '_ARGS_EXPECT_EXIT', None)
    assert f2c_diff.read_expected_exit('probe') == 0


# ── 5. A PROCESSOR-DEPENDENT VALUE GETS A COMPILER KEY ───────────────────
#
# Fortran only RECOMMENDS a process exit status (F2018 5.3.3, 11.4): an integer
# stop-code should become the status, character/absent stop-codes and
# end-program should be zero, and ERROR STOP — with every other error
# termination — should be a "processor-dependent nonzero value".  The number is
# therefore genuinely different between conforming compilers (measured: 2 under
# gfortran, 24 under ifort for the same runtime error), so an assertion about
# such a case must be able to name the compiler it is asserting for.

def _marker(tmp_path, body):
    """Point the reader at a test tree holding one source with *body*."""
    d = tmp_path / 'tests' / 'e2e_single'
    d.mkdir(parents=True, exist_ok=True)
    (d / 'keyed.f90').write_text(body)
    return str(tmp_path)


def test_a_compiler_key_beats_an_unkeyed_marker(tmp_path, monkeypatch):
    """`(gfortran) 0` wins over the generic value when gfortran is asked for."""
    monkeypatch.setattr(f2c_diff, '_test_dir',
                        lambda: _marker(tmp_path,
                                        '! F2C_EXPECT_EXIT 33\n'
                                        '! F2C_EXPECT_EXIT(gfortran) 0\n'))
    monkeypatch.setattr(f2c_diff, '_ARGS_EXPECT_EXIT', None)
    assert f2c_diff.read_expected_exit('keyed', 'gfortran') == 0
    assert f2c_diff.read_expected_exit('keyed', 'ifort') == 33


def test_a_compiler_key_alone_leaves_other_compilers_on_the_default(
        tmp_path, monkeypatch):
    """A marker for one compiler says nothing about the others."""
    monkeypatch.setattr(f2c_diff, '_test_dir',
                        lambda: _marker(tmp_path,
                                        '! F2C_EXPECT_EXIT(gfortran) 0\n'))
    monkeypatch.setattr(f2c_diff, '_ARGS_EXPECT_EXIT', None)
    assert f2c_diff.read_expected_exit('keyed', 'gfortran') == 0
    assert f2c_diff.declared_exit('keyed', 'ifort') is None, (
        'an unkeyed default would silently apply gfortran\'s assertion to ifort')


def test_the_compiler_name_is_matched_case_insensitively(tmp_path, monkeypatch):
    """The config spells it `gfortran`; a marker may spell it either way."""
    monkeypatch.setattr(f2c_diff, '_test_dir',
                        lambda: _marker(tmp_path,
                                        '! F2C_EXPECT_EXIT(GFORTRAN) 7\n'))
    monkeypatch.setattr(f2c_diff, '_ARGS_EXPECT_EXIT', None)
    assert f2c_diff.read_expected_exit('keyed', 'gfortran') == 7


# ── a stale cache must not be able to hold a test broken ─────────────────
# The cache is written only on PASS, so a cache that is stale in a way the
# content check cannot see (written under the old judge, which folded the
# reference's stderr into the record) can never self-correct: its staleness
# IS the mismatch that prevents the PASS that would rewrite it.

def test_a_stale_cache_falls_back_to_a_fresh_reference(tmp_path, monkeypatch):
    """A cache whose content no longer matches must not fail the test.

    The reference is re-run and the fresh record is what the C++ side is
    compared against, and what the cache is rewritten with.
    """
    cpp = tmp_path / 'cpp'
    cpp.write_text('#!/bin/sh\necho "iteration 1"\nexit 41\n')
    ref = tmp_path / 'ref'
    ref.write_text('#!/bin/sh\necho "iteration 1"\nexit 41\n')
    for f in (cpp, ref):
        f.chmod(0o755)
    cache = tmp_path / 'stale.txt'
    cache.write_text('iteration 1\nSTOP 2345\n')   # stale: holds old stderr

    monkeypatch.setattr(f2c_diff, 'resolve_cpp_exe', lambda n: str(cpp))
    monkeypatch.setattr(f2c_diff, 'resolve_fort_exe', lambda n, fc: str(ref))
    monkeypatch.setattr(f2c_diff, '_cache_txt_path', lambda n, fc, s: str(cache))
    monkeypatch.setattr(f2c_diff, 'read_expected_exit', lambda n, fc=None: 41)
    monkeypatch.setattr(sys, 'argv',
                        ['f2c_diff.py', '--name', 'x', '--fc', 'gfortran'])

    with pytest.raises(SystemExit) as e:
        f2c_diff.main()
    assert e.value.code == 0, 'a stale cache must not fail a passing test'
    assert cache.read_text() == 'iteration 1\n', (
        'the cache must be rewritten from the fresh reference, dropping the '
        'stderr the old judge folded in')


def test_a_genuine_mismatch_still_fails_with_a_fresh_reference(tmp_path, monkeypatch):
    """The fallback must not turn a real difference into a pass."""
    cpp = tmp_path / 'cpp'
    cpp.write_text('#!/bin/sh\necho "wrong"\nexit 0\n')
    ref = tmp_path / 'ref'
    ref.write_text('#!/bin/sh\necho "right"\nexit 0\n')
    for f in (cpp, ref):
        f.chmod(0o755)
    cache = tmp_path / 'stale.txt'
    cache.write_text('right\n')

    monkeypatch.setattr(f2c_diff, 'resolve_cpp_exe', lambda n: str(cpp))
    monkeypatch.setattr(f2c_diff, 'resolve_fort_exe', lambda n, fc: str(ref))
    monkeypatch.setattr(f2c_diff, '_cache_txt_path', lambda n, fc, s: str(cache))
    monkeypatch.setattr(f2c_diff, 'read_expected_exit', lambda n, fc=None: 0)
    monkeypatch.setattr(f2c_diff, 'save_diff', lambda *a, **k: None)
    monkeypatch.setattr(sys, 'argv',
                        ['f2c_diff.py', '--name', 'x', '--fc', 'gfortran'])

    with pytest.raises(SystemExit) as e:
        f2c_diff.main()
    assert e.value.code != 0, 'a real difference must still fail'


# ── 4. A declared status compares ZERO / NON-ZERO ────────────────────────
#
# A RUNTIME ERROR's exit status is the native runtime's property, not the
# language's.  An unterminated list-directed READ against end-of-file exits 2
# under gfortran and 24 under ifort (both measured, stable across i4/i8), and
# the status IS the assertion for that shape: the pre-fix runtime returned
# iostat = -1 instead of terminating, which made the `cget36`/`cget38` shape
# loop on exhausted input and write 2.5 GB of XERBLA output.  Pinning one
# literal would fail the reference build itself under the other compiler, so a
# declared expectation means "non-zero" rather than "exactly this value".


def test_a_declared_nonzero_status_accepts_any_nonzero(tmp_path):
    """gfortran exits 2 and ifort exits 24 for the same runtime error."""
    exe = _script(tmp_path, 'exe', 'exit 24')
    ok, out = f2c_diff.run_exe(exe, expect=2)
    assert ok, 'a different non-zero status is still the same assertion'


def test_a_declared_nonzero_status_rejects_a_clean_exit(tmp_path):
    """The reverse direction: a clean exit must not satisfy it."""
    exe = _script(tmp_path, 'exe', 'exit 0')
    ok, out = f2c_diff.run_exe(exe, expect=2)
    assert not ok, 'a clean exit must not pass a test that asserts a failure'
    assert 'expected 2' in out


def test_a_declared_zero_status_still_rejects_nonzero(tmp_path):
    """The default (no marker) keeps its exact meaning: anything non-zero fails."""
    exe = _script(tmp_path, 'exe', 'exit 3')
    ok, out = f2c_diff.run_exe(exe, expect=0)
    assert not ok, 'an undeclared non-zero exit is still a failure'


def test_a_crash_is_never_a_pass_whatever_is_declared(tmp_path):
    """A signal death has no record and must not compare as equal (22613f33)."""
    exe = _script(tmp_path, 'exe', 'kill -ABRT $$')
    ok, out = f2c_diff.run_exe(exe, expect=2)
    assert not ok, 'a crash must never satisfy a declared status'
    assert 'signal' in out
