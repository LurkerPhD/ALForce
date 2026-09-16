"""Which of a build dir's CMake caches a configure must throw away.

A CMake build dir belongs to exactly ONE source directory.  The first
configure records it in ``CMakeCache.txt`` as ``CMAKE_HOME_DIRECTORY``, and
every later configure of that build dir is checked against it::

    CMake Error: The source "<new>" does not match the source "<old>" used to
    generate cache.  Re-run cmake with a different source directory.

CMake runs that check BEFORE the configure, so ``reconfigure=True`` cannot
rescue it — the build fails outright, with nothing about the sources involved.

That collides with how deepf2c drives LAPACK: ``edd_loop`` hands the SAME
build dir to two entry points that name different source dirs — the
pure-Fortran baseline configures the corpus root, the mixed build configures
the generated overlay under ``<build_dir>/src_overlay``.  The first stem
promoted to WIP after a baseline therefore died at configure, and every stem
died the same way, because the failure is the cache's identity: the overlay's
``0/1 applied`` line was only printed because the configure never happened.

**The top of the build dir is not the only place that collision hides.**  A
configure running ``try_compile(<result> <binary> <source> ...)`` with both
dirs derived from the current tree configures a SECOND CMake project *inside*
the build dir, and its ``CMakeCache.txt`` pins a source dir of its own.  Its
configure aborts exactly the same way — except that a nested abort takes the
parent configure down with it (``Configuring incomplete, errors occurred!``),
so the stem's converted source is never compiled.  LAPACK's
``CMAKE/CheckTimeFunction.cmake`` is that shape::

    try_compile(RES ${PROJECT_BINARY_DIR}/INSTALL ${PROJECT_SOURCE_DIR}/INSTALL)

Both dirs move with the tree that runs the configure, so an ``<build>/INSTALL``
cache left by the pure-Fortran baseline names the corpus while the mixed build
configures the overlay — the top-level clash again, one level down.  A project
may nest such a probe at any depth and call it anything (CMake's own
``FortranCInterface`` module nests one three levels down, at
``<build>/CMakeFiles/FortranCInterface/VerifyC``), so the sweep may not look
for a name or a depth.

**The rule.**  A cache is *foreign* when its recorded source directory is not
the directory being configured.  That single comparison covers the build dir's
own cache and every nested probe's alike: a probe whose source dir moves with
the tree carries the previous tree's root exactly when the top cache does, and
one whose source dir is fixed carries a root that is never this tree's.

The sweep does not try to narrow that further.  It cannot: a ``try_compile``'s
arguments are not in the cache, so "this nested cache will be reused" is not
knowable from here, and a build dir can hold a foreign nested cache beside a
matching top-level one — a mixed configure that aborted on the nested probe
re-roots the top cache and leaves the probe's where it was.  Classifying by the
top-level cache alone therefore misses exactly the cache whose stale root takes
the configure down (measured: the top-level-only rule leaves it and the
configure exits 1 with the same error).

So the sweep takes the side that cannot fail a build: everything it removes is
re-derived by the next configure, and nothing it keeps can refuse one.  The
price is a nested probe whose source dir is fixed and whose cache was therefore
reusable — CMake's own ``FortranCInterface`` module (free: the parent cache
records the verification result, so the module does not re-probe) and a
project's own probe (not free: LAPACK's ``CheckTimeFunction`` has no such
guard, and its five probes are re-configured cold, ~0.05 s each).  That price
is set against a whole-build failure, and it is paid once per source-root
change, not once per build: a steady-state sweep matches no cache at all
(measured: 0 caches over a fully built tree) because every cache in a build dir
this tree owns names that tree.

Only caches are removed, never the build dir: it holds the overlay the caller
just materialised, and deleting it here would leave the caller pointing at a
path that no longer exists.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path

__all__ = ['ForeignCache', 'cache_home_dir', 'is_foreign_cache',
           'discard_foreign_caches']

# The cache file, and the entry recording the source dir it came from.
# ``:INTERNAL`` — CMake writes it itself; it is not a user-tunable knob.
CACHE_NAME = 'CMakeCache.txt'
_HOME_DIRECTORY = re.compile(r'^CMAKE_HOME_DIRECTORY:INTERNAL=(.+)$',
                             re.MULTILINE)


@dataclass(frozen=True)
class ForeignCache:
    """A cache the coming configure cannot reuse: the file, and its root."""
    cache: Path
    home: Path


def cache_home_dir(cache: Path) -> Path | None:
    """The source directory a CMake cache was generated from, or ``None``.

    ``None`` — unreadable, or no usable ``CMAKE_HOME_DIRECTORY`` — is not
    foreign: a file this sweep cannot read is no evidence that a configure
    would refuse it.  A blank value is no value: CMake writes the entry before
    it can fill it in on some early aborts, and ``Path('')`` is the process's
    own working directory, which would make the answer depend on where the
    sweep happened to be launched from.
    """
    try:
        text = Path(cache).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    m = _HOME_DIRECTORY.search(text)
    value = m.group(1).strip() if m else ''
    # A blank value is no value — CMake writes the entry before it can fill it
    # in on some early aborts, and ``Path('')`` is the process's own working
    # directory, which would make the answer depend on where the sweep was
    # launched from.  A NUL is not a path either, and would raise from
    # ``resolve()`` in a caller that only expects filesystem errors.
    if not value or '\0' in value:
        return None
    return Path(value)


def is_foreign_cache(home: Path, src_dir: Path) -> bool:
    """True when a cache rooted at *home* is not the tree being configured.

    Strictly the two must be the same directory: a nested project's cache is
    re-derived by the configure that owns the tree, and a build dir whose
    cache names a subdirectory of the tree is exactly the refusal above
    (``cmake -S <tree>/sub`` then ``cmake -S <tree>``), not a reusable cache.
    """
    return Path(home).resolve() != Path(src_dir).resolve()


def discard_foreign_caches(src_dir: Path, build_dir: Path) -> list[ForeignCache]:
    """Remove the caches under *build_dir* a configure of *src_dir* cannot reuse.

    Returns what was actually removed — shallowest first, so the caller can
    report it, and omitting any cache a parent's ``CMakeFiles/`` sweep already
    took with it.  Each removed cache takes its own ``CMakeFiles/`` along; that
    directory is the state generated with it, and CMake rebuilds both on the
    next configure.
    """
    root = Path(build_dir)
    if not root.is_dir():
        return []
    # Snapshot the set before removing any of it: ``rglob`` walks lazily and
    # the removals mutate the very tree it is walking.  Depth-ordered so the
    # top-level cache, the one that names the tree this build dir used to
    # belong to, is what a caller logging the sweep reports first.
    found = sorted(
        (ForeignCache(cache=c, home=h)
         for c in root.rglob(CACHE_NAME)
         if (h := cache_home_dir(c)) is not None
         and is_foreign_cache(h, src_dir)),
        key=lambda f: (len(f.cache.parts), str(f.cache)))
    removed: list[ForeignCache] = []
    for f in found:
        if not f.cache.exists():
            continue  # a parent cache's CMakeFiles sweep already took it
        f.cache.unlink(missing_ok=True)
        shutil.rmtree(f.cache.parent / 'CMakeFiles', ignore_errors=True)
        removed.append(f)
    return removed
