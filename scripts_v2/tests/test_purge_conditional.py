"""Unit tests for Q4: conditional purge + configure-skip fingerprint.

Run:  python3 -m pytest scripts_v2/tests/ -q
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test  # noqa: E402  (scripts_v2/test.py — purge_build_dirs etc.)


def test_test_list_changed_missing_snapshot(tmp_path):
    """A build dir with no snapshot is treated as stale (must rebuild)."""
    assert test._test_list_changed(tmp_path / 'bd', ['a', 'b'])


def test_test_list_changed_same_set(tmp_path):
    bd = tmp_path / 'bd'
    bd.mkdir()
    (bd / test._TEST_LIST_SNAPSHOT).write_text('a\nb\n', encoding='utf-8')
    assert not test._test_list_changed(bd, ['a', 'b'])
    assert not test._test_list_changed(bd, ['b', 'a'])  # order-insensitive


def test_test_list_changed_diff_set(tmp_path):
    bd = tmp_path / 'bd'
    bd.mkdir()
    (bd / test._TEST_LIST_SNAPSHOT).write_text('a\nb\n', encoding='utf-8')
    assert test._test_list_changed(bd, ['a'])  # removed test
    assert test._test_list_changed(bd, ['a', 'b', 'c'])  # added test
