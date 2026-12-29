"""test.py v2 core — structured test runner.

The build backend (CMake/Ninja/CTest) is fully encapsulated behind
``run_config()``: callers only see ``RunResult`` objects.  Swapping the
build system later means changing the inside of ``run_config()`` only.

Exit-code contract (v2, fixes v1's ambiguity): any FAIL/DIFF/TIMEOUT/
BUILD_FAIL/NOT_FOUND → non-zero.
"""


import hashlib
import json
import os
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import yaml

from .config import PROJECT_ROOT
from git_utils import newest_mtime
try:
    from check_no_scratch_debris import cleanup_new_root_debris, snapshot_root_debris
except ImportError:
    from util.check_no_scratch_debris import (  # type: ignore[no-redef]
        cleanup_new_root_debris,
        snapshot_root_debris,
    )

FORTRAN_EXTS = ('.f', '.f90', '.F', '.F90', '.for', '.f77')
# The tree a run WALKS and the tree it walks BY DEFAULT are two different
# things, so the default gets a name of its own: ``_build_dir`` and
# ``set_test_dir`` both have to ask "is this the default tree?" without
# re-spelling ``<repo>/tests`` in a second place.
DEFAULT_TEST_DIR = PROJECT_ROOT / 'tests'
TEST_DIR = DEFAULT_TEST_DIR
SINGLE_DIR = TEST_DIR / 'e2e_single'
CODEGEN_CHECK_DIR = TEST_DIR / 'codegen_check'
# Multi-file codegen checks: tests/codegen_check_multi/<name>/ with an
# f2c_check.txt listing its sources.  Separate from CODEGEN_CHECK_DIR because
# their subject is the interaction BETWEEN sources (two same-named units, a
# module and its user), which merging into one file would destroy.
MULTI_CHECK_DIR = TEST_DIR / 'codegen_check_multi'
MULTI_DIR = TEST_DIR / 'e2e_multi'
UNIT_DIR = TEST_DIR / 'unit'
# The C++ runtime headers' own tests: a probe that includes ``runtime/*.h``,
# is compiled by g++ and RUN, and whose EXIT STATUS is the verdict.  It
# asserts with tests/runtime/check.h and returns rt_check::done().  No
# Fortran fixture, no pipeline — so no e2e kind can hold it (every one of
# those is built around a .f source) — but it IS compiled and run, so it is
# not a pytest test either.  It is a ctest registered from the directory
# (tests/CMakeLists.txt -> alforce_add_runtime), and the runner reaches it
# through the same ctest pass as everything else, exactly as it reaches a
# unit test through its own pytest pass.
RUNTIME_DIR = TEST_DIR / 'runtime'
# A SKILL's own implementation is tested beside that skill, not under tests/:
# tests/ is self-contained — it tests the transpiler, and a skill's
# implementation is not part of that.  Those are still UNIT tests (pytest, no
# compiler configs), so discovery, classification, the runner and the cache
# fingerprint treat both locations alike.  Found by globbing, never by naming
# a skill.
SKILLS_DIR = PROJECT_ROOT / '.github' / 'skills'
GEN_DIR_TESTS = TEST_DIR / 'e2e_gen'
# The blacklist and the run caches belong to the REPOSITORY, not to the tree a
# run happens to walk, so they hang off DEFAULT_TEST_DIR and do NOT follow
# ``test.py run --dir``.  The blacklist is policy its owner maintains (and not
# a test kind — see blacklist.json's "do not modify"); a cache dir is a place
# to WRITE, and a tree handed to --dir may be read-only or a shared copy.
BLACKLIST_PATH = DEFAULT_TEST_DIR / 'blacklist.json'
CACHE_DIR = DEFAULT_TEST_DIR / 'cache'
# Results cache lives with the Fortran output cache under
# tests/cache/ (both are gitignored run caches).
RESULTS_DIR = CACHE_DIR / 'results'
# PASS-only fingerprint cache, one file: {test: {config: fingerprint}}.
# A single yaml replaces the old results/*.json per-(test,config) files so
# updates are atomic and a missing fingerprint (failed run / purged build
# dir) simply has no entry — it can never poison the cache.
# Name sorts first in the cache dir (leading digit < letters) so the
# fingerprints file is easy to spot/use.
RESULTS_YAML = CACHE_DIR / '0_fingerprints.yaml'
RESULTS_ARCHIVE_DIR = CACHE_DIR / 'archive'


