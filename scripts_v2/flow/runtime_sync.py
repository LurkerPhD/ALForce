#!/usr/bin/env python3
"""Content-synced mirror for ``src/alforce/runtime/*.h``.

Mirrors runtime headers into ``<build_dir>/_runtime_mirror/runtime/`` so Ninja
tracks header freshness by **content** instead of source-tree mtimes.  Branch
switches, rebases, and merges that rewrite unchanged headers with newer mtimes
preserve the mirrored files' timestamps and avoid spurious full C++ rebuilds,
while any 1-byte content edit or deletion updates/prunes the mirror atomically.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
from typing import Sequence


@dataclass(frozen=True)
class SyncStats:
    """Summary counters returned by :func:`sync_runtime_headers`."""

    copied: int
    unchanged: int
    removed: int

    @property
    def total(self) -> int:
        return self.copied + self.unchanged


def _is_skipped_part(part: str) -> bool:
    return part == '__pycache__' or part.startswith('.')


def sync_runtime_headers(src_runtime: Path, mirror_root: Path) -> SyncStats:
    """Mirror ``*.h`` files from *src_runtime* into ``mirror_root / 'runtime'``.

    Byte-identical destination files are left untouched so their ``st_mtime_ns``
    is preserved.  Modified or missing files are written via a sibling temp file
    and atomically replaced with ``os.replace``.  Stale headers no longer in
    *src_runtime* are removed along with any empty directories they leave behind.
    """
    src_runtime = Path(src_runtime)
    dst_runtime = Path(mirror_root) / 'runtime'
    if not src_runtime.is_dir():
        raise FileNotFoundError(f'runtime header source directory not found: {src_runtime}')

    dst_runtime.mkdir(parents=True, exist_ok=True)
    copied = 0
    unchanged = 0
    removed = 0
    live_rel: set[Path] = set()

    for src in sorted(src_runtime.rglob('*.h')):
        if not src.is_file():
            continue
        rel = src.relative_to(src_runtime)
        if any(_is_skipped_part(p) for p in rel.parts):
            continue
        live_rel.add(rel)
        data = src.read_bytes()
        dst = dst_runtime / rel
        if dst.is_file() and not dst.is_symlink():
            try:
                if dst.read_bytes() == data:
                    unchanged += 1
                    continue
            except OSError:
                pass
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(f'.tmp.{os.getpid()}.{dst.name}')
        try:
            tmp.write_bytes(data)
            os.replace(tmp, dst)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        copied += 1

    # Prune stale headers no longer present in src_runtime.
    for dst in sorted(dst_runtime.rglob('*.h')):
        rel = dst.relative_to(dst_runtime)
        if any(_is_skipped_part(p) for p in rel.parts):
            continue
        if rel not in live_rel:
            dst.unlink(missing_ok=True)
            removed += 1

    # Remove empty subdirectories beneath dst_runtime (bottom-up).
    for dirpath, _dirnames, _filenames in os.walk(dst_runtime, topdown=False):
        p = Path(dirpath)
        if p == dst_runtime:
            continue
        try:
            p.rmdir()
        except OSError:
            pass

    return SyncStats(copied=copied, unchanged=unchanged, removed=removed)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description='Content-sync ALForce runtime headers.')
    ap.add_argument('src_runtime', help='Source runtime header directory (src/alforce/runtime)')
    ap.add_argument('mirror_root', help='Mirror include root (<build_dir>/_runtime_mirror)')
    args = ap.parse_args(argv)
    sync_runtime_headers(Path(args.src_runtime), Path(args.mirror_root))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
