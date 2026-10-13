"""Unit tests for the build-dir purge (atomic, --purge-only).

The conditional purge (and its `.test_list.snapshot` fingerprint) is gone: a
test-set change now regenerates the build dir through flow's configure
fingerprint, so a second staleness rule here would only be another way to be
wrong.  What remains is the `--purge` removal, whose whole point is that it is
ATOMIC — rename first, delete the renamed tree — so it can never leave a
partially deleted `build_test_v2_*` for the next run to trust.

Run:  python3 -m pytest scripts_v2/tests/ -q
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test  # noqa: E402  (scripts_v2/test.py — purge_build_dirs etc.)


def _fake_root(tmp_path, monkeypatch):
    """Point purge_build_dirs at a scratch root; return it."""
    monkeypatch.setattr(test, 'PROJECT_ROOT', tmp_path)
    return tmp_path


def test_purge_does_nothing_without_force(tmp_path, monkeypatch):
    """No --purge: a warm build dir is left alone (the flow reuses it)."""
    root = _fake_root(tmp_path, monkeypatch)
    bd = root / 'build_test_v2_i4_gfortran'
    bd.mkdir()
    (bd / 'build.ninja').write_text('x')
    test.purge_build_dirs(force=False)
    assert bd.is_dir() and (bd / 'build.ninja').exists()


def test_purge_force_removes_build_dirs(tmp_path, monkeypatch):
    """--purge removes the build dirs entirely."""
    root = _fake_root(tmp_path, monkeypatch)
    bd = root / 'build_test_v2_i4_ifort'
    bd.mkdir()
    (bd / 'build.ninja').write_text('x')
    test.purge_build_dirs(force=True)
    assert not bd.exists()
    assert list(root.glob('build_test_v2_*')) == []


def test_purge_sweeps_leftover_renamed_dirs(tmp_path, monkeypatch):
    """A `.purging-*` leftover is swept on EVERY run, force or not.

    That is the whole safety property: if a purge crashed mid-delete (or a
    writer held files inside), the rename already took the dir out of the
    canonical name, so the canonical name is never half-deleted — the leftover
    is inert, and the next run removes it.
    """
    root = _fake_root(tmp_path, monkeypatch)
    leftover = root / 'build_test_v2_i8_ifort.purging-999'
    leftover.mkdir()
    (leftover / 'junk').write_text('y')
    test.purge_build_dirs(force=False)
    assert not leftover.exists()
