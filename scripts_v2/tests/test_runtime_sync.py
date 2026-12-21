"""Tests for content-synced runtime header mirroring (E2)."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import time

SCRIPTS_V2 = Path(__file__).resolve().parents[1]
if str(SCRIPTS_V2) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_V2))

from flow.runtime_sync import main as runtime_sync_main, sync_runtime_headers  # noqa: E402


def _advance_mtime(path: Path) -> None:
    prev = path.stat().st_mtime_ns
    for _ in range(20):
        time.sleep(0.02)
        os.utime(path, None)
        if path.stat().st_mtime_ns > prev:
            return
    raise AssertionError(f'failed to advance mtime for {path}')


def test_initial_sync_copies_nested_headers(tmp_path: Path) -> None:
    src = tmp_path / 'src_runtime'
    (src / 'sub').mkdir(parents=True)
    (src / 'a.h').write_text('#pragma once\nint a = 1;\n', encoding='utf-8')
    (src / 'sub' / 'b.h').write_text('#pragma once\nint b = 2;\n', encoding='utf-8')
    (src / 'ignored.txt').write_text('not a header\n', encoding='utf-8')

    mirror = tmp_path / 'mirror'
    stats = sync_runtime_headers(src, mirror)

    assert stats.copied == 2
    assert stats.unchanged == 0
    assert stats.removed == 0
    assert stats.total == 2
    assert (mirror / 'runtime' / 'a.h').read_text(encoding='utf-8') == '#pragma once\nint a = 1;\n'
    assert (mirror / 'runtime' / 'sub' / 'b.h').read_text(encoding='utf-8') == '#pragma once\nint b = 2;\n'
    assert not (mirror / 'runtime' / 'ignored.txt').exists()


def test_unchanged_bytes_preserve_mtime_when_source_touched(tmp_path: Path) -> None:
    src = tmp_path / 'src_runtime'
    src.mkdir()
    a = src / 'a.h'
    a.write_text('#pragma once\nint a = 1;\n', encoding='utf-8')

    mirror = tmp_path / 'mirror'
    sync_runtime_headers(src, mirror)
    dst_a = mirror / 'runtime' / 'a.h'
    orig_mtime = dst_a.stat().st_mtime_ns

    _advance_mtime(a)
    stats = sync_runtime_headers(src, mirror)

    assert stats.copied == 0
    assert stats.unchanged == 1
    assert stats.removed == 0
    assert dst_a.stat().st_mtime_ns == orig_mtime


def test_one_byte_edit_updates_only_changed_header(tmp_path: Path) -> None:
    src = tmp_path / 'src_runtime'
    src.mkdir()
    a = src / 'a.h'
    b = src / 'b.h'
    a.write_text('#pragma once\nint a = 1;\n', encoding='utf-8')
    b.write_text('#pragma once\nint b = 2;\n', encoding='utf-8')

    mirror = tmp_path / 'mirror'
    sync_runtime_headers(src, mirror)
    dst_a = mirror / 'runtime' / 'a.h'
    dst_b = mirror / 'runtime' / 'b.h'
    mtime_a0 = dst_a.stat().st_mtime_ns
    mtime_b0 = dst_b.stat().st_mtime_ns

    time.sleep(0.02)
    a.write_text('#pragma once\nint a = 3;\n', encoding='utf-8')
    stats = sync_runtime_headers(src, mirror)

    assert stats.copied == 1
    assert stats.unchanged == 1
    assert stats.removed == 0
    assert dst_a.read_text(encoding='utf-8') == '#pragma once\nint a = 3;\n'
    assert dst_a.stat().st_mtime_ns > mtime_a0
    assert dst_b.stat().st_mtime_ns == mtime_b0


def test_deleted_header_is_pruned_with_empty_dirs(tmp_path: Path) -> None:
    src = tmp_path / 'src_runtime'
    (src / 'nested').mkdir(parents=True)
    keep = src / 'keep.h'
    drop = src / 'nested' / 'drop.h'
    keep.write_text('#pragma once\n', encoding='utf-8')
    drop.write_text('#pragma once\n', encoding='utf-8')

    mirror = tmp_path / 'mirror'
    sync_runtime_headers(src, mirror)
    assert (mirror / 'runtime' / 'nested' / 'drop.h').exists()

    drop.unlink()
    stats = sync_runtime_headers(src, mirror)

    assert stats.copied == 0
    assert stats.unchanged == 1
    assert stats.removed == 1
    assert not (mirror / 'runtime' / 'nested' / 'drop.h').exists()
    assert not (mirror / 'runtime' / 'nested').exists()
    assert (mirror / 'runtime' / 'keep.h').exists()


def test_cli_entry_point(tmp_path: Path) -> None:
    src = tmp_path / 'src_runtime'
    src.mkdir()
    (src / 'x.h').write_text('#pragma once\n', encoding='utf-8')
    mirror = tmp_path / 'mirror'

    assert runtime_sync_main([str(src), str(mirror)]) == 0
    assert (mirror / 'runtime' / 'x.h').exists()