def set_test_dir(root: 'Path | str | None' = None) -> Path:
    """Point the module — and so the run — at *root* as the test tree.

    ``test.py run --dir <path>`` calls this, which is what makes the WHOLE
    harness walk an alternative root instead of ``<repo>/tests``.  Every
    reader below is a module global read at CALL time — ``discover_tests``,
    ``find_source``/``find_sources``, ``classify_test``, ``pytest_test_file``,
    ``runtime_test_file``, ``_cmake_source_fp`` — so rebinding them here is
    enough for all of them, and there is no second layout to keep in sync.

    ORDERING: the rebind must happen BEFORE anything is discovered for the
    run.  A discovery that ran first describes the old tree, and nothing
    downstream re-checks it.

    ``None`` restores the default tree, which is what a caller that moved the
    root (a test, a second run in one process) must do to leave the process
    as it found it.
    """
    global TEST_DIR, SINGLE_DIR, CODEGEN_CHECK_DIR, MULTI_CHECK_DIR, \
        MULTI_DIR, UNIT_DIR, RUNTIME_DIR, GEN_DIR_TESTS, _CMAKE_SOURCE_FP
    if root is None:
        TEST_DIR = DEFAULT_TEST_DIR
    else:
        # RESOLVED, not merely made absolute.  This path is later spelled
        # into the build-dir name and handed to CMake as -DTESTS_ROOT, so two
        # spellings of one tree (a relative path, a `..`, a symlink) must not
        # read as two trees — the second one would get its own build dir and
        # rebuild everything.  A spelled-out default path IS the default tree.
        resolved = Path(root).resolve()
        TEST_DIR = (DEFAULT_TEST_DIR if resolved == DEFAULT_TEST_DIR.resolve()
                    else resolved)
    SINGLE_DIR = TEST_DIR / 'e2e_single'
    CODEGEN_CHECK_DIR = TEST_DIR / 'codegen_check'
    MULTI_CHECK_DIR = TEST_DIR / 'codegen_check_multi'
    MULTI_DIR = TEST_DIR / 'e2e_multi'
    UNIT_DIR = TEST_DIR / 'unit'
    RUNTIME_DIR = TEST_DIR / 'runtime'
    GEN_DIR_TESTS = TEST_DIR / 'e2e_gen'
    # The digest of the tree's own CMake sources is memoized for the process
    # (the result cache asks for it once per test per config).  It is keyed by
    # nothing, so it has to be dropped here or it keeps answering for the tree
    # this call just replaced.
    _CMAKE_SOURCE_FP = None
    return TEST_DIR


# status values.  Build-stage failures carry a distinct status per stage so
# the chain can be broken exactly where it fails (convert → C++ build →
# Fortran build → run/diff):
#   CONVERT_FAIL      — alforce produced no artifacts for the test
#   CPP_BUILD_FAIL    — the C++ executable failed to build
#   FORTRAN_BUILD_FAIL— the Fortran reference executable failed to build
#   BUILD_FAIL        — infrastructure-level failure (cmake configure, ...)
#   DIFF / TIMEOUT    — the run-and-diff stage ran but did not match
class RunStatus(str, Enum):
    """Per-config test-result status (RunResult.status).  str subclass →
    persists and compares as a plain string; kept separate from StemState
    because it is a different domain (per-config test result, not stem
    lifecycle)."""
    PASS = 'PASS'
    DIFF = 'DIFF'
    TIMEOUT = 'TIMEOUT'
    BUILD_FAIL = 'BUILD_FAIL'
    CONVERT_FAIL = 'CONVERT_FAIL'
    CPP_BUILD_FAIL = 'CPP_BUILD_FAIL'
    FORTRAN_BUILD_FAIL = 'FORTRAN_BUILD_FAIL'
    SKIP = 'SKIP'
    NOT_FOUND = 'NOT_FOUND'


# Back-compat module constants (imported by count.py / progress.py).
PASS = RunStatus.PASS
DIFF = RunStatus.DIFF
TIMEOUT = RunStatus.TIMEOUT
BUILD_FAIL = RunStatus.BUILD_FAIL

# Error-signature markers in a Fortran-output cache .txt that prove it is
# NOT a valid reference (e.g. the reference ran in a cwd without its input
# files: "Cannot open file 'cards.txt'" / "forrtl: severe (29)").  Kept in
# sync with scripts_v2/util/f2c_diff.py — a poisoned cache must never be
# compared against, and is pruned before the diff phase.
_BAD_CACHE_PATTERNS = (
    'Cannot open file',
    'Fortran runtime error',
    'forrtl:',
    'severe (',
    'Error termination',
    'file not found',
)
CONVERT_FAIL = 'CONVERT_FAIL'
CPP_BUILD_FAIL = 'CPP_BUILD_FAIL'
FORTRAN_BUILD_FAIL = 'FORTRAN_BUILD_FAIL'
SKIP = 'SKIP'
NOT_FOUND = 'NOT_FOUND'
NOT_APPLICABLE_DETAIL = 'not applicable to this config'

CONFIGS = [('gfortran', False), ('gfortran', True),
           ('ifort', False), ('ifort', True)]


@dataclass
class RunResult:
    test: str
    fc: str
    int8: bool
    status: RunStatus
    elapsed: float = 0.0
    detail: str = ''  # short human note, e.g. "10 diffs" or build error tail

    @property
    def config(self) -> str:
        return f"{'i8' if self.int8 else 'i4'}_{self.fc}"

    def to_dict(self) -> dict:
        return {'test': self.test, 'fc': self.fc, 'int8': self.int8,
                'status': self.status, 'elapsed': round(self.elapsed, 2),
                'detail': self.detail}

    @classmethod
    def from_dict(cls, d: dict) -> 'RunResult':
        return cls(test=d['test'], fc=d['fc'], int8=d['int8'],
                   status=_coerce_status(d['status']),
                   elapsed=d.get('elapsed', 0.0),
                   detail=d.get('detail', ''))


def _coerce_status(value: str) -> RunStatus:
    """Normalize a raw status string (from disk) into a RunStatus member."""
    try:
        return RunStatus(value)
    except ValueError:
        return value                            # unknown passthrough


# ── discovery ─────────────────────────────────────────────────
def compiler_short(fc: str) -> str:
    return Path(fc).stem


def find_source(name: str) -> Path | None:
    """Return the Fortran source path for a test across the category dirs."""
    for ext in FORTRAN_EXTS:
        for d in (SINGLE_DIR, CODEGEN_CHECK_DIR):
            p = d / f'{name}{ext}'
            if p.is_file():
                return p
    d = MULTI_DIR / name
    if d.is_dir():
        for ext in FORTRAN_EXTS:
            for f in d.rglob(f'*{ext}'):
                if f.is_file():
                    return f
    d = MULTI_CHECK_DIR / name
    if d.is_dir():
        all_src = sorted({p for ext in FORTRAN_EXTS for p in d.rglob(f'*{ext}')})
        if all_src:
            return all_src[0]
    return None


def find_sources(name: str) -> list[Path]:
    """Return ALL Fortran source paths for a test (single-file tests yield
    one path; multi-file tests yield every ``.f`` under the test dir).

    Unlike :func:`find_source` (first match only), this is the full input
    set for fingerprints and freshness checks: a multi-file test's Fortran
    reference executable compiles every ``.f`` in the directory — including
    files NOT listed in ``f2c_convert.txt``.  Fingerprinting only the first
    source left edits to those files invisible to the cache, producing stale
    PASS hits on changed reference output."""
    for ext in FORTRAN_EXTS:
        hits = [d for d in (SINGLE_DIR, CODEGEN_CHECK_DIR)
                if (d / f'{name}{ext}').is_file()]
        if hits:
            return [(hits[0] / f'{name}{ext}')]
    d = MULTI_DIR / name
    if d.is_dir():
        all_src = sorted({p for ext in FORTRAN_EXTS for p in d.rglob(f'*{ext}')})
        if all_src:
            return all_src
    d = MULTI_CHECK_DIR / name
    if d.is_dir():
        all_src = sorted({p for ext in FORTRAN_EXTS for p in d.rglob(f'*{ext}')})
        if all_src:
            return all_src
    # A generated test has no .f in the tree — its fixture is produced at
    # build time.  What decides its output is the generator, so that is what
    # the fingerprint must carry: two runs with the same generator produce
    # the same fixture, and an edit to it must miss the cache.
    gen = GEN_DIR_TESTS / name
    if (gen / 'gen.py').is_file():
        return sorted(p for p in gen.iterdir() if p.suffix == '.py')
    src = find_source(name)
    return [src] if src is not None else []


def skill_test_dirs() -> list[Path]:
    """Every ``.github/skills/<skill>/tests/`` directory that exists."""
    if not SKILLS_DIR.is_dir():
        return []
    return sorted(d / 'tests' for d in SKILLS_DIR.iterdir()
                  if (d / 'tests').is_dir())


def pytest_test_dirs() -> list[Path]:
    """Every directory a pytest-run test may live in, in resolution order.

    These need no compiler config, so they run once each instead of once per
    (fc, int8) — see ``PYTEST_KINDS``.  tests/runtime is deliberately absent:
    its tests are C++ probes judged by ctest, not pytest tests.
    """
    return [UNIT_DIR, *skill_test_dirs()]


def runtime_test_file(name: str) -> Path | None:
    """The .cpp holding the runtime test *name*, or None when there is none.

    Single accessor for discovery, classification and the cache fingerprint,
    the way ``pytest_test_file`` is for unit tests.  The file IS the test —
    it carries its own assertions (tests/runtime/check.h) and its exit status
    is the verdict — so a ``.cpp`` here is always a complete test.
    """
    p = RUNTIME_DIR / f'{name}.cpp'
    return p if p.is_file() else None


def pytest_test_file(name: str) -> Path | None:
    """The file holding the pytest-run test *name*, or None when there is none.

    The single accessor for discovery, classification, the runner and the
    cache fingerprint, so they cannot disagree about where such a test lives.
    """
    for d in pytest_test_dirs():
        p = d / f'{name}.py'
        if p.is_file():
            return p
    return None


def discover_tests(tests_root: Path | None = None) -> list[str]:
    """Discover all test kinds: e2e_single, e2e_multi, codegen_check,
    e2e_gen, unit (pytest test_*.py) and runtime (tests/runtime/*.cpp)."""
    base = Path(tests_root).resolve() if tests_root is not None else TEST_DIR
    single_dir = base / 'e2e_single' if tests_root is not None else SINGLE_DIR
    codegen_dir = base / 'codegen_check' if tests_root is not None else CODEGEN_CHECK_DIR
    multi_dir = base / 'e2e_multi' if tests_root is not None else MULTI_DIR
    multi_check_dir = base / 'codegen_check_multi' if tests_root is not None else MULTI_CHECK_DIR
    gen_dir = base / 'e2e_gen' if tests_root is not None else GEN_DIR_TESTS
    runtime_dir = base / 'runtime' if tests_root is not None else RUNTIME_DIR
    if tests_root is None or base == DEFAULT_TEST_DIR.resolve():
        unit_dirs = pytest_test_dirs()
    else:
        unit_dirs = [base / 'unit']

    tests: set[str] = set()
    for d in (single_dir, codegen_dir):
        if not d.is_dir():
            continue
        for entry in d.iterdir():
            if entry.suffix.lower() in FORTRAN_EXTS:
                tests.add(entry.stem)
    if multi_dir.is_dir():
        for entry in multi_dir.iterdir():
            if entry.is_dir() and (entry / 'CMakeLists.txt').exists():
                tests.add(entry.name)
    if multi_check_dir.is_dir():
        # Multi-file codegen checks: one directory per check holding an
        # f2c_check.txt.  Registered the same way e2e_multi is — the
        # directory name IS the test name, and tests/CMakeLists.txt scans
        # the same directories, so neither side keeps a drifting list.
        for entry in multi_check_dir.iterdir():
            if entry.is_dir() and (entry / 'f2c_check.txt').is_file():
                tests.add(entry.name)
    if gen_dir.is_dir():
        # One directory per test, its NAME being the test name — the same
        # convention e2e_multi uses, and the same one tests/CMakeLists.txt
        # scans, so neither side keeps a list that can drift from the other.
        # A test is a directory holding both halves of the pair.
        for entry in gen_dir.iterdir():
            if entry.is_dir() and (entry / 'gen.py').is_file() \
                    and (entry / 'check.py').is_file():
                tests.add(entry.name)
    for unit_dir in unit_dirs:
        # Guarded like every other kind: a tree need not carry all of them
        # (``--dir`` may point at a tree holding only the kind being worked
        # on), and an unguarded iterdir is a traceback, not an empty kind.
        if not unit_dir.is_dir():
            continue
        for entry in unit_dir.iterdir():
            if entry.suffix == '.py' and entry.name.startswith('test_') \
                    and entry.name != 'conftest.py':
                tests.add(entry.stem)
    if runtime_dir.is_dir():
        for entry in runtime_dir.glob('*.cpp'):
            tests.add(entry.stem)
    return sorted(tests)


# ── test kinds ────────────────────────────────────────────────
KIND_E2E_SINGLE = 'e2e_single'
KIND_E2E_MULTI = 'e2e_multi'
KIND_CUSTOM = 'custom'
KIND_CODEGEN_CHECK = 'codegen_check'
KIND_UNIT = 'unit'
KIND_RUNTIME = 'runtime'
KIND_E2E_GEN = 'e2e_gen'
ALL_KINDS = (KIND_E2E_SINGLE, KIND_E2E_MULTI, KIND_CUSTOM,
             KIND_CODEGEN_CHECK, KIND_UNIT, KIND_RUNTIME, KIND_E2E_GEN)
# Kinds whose verdict is one pytest run: no compiler config, so they run once
# rather than once per (fc, int8).  Everything else goes through the CMake
# backend per config.  (runtime is NOT here: it is compiled and run, so it
# needs the build backend — see the single ctest pass in run_all.)
PYTEST_KINDS = (KIND_UNIT,)


def classify_test(name: str) -> str:
    """Classify a test into one of the kinds.

    Order (matching v1 semantics): unit directory → runtime directory →
    e2e_codegen_check directory → CODEGEN_CHECK content marker (may live in
    any dir, e.g. multi-file codegen-check tests) → e2e_multi dir (standard
    vs custom) → e2e_single fallback.

    ``custom``: scenario tests that validate a mechanism under a complex
    scenario with a method provided by the test itself (hand-written
    CMakeLists + own CTest / test_*.py, e.g. e2e_multi/multi_fallback).
    They are detected by the absence of the standard alforce_add_convert
    call in their CMakeLists.txt — no standard convert/cpp pipeline applies.
    """
    _pt = pytest_test_file(name)
    if _pt is not None:
        return KIND_UNIT
    if runtime_test_file(name) is not None:
        return KIND_RUNTIME
    for ext in FORTRAN_EXTS:
        if (CODEGEN_CHECK_DIR / f'{name}{ext}').is_file():
            return KIND_CODEGEN_CHECK
    if (MULTI_CHECK_DIR / name / 'f2c_check.txt').is_file():
        return KIND_CODEGEN_CHECK
    src = find_source(name)
    if src is not None and 'CODEGEN_CHECK' in src.read_text(errors='replace'):
        return KIND_CODEGEN_CHECK
    gen = GEN_DIR_TESTS / name
    if gen.is_dir() and (gen / 'gen.py').is_file():
        return KIND_E2E_GEN
    d = MULTI_DIR / name
    if d.is_dir() and (d / 'CMakeLists.txt').exists():
        if 'alforce_add_convert' not in (d / 'CMakeLists.txt') \
                .read_text(errors='replace'):
            return KIND_CUSTOM
        return KIND_E2E_MULTI
    return KIND_E2E_SINGLE






def load_blacklist(tests_root: Path | None = None) -> dict[str, set[str]]:
    """Load blacklist.json, merging the ``common`` group into both compiler
    groups.

    blacklist.json has three groups: ``gfortran`` / ``ifort`` (the test is
    SKIPped for that compiler) and ``common`` (SKIPped for ALL configs).
    ``common`` is folded into both compiler groups here, so every consumer
    that reads ``bl['gfortran']``/``bl['ifort']`` automatically gets the
    common semantics; ``common`` is kept as its own key too (the full-table
    sync uses the union across groups to mark a test blacklisted anywhere).
    """
    bl_path = (Path(tests_root) / 'blacklist.json') if tests_root is not None else BLACKLIST_PATH
    if not bl_path.exists():
        return {}
    bl = {k: set(v) for k, v in json.load(bl_path.open()).items()}
    common = bl.pop('common', set())
    for fc in ('gfortran', 'ifort'):
        bl.setdefault(fc, set()).update(common)
    # The BUILD-WIDTH groups (``i4`` / ``i8``) name a case that only one width
    # gets wrong, whichever compiler runs it — ``gap_dg_pr81509_1`` hard-codes
    # ``kind(...) /= 4``, true at i4 and false at i8.  ``common`` reaches them
    # too, so "skip it everywhere" still needs one entry rather than four.
    # They keep their own keys because ``flow.run.run_config`` reads them by
    # that name, one per run.
    for key in ('i4', 'i8'):
        bl.setdefault(key, set()).update(common)
    bl['common'] = common
    return bl


_INTEL_ENV_CACHE: dict[tuple[str, str], dict] = {}


def intel_env() -> dict:
    """Environment with Intel oneAPI loaded (ifort runtime), if available."""
    base_env = {**os.environ}
    if base_env.get('SETVARS_COMPLETED') == '1':
        return base_env
    ivar = base_env.get('ONEAPI_SETVARS', '/opt/intel/oneapi/setvars.sh')
    key = (
        ivar,
        base_env.get('PATH', ''),
        base_env.get('LD_LIBRARY_PATH', ''),
        base_env.get('LIBRARY_PATH', ''),
    )
    delta = _INTEL_ENV_CACHE.get(key)
    if delta is None:
        delta = {}
        if os.path.isfile(ivar):
            out = subprocess.run(['bash', '-c', f'source {shlex.quote(ivar)} 2>/dev/null && env'],
                                 capture_output=True, text=True)
            for line in out.stdout.splitlines():
                if '=' in line:
                    k, v = line.split('=', 1)
                    if base_env.get(k) != v:
                        delta[k] = v
        _INTEL_ENV_CACHE[key] = delta
    return {**base_env, **delta}




# ── backend (CMake/Ninja/CTest) — the only place build details live ──
def _root_suffix(test_dir: Path) -> str:
    """The build-dir suffix that keeps two test TREES' builds apart.

    The default tree gets none, so its build dir keeps the name it has always
    had (``build_test_v2_<i4|i8>_<fc>``) and nothing about a default run
    changes.  Any other tree gets a digest of its RESOLVED path — stable
    across invocations, and distinct for two trees, so a ``--dir`` run can
    neither reuse the default run's build dir (and silently test the wrong
    tree's sources) nor collide with another root's.
    """
    if test_dir == DEFAULT_TEST_DIR:
        return ''
    return '_' + hashlib.sha1(str(test_dir).encode()).hexdigest()[:8]


def _build_dir(fc: str, int8: bool, test_dir: Path | None = None) -> Path:
    # v2 prefix so v1's build_test_* dirs are never touched.
    # ``test_dir`` defaults to the process's test tree (what set_test_dir
    # set), and the FLOW passes its own root explicitly — the two must agree,
    # which is why the naming lives here rather than in a copy per caller.
    short = compiler_short(fc)
    return PROJECT_ROOT / (f'build_test_v2_{"i8" if int8 else "i4"}_{short}'
                           f'{_root_suffix(test_dir or TEST_DIR)}')


def _cmake_source_fp() -> list:
    """Content digest of the cmake sources that define the test build.

    ``CMAKE_SUPPRESS_REGENERATION=ON`` means ninja never notices an edit to
    these files, so the configure fingerprint has to carry their content —
    otherwise a warm build dir keeps building against the flags the edit
    replaced.

    ``e2e_gen/`` is included because a generated test's *fixture* comes from
    a Python generator in there: editing that generator changes what the test
    exercises, and nothing else in the build graph notices, so the edit has
    to reach the build through this fingerprint (which forces a reconfigure)
    rather than through a file mtime.

    Memoized like ``_runtime_fp``: the result cache asks for this per test
    per config (thousands of calls), and the answer cannot change within a
    run.
    """
    global _CMAKE_SOURCE_FP
    if _CMAKE_SOURCE_FP is not None:
        return [_CMAKE_SOURCE_FP]
    import hashlib
    h = hashlib.sha256()
    files = (sorted(TEST_DIR.glob('*.txt'))
             + sorted((TEST_DIR / 'cmake').glob('*.cmake'))
             + sorted((TEST_DIR / 'cmake').glob('*.py'))
             + sorted(p for p in (TEST_DIR / 'e2e_gen').rglob('*.py')
                      if '__pycache__' not in p.parts))
    for f in files:
        h.update(f.name.encode())
        h.update(f.read_bytes())
    _CMAKE_SOURCE_FP = h.hexdigest()
    return [_CMAKE_SOURCE_FP]


def _resolve_jobs(jobs: int | None = None) -> int:
    """Parallelism for one build task: every logical core.

    This is a **policy, not a knob**.  Build tasks are CPU-bound and there is
    no reason to run one on fewer cores than the machine has, so a jobs value
    no longer selects anything — the parameter is kept only so the few
    internal callers that pass one (and the tests that exercise the
    multi-config split) do not have to change shape.

    The reason it is *enforced* here rather than merely defaulted: a null
    ``jobs`` in the corpus config used to reach ``cfg['jobs'] or 1`` in
    ``bench.ensure_origin`` and pin that build to **one** worker, on a
    24-core box, for every config that omits the field — which is all of
    them.  A default is something a caller can fail to apply; a policy with
    no override cannot be silently lost.

    Parallelism *across* configs is a different decision and stays in
    :func:`_run_configs`, which divides the cores among its workers so the
    total does not exceed them.
    """
    return max(1, os.cpu_count() or 1)








# ── Resource limits ─────────────────────────────────────────────────
#
# Parallelism is the bound: one worker per config, the cores split between
# them, so the number of concurrent compile jobs never exceeds the core
# count.  Each job's SIZE is bounded at the source instead — a GENERATED
# test emits its cases as several SUBROUTINEs so no single C++ function gets
# big enough for the optimizer to explode on (see tests/e2e_gen/*/gen.py).
#
# There is deliberately NO memory cgroup wall.  One was added when a
# 4952-case matrix became ONE 9915-line function and cc1plus peaked at
# 13-20 GB; that generator now splits its output, so the threat it guarded is
# gone.  What the wall left behind was worse than what it prevented: it
# wrapped the WHOLE batch in one scope, so a single compile crossing the wall
# killed the entire scope (ninja: `build stopped: interrupted by user`) and
# every one of the ~1488 remaining targets then had to be rebuilt one at a
# time — a ~5 minute regression became ~an hour.  Without it the kernel kills
# at most ONE compiler, `ninja -k 0` carries on with the rest, and
# `_build_with_victim_requeue` re-runs that one alone to tell a pressure kill
# from a real error.  That is the machine-independent behaviour: one target
# lost, recovered incrementally, at full parallelism.




















# ── aggregate API (used by test.py CLI, tdd, edd) ──────────────
def _run_unit_test(name: str, timeout: int = 300) -> RunResult:
    """Run one pytest unit test (no compiler configs — run once)."""
    import importlib.util
    test_file = pytest_test_file(name)
    assert test_file is not None, f'no unit test file for {name}'
    t0 = time.monotonic()
    cmd = [sys.executable, '-m', 'pytest', str(test_file),
           '-q', '-p', 'no:cacheprovider']
    if importlib.util.find_spec('pytest_cov') is not None:
        cmd.append('--no-cov')
    vr = subprocess.run(cmd,
                        capture_output=True, text=True, cwd=PROJECT_ROOT,
                        timeout=timeout)
    elapsed = time.monotonic() - t0
    detail = ''
    if vr.returncode != 0:
        tail = ((vr.stdout or '') + (vr.stderr or '')).splitlines()[-3:]
        detail = 'pytest failed: ' + ' | '.join(tail)
    status = PASS if vr.returncode == 0 else BUILD_FAIL
    return RunResult(name, 'pytest', False, status, elapsed=elapsed,
                     detail=detail)


def run_all(tests: list[str] | None = None, fc: str | None = None,
            int8: int | None = None, jobs: int | None = None,
            mode: str = 'release', cc: str = 'g++',
            on_result=None, stop_after_config=None) -> list[RunResult]:
    """Run the requested tests across the requested configs.

    ``tests=None`` → all discovered tests. ``fc`` / ``int8`` filter configs
    (None = all).  Unit tests run once via pytest (kind-dispatched, no
    compiler configs); everything else runs per config through the
    CMake-native flow.  Returns flat per-(test, config) results.

    ``jobs=None`` (default) → use all logical cores; an explicit int pins
    the parallelism (user's "force highest core count" default).

    ``on_result`` — optional per-result callback (live progress display),
    forwarded to the flow and used for the unit tests.

    ``stop_after_config`` — optional ``(results) -> bool`` asked after the unit
    tests and after each finished configuration; a true answer ends the run
    with the results so far (see ``flow.run.run_all``).

    This is the ONE entry every consumer calls (``test.py run``, the edd/tdd
    verification gates).  It stays here — rather than moving into flow —
    for two reasons that are both correctness, not tidiness: a unit test is
    judged by running pytest in THIS process (never as a build target, which
    a warm Ninja graph would prune into a held-over verdict), and the
    verification gates patch ``runner.run_all`` to inject their results.
    Dispatching the two kinds here keeps both contracts live.
    """
    want_all = tests is None
    if tests is None:
        tests = discover_tests()
    elif isinstance(tests, str):
        tests = [tests]

    unit_tests = [t for t in tests if classify_test(t) in PYTEST_KINDS]
    build_tests = [t for t in tests
                   if classify_test(t) not in PYTEST_KINDS]

    results: list[RunResult] = []
    before_debris = snapshot_root_debris(PROJECT_ROOT)
    try:
        if unit_tests:
            if len(unit_tests) == 1:
                # Unit tests are NEVER cached.  A unit verdict is a statement about
                # ``src/`` right now; a stored PASS on a pytest file is a held-over
                # result, not a measurement, and re-running a pytest file is cheap.
                r = _run_unit_test(unit_tests[0])
                results.append(r)
                if on_result:
                    on_result(r)
            else:
                from concurrent.futures import ThreadPoolExecutor
                workers = min(len(unit_tests), jobs or os.cpu_count() or 4, 24)
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    for r in pool.map(_run_unit_test, unit_tests):
                        results.append(r)
                        if on_result:
                            on_result(r)

        if stop_after_config is not None and unit_tests and stop_after_config(results):
            return results

        if build_tests:
            # Everything else — e2e single/multi, codegen-check, runtime and
            # custom — is built per (fc, int8) by the CMake-native flow, whose
            # staleness authority is the Ninja graph (the results cache is gone;
            # see scripts_v2/flow).  Imported lazily: flow's driver imports
            # this module back, so a top-level import would be circular.
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
            from flow import run as flow_run
            # Pass ``None`` through when the caller wanted EVERYTHING: the flow
            # then registers by glob instead of a giant ``-DONLY`` name list.
            flow_tests = None if want_all else build_tests
            flow_kw = {} if stop_after_config is None else {
                'stop_after_config': stop_after_config}
            results += flow_run.run_all(flow_tests, fc=fc, int8=int8, jobs=jobs,
                                        mode=mode, cc=cc, on_result=on_result,
                                        **flow_kw)
    finally:
        cleanup_new_root_debris(PROJECT_ROOT, before_debris)

    return results






# ── content fingerprints (results cache) ──────────────────────
# The CMake convert target already re-runs alforce whenever any src/ .py,
# runtime .h or the test source changes (DEPENDS in alforce_test.cmake), so
# the *results* cache only needs to fingerprint the generated artifacts:
# an src/ change that leaves a test's .cpp set bit-identical is redundant
# for that test and the cached result stays valid.  Content md5 (not mtime)
# also survives git checkouts that only touch timestamps.

_COMPILER_ID: str | None = None
_RUNTIME_FP: str | None = None
_CMAKE_SOURCE_FP: str | None = None


def _md5_text(text: str) -> str:
    return hashlib.md5(text.encode('utf-8', errors='replace')).hexdigest()


def _md5_files(paths: list[Path]) -> str:
    """md5 over the concatenated content of *paths* (sorted, path-tagged)."""
    h = hashlib.md5()
    for p in sorted(paths):
        try:
            data = p.read_bytes()
        except OSError:
            return ''  # missing artifact → empty marker, cache will miss
        h.update(p.name.encode())
        h.update(data)
    return h.hexdigest()


def compiler_id() -> str:
    """Hash of the C++ compiler version — a compiler upgrade must invalidate
    cached results even though no input file changed."""
    global _COMPILER_ID
    if _COMPILER_ID is None:
        try:
            out = subprocess.run(['g++', '--version'], capture_output=True,
                                 text=True, timeout=10).stdout
            _COMPILER_ID = _md5_text(out.splitlines()[0])
        except (OSError, subprocess.TimeoutExpired, IndexError):
            _COMPILER_ID = 'unknown'
    return _COMPILER_ID


def _runtime_fp() -> str:
    """md5 over all runtime headers (content, not mtime)."""
    global _RUNTIME_FP
    if _RUNTIME_FP is None:
        hdrs = sorted((PROJECT_ROOT / 'src' / 'alforce' / 'runtime').rglob('*.h'))
        _RUNTIME_FP = _md5_files(hdrs) or 'no-runtime'
    return _RUNTIME_FP


def _gen_artifacts(build_dir: Path, name: str) -> list[Path]:
    """Generated .cpp/.h set for a test under ``<build_dir>/gen/<name>/``."""
    gd = build_dir / 'gen' / name
    if not gd.is_dir():
        return []
    return sorted([p for p in gd.iterdir()
                   if p.suffix in ('.cpp', '.h', '.hpp')])


def _cpp_set_fingerprint(test: str, fc: str, int8: bool) -> str:
    """Fingerprint for e2e tests: test source content + generated artifact
    set + runtime headers + compiler + build flags.  A missing artifact set
    (never converted) yields a marker that can never match a saved cache.

    The build flags are in here because they decide the OUTCOME while
    leaving every other input identical.  Dropping ``-fno-strict-aliasing``
    from ``tests/CMakeLists.txt`` changes no source and no generated
    artifact — the .cpp is byte-identical — yet flips a type-punning test
    from PASS to DIFF (``gap_strict_aliasing_type_pun_through_void_ptr``).
    Without a flags component the cached PASS survives the edit, the test
    is never re-run, and the run reports green for a build that was never
    made.  ``_cmake_source_fp`` is the digest of exactly the files that
    carry those flags (tests/CMakeLists.txt + tests/cmake/*), so it is the
    same authority the configure fingerprint uses — one answer, two
    consumers (AGENTS.md rule 8), not a second list to keep in sync.
    """
    build_dir = _build_dir(fc, int8)
    srcs = find_sources(test)
    # The e2e macro matrix is test input: changing it must invalidate a cached
    # PASS even when both the Fortran source and generated C++ are unchanged.
    srcs += [Path(f'{src}.branch') for src in srcs
             if Path(f'{src}.branch').is_file()]
    parts = [
        _md5_files(srcs),  # ALL sources — incl. unconverted .f feeding the
                           # Fortran reference (cache-hole regression)
        _md5_files(_gen_artifacts(build_dir, test)),
        _runtime_fp(),
        compiler_id(),
        _cmake_source_fp()[0],  # the build flags: same inputs, different .o
    ]
    if not _gen_artifacts(build_dir, test):
        return 'MISSING-ARTIFACTS'  # never matches a saved fingerprint
    return '|'.join(parts)


def _src_dependent_fingerprint(src: Path | list[Path] | None) -> str:
    """Conservative fingerprint for tests without runnable C++ artifacts
    (unit, codegen_check, runtime): the test source content plus the newest
    src/ mtime (their outcome is decided directly by the runtime headers or
    the transpiler code).

    *src* may be several files when more than one decides the verdict — a
    runtime probe's assertions live in the probe and in check.h, so changing
    either must miss the cache.  A missing file contributes nothing rather
    than raising, so a half-present set simply fails to match a saved
    fingerprint and the test re-runs.
    """
    srcs = [src] if isinstance(src, Path) else list(src or [])
    text = '\0'.join(p.read_text(errors='replace') for p in srcs if p.is_file())
    m = newest_mtime(PROJECT_ROOT, 'src/**/*.py')
    m = max(m, newest_mtime(PROJECT_ROOT, 'src/alforce/runtime/**/*.h'))
    return f'{_md5_text(text) if srcs else ""}|{m:.6f}'


def _fingerprint(test: str, fc: str = 'gfortran', int8: bool = False) -> str:
    """Cache fingerprint for *test* under config (fc, int8).

    e2e tests fingerprint the generated artifact set (content md5) — an
    src/ change that does not alter a test's .cpp set makes re-running that
    test redundant.  A codegen_check test fingerprints its .f source plus the
    newest src/ mtime.

    A pytest-kind test has NO fingerprint: it is never cached (see _run_unit_test
    and save_results).  A unit verdict is a statement about src/ right now, and
    holding over a stored PASS on a .py file is a held-over result, not a
    measurement.  Returning a falsy value here keeps the cache-miss contract
    for every caller — the pytest branch in run_all does not consult it.
    """
    kind = classify_test(test)
    if kind == KIND_RUNTIME:
        # The probe and the shared assertion header together decide the
        # verdict — a change to either must miss the cache.
        return _src_dependent_fingerprint(
            [runtime_test_file(test), RUNTIME_DIR / 'check.h'])
    if kind in PYTEST_KINDS:
        return ''
    if kind == KIND_CODEGEN_CHECK:
        return _src_dependent_fingerprint(find_source(test))
    return _cpp_set_fingerprint(test, fc, int8)




# Single-file fingerprint cache for _load_fingerprint: (path, mtime_ns,
# size, parsed-data).  See the docstring below for why the whole yaml is
# parsed at most once per process.
_FINGERPRINT_CACHE: tuple = ()




def cached_results() -> list[RunResult]:
    """All cached PASS results (one per test+config) from the yaml."""
    if not RESULTS_YAML.exists():
        return []
    try:
        data = yaml.safe_load(RESULTS_YAML.read_text(encoding='utf-8')) or {}
    except (OSError, yaml.YAMLError):
        return []
    out: list[RunResult] = []
    for test, cfgs in sorted(data.items()):
        for cfg in sorted(cfgs):
            i8, fc = _split_config(cfg)
            out.append(RunResult(test, fc, i8, PASS))
    return out


def _split_config(cfg: str) -> tuple[bool, str]:
    """'i4_gfortran' → (False, 'gfortran'); 'i8_ifort' → (True, 'ifort')."""
    i8s, fc = cfg.split('_', 1)
    return i8s == 'i8', fc


def save_results(results: list[RunResult], results_dir: Path | None = None) -> None:
    """Persist only PASS results as reusable fingerprint entries.

    Stored in a single yaml: ``{test: {config: fingerprint}}``.

    A FAIL/DIFF/TIMEOUT/BUILD_FAIL result never produces a fingerprint:
    the cache holds only the LAST PASS, so any failed test re-runs on
    every invocation until it passes.  A PASS whose generated artifacts
    are missing (fingerprint ``MISSING-ARTIFACTS``) is NOT cached either:
    writing it would poison the cache with a fingerprint that never
    matches, forcing every later run to re-convert even though a valid
    PASS was recorded.

    *results_dir* is accepted for backward compatibility (callers pass
    ``RESULTS_DIR``); the yaml is always written to ``RESULTS_YAML``.
    """
    del results_dir  # legacy param kept for call-site compatibility
    data: dict = {}
    if RESULTS_YAML.exists():
        try:
            data = yaml.safe_load(RESULTS_YAML.read_text(encoding='utf-8')) or {}
        except (OSError, yaml.YAMLError):
            data = {}
    RESULTS_YAML.parent.mkdir(parents=True, exist_ok=True)
    for r in results:
        cfg = r.config
        if r.status != PASS:
            data.get(r.test, {}).pop(cfg, None)
            if not data.get(r.test):
                data.pop(r.test, None)
            continue
        if classify_test(r.test) in PYTEST_KINDS:
            # A pytest test is never cached, so it gets no entry — and any
            # held-over one (from before this rule) is dropped here, so the
            # yaml self-heals instead of carrying a dead i4_pytest key.
            data.get(r.test, {}).pop('i4_pytest', None)
            if not data.get(r.test):
                data.pop(r.test, None)
            continue
        fp = _fingerprint(r.test, r.fc, r.int8)
        if fp == 'MISSING-ARTIFACTS':
            data.get(r.test, {}).pop(cfg, None)
            if not data.get(r.test):
                data.pop(r.test, None)
            continue
        data.setdefault(r.test, {})[cfg] = fp
    RESULTS_YAML.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=True),
        encoding='utf-8')


