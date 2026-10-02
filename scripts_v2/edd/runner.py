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
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import yaml

from .config import PROJECT_ROOT
from . import log
from .log import Action
from git_utils import newest_mtime

FORTRAN_EXTS = ('.f', '.f90', '.F', '.F90', '.for', '.f77')
TEST_DIR = PROJECT_ROOT / 'tests'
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
# (tests/CMakeLists.txt -> deepf2c_add_runtime), and the runner reaches it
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
BLACKLIST_PATH = TEST_DIR / 'blacklist.json'
CACHE_DIR = TEST_DIR / 'cache'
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

# status values.  Build-stage failures carry a distinct status per stage so
# the chain can be broken exactly where it fails (convert → C++ build →
# Fortran build → run/diff):
#   CONVERT_FAIL      — deepf2c produced no artifacts for the test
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


def discover_tests() -> list[str]:
    """Discover all test kinds: e2e_single, e2e_multi, codegen_check,
    e2e_gen, unit (pytest test_*.py) and runtime (tests/runtime/*.cpp)."""
    tests: set[str] = set()
    for d in (SINGLE_DIR, CODEGEN_CHECK_DIR):
        if not d.is_dir():
            continue
        for entry in d.iterdir():
            if entry.suffix.lower() in FORTRAN_EXTS:
                tests.add(entry.stem)
    if MULTI_DIR.is_dir():
        for entry in MULTI_DIR.iterdir():
            if entry.is_dir() and (entry / 'CMakeLists.txt').exists():
                tests.add(entry.name)
    if MULTI_CHECK_DIR.is_dir():
        # Multi-file codegen checks: one directory per check holding an
        # f2c_check.txt.  Registered the same way e2e_multi is — the
        # directory name IS the test name, and tests/CMakeLists.txt scans
        # the same directories, so neither side keeps a drifting list.
        for entry in MULTI_CHECK_DIR.iterdir():
            if entry.is_dir() and (entry / 'f2c_check.txt').is_file():
                tests.add(entry.name)
    if GEN_DIR_TESTS.is_dir():
        # One directory per test, its NAME being the test name — the same
        # convention e2e_multi uses, and the same one tests/CMakeLists.txt
        # scans, so neither side keeps a list that can drift from the other.
        # A test is a directory holding both halves of the pair.
        for entry in GEN_DIR_TESTS.iterdir():
            if entry.is_dir() and (entry / 'gen.py').is_file() \
                    and (entry / 'check.py').is_file():
                tests.add(entry.name)
    for unit_dir in pytest_test_dirs():
        for entry in unit_dir.iterdir():
            if entry.suffix == '.py' and entry.name.startswith('test_') \
                    and entry.name != 'conftest.py':
                tests.add(entry.stem)
    if RUNTIME_DIR.is_dir():
        for entry in RUNTIME_DIR.glob('*.cpp'):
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
    They are detected by the absence of the standard deepf2c_add_convert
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
        if 'deepf2c_add_convert' not in (d / 'CMakeLists.txt') \
                .read_text(errors='replace'):
            return KIND_CUSTOM
        return KIND_E2E_MULTI
    return KIND_E2E_SINGLE


def is_codegen_check(name: str) -> bool:
    """Codegen-check tests are converted but not run; correctness is checked
    by structural CHECK assertions (f2c_check) via the CMake convert target."""
    return classify_test(name) == KIND_CODEGEN_CHECK


def has_fortran_reference(name: str) -> bool:
    """True when *name* builds a Fortran reference executable.

    That is e2e (a .f source) and NOT the two kinds whose inputs are not
    Fortran at all: a codegen-check (whose .f only feeds the converter) and
    a runtime probe (a .cpp).  They gate the Fortran-output cache and the
    reference build the same way, so they share one predicate rather than
    each testing the kinds it happens to know about.
    """
    kind = classify_test(name)
    return kind != KIND_CODEGEN_CHECK and kind != KIND_RUNTIME


def load_blacklist() -> dict[str, set[str]]:
    """Load blacklist.json, merging the ``common`` group into both compiler
    groups.

    blacklist.json has three groups: ``gfortran`` / ``ifort`` (the test is
    SKIPped for that compiler) and ``common`` (SKIPped for ALL configs).
    ``common`` is folded into both compiler groups here, so every consumer
    that reads ``bl['gfortran']``/``bl['ifort']`` automatically gets the
    common semantics; ``common`` is kept as its own key too (the full-table
    sync uses the union across groups to mark a test blacklisted anywhere).
    """
    if not BLACKLIST_PATH.exists():
        return {}
    bl = {k: set(v) for k, v in json.load(BLACKLIST_PATH.open()).items()}
    common = bl.pop('common', set())
    for fc in ('gfortran', 'ifort'):
        bl.setdefault(fc, set()).update(common)
    bl['common'] = common
    return bl


def intel_env() -> dict:
    """Environment with Intel oneAPI loaded (ifort runtime), if available."""
    env = {**os.environ}
    ivar = '/opt/intel/oneapi/setvars.sh'
    if os.path.isfile(ivar):
        out = subprocess.run(f"bash -c 'source {ivar} 2>/dev/null && env'",
                             shell=True, capture_output=True, text=True)
        for line in out.stdout.splitlines():
            if '=' in line:
                k, v = line.split('=', 1)
                env[k] = v
    return env


def txt_path(name: str, fc_short: str, int8: bool) -> Path:
    return CACHE_DIR / f'{name}_{fc_short}_{"i8" if int8 else "i4"}.txt'


# ── backend (CMake/Ninja/CTest) — the only place build details live ──
def _build_dir(fc: str, int8: bool) -> Path:
    # v2 prefix so v1's build_test_* dirs are never touched.
    return PROJECT_ROOT / f'build_test_v2_{"i8" if int8 else "i4"}_{compiler_short(fc)}'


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


def run_config(fc: str, int8: bool, selected: list[str],
               jobs: int | None = None,
               mode: str = 'release', cc: str = 'g++',
               on_result=None, phase_out=None) -> list[RunResult]:
    """Run tests for one (fc, int8) configuration. Returns per-test results.

    ``phase_out`` — optional ``Callable[[dict], None]``; called once with
    this config's per-phase wall times (configure / convert / cache /
    build+run).  Reports its OWN dict (the caller decides how to fold
    configs together), and only at a normal return — a configure failure
    returns early with nothing to report.

    ``on_result`` — optional ``Callable[[RunResult], None]`` invoked the
    moment each result is known (live progress display).  It must not
    mutate the results list.

    Three phases — the results cache only shortcuts the EXPENSIVE parts
    (compile + run), never the conversion:

      A. convert: ninja runs the ``f2c_<t>_convert`` targets; CMake's
         DEPENDS graph decides whether deepf2c must re-run (any src/ .py,
         runtime .h or test-source change).
      B. results cache: after conversion, tests whose generated artifact
         set is bit-identical to the cached one (content md5) are
         redundant — an src/ change that did not alter a test's .cpp set
         skips its compile+run.  Cached results are reused as-is.
      C. compile + run (ninja cpp/fortran targets + ctest) for the rest.

    This function is the build-system boundary: everything CMake/Ninja/
    CTest specific lives inside it.
    """
    # Named _ph, not _t: run_config already binds `_t` as a test name.
    _ph: dict[str, float] = {'_last': time.monotonic()}

    def _lap(label: str) -> None:
        now = time.monotonic()
        _ph[label] = _ph.get(label, 0.0) + (now - _ph['_last'])
        _ph['_last'] = now

    jobs = _resolve_jobs(jobs)
    fc_short = compiler_short(fc)
    build_dir = _build_dir(fc, int8)
    blacklist = load_blacklist()
    bl = blacklist.get(fc_short, set())

    # missing tests
    all_tests = discover_tests()
    known = set(all_tests)
    results: list[RunResult] = []
    missing = [t for t in selected if t not in known]
    active = [t for t in selected if t in known and t not in bl]
    for t in missing:
        r = RunResult(t, fc, int8, NOT_FOUND, detail='test not found')
        results.append(r)
        if on_result:
            on_result(r)
    for t in sorted(set(selected) & bl):
        r = RunResult(t, fc, int8, SKIP, detail='blacklisted')
        results.append(r)
        if on_result:
            on_result(r)
    # unit tests never reach the CMake backend (run_all dispatches them to
    # pytest); defend direct run_config calls.
    for t in [t for t in active if classify_test(t) in PYTEST_KINDS]:
        r = RunResult(t, fc, int8, SKIP, detail='pytest test (run once, not per config)')
        results.append(r)
        if on_result:
            on_result(r)
    active = [t for t in active if classify_test(t) not in PYTEST_KINDS]

    if not active:
        return results

    build_env = intel_env()
    _bt = {'debug': 'Debug', 'release': 'Release',
           'd': 'Debug', 'r': 'Release'}[mode]

    # ── CMake configure (ninja is incremental — never wipe build_dir) ──
    cfg_cmd = ['cmake', '-G', 'Ninja', '-S', str(TEST_DIR), '-B', str(build_dir),
               f'-DCMAKE_BUILD_TYPE={_bt}',
               f'-DFC_COMPILER={fc_short}',
               f'-DCMAKE_Fortran_COMPILER={fc}',
               f'-DCMAKE_CXX_COMPILER={cc}',
               f'-DINT8={"ON" if int8 else "OFF"}',
               # ninja must never regenerate build.ninja: run_config always
               # re-runs cmake configure explicitly, so the self-regeneration
               # rule would only ever rewrite the 36MB build.ninja for nothing.
               '-DCMAKE_SUPPRESS_REGENERATION=ON']
    if int8:
        cfg_cmd.append('-DREAL8=ON')
        # gfortran -r8 pairs -fdefault-double-8 so DOUBLE PRECISION stays
        # 8 bytes (f2c_r8 = double; gfortran's 16-byte binary128 has no
        # C++ equivalent — see src/runtime/common.h).  Present for ifort
        # too (option is a no-op there); the flag change bumps the cmake
        # fingerprint below so existing build dirs reconfigure with the
        # new Fortran flags.
        cfg_cmd.append('-DGFORTRAN_DP8=ON')
    build_dir.mkdir(parents=True, exist_ok=True)
    # Skip configure when the build dir is already configured for this
    # (fc, int8, build-type) configuration.  Measured: configure is
    # ~25 s per config and is the dominant single-test cost (agent runs
    # test.py ~40x per loop, each paying a fresh configure → 4 configs ×
    # 25 s ≈ 100 s of pure overhead).  A surviving CMakeCache + build.ninja
    # is the proof of a prior successful configure; ninja's DEPENDS graph +
    # CMAKE_SUPPRESS_REGENERATION cover incremental correctness, and the
    # test-set changes that genuinely require a reconfigure are handled at
    # the purge level (build dir wiped when the test list moved, so the
    # cache is gone → configure re-runs).  A stale CMakeCache under a
    # DIFFERENT configuration would only occur if purge failed to fire for
    # a moved test set; the fingerprint below catches parameter drift.
    # The fingerprint must cover the cmake SOURCES too, not just the argv:
    # the Fortran flags live in tests/cmake/deepf2c_test.cmake, so editing
    # them there would otherwise leave a warm build dir silently compiling
    # against the old flags — the exact failure the argv fingerprint was
    # added for (see the -fdefault-double-8 note below).
    cfg_fp = '\x00'.join(cfg_cmd + _cmake_source_fp())
    cfg_log = build_dir / 'cmake_config.log'
    fp_file = build_dir / '.cmake_config.fp'
    cache_ok = (build_dir / 'CMakeCache.txt').exists() \
        and (build_dir / 'build.ninja').exists()
    if cache_ok and fp_file.exists() and fp_file.read_text('utf-8') == cfg_fp:
        pass  # warm: build.ninja + gen/<test>/ already reflect these args
    elif cache_ok and not fp_file.exists():
        # Legacy dir configured before the fingerprint existed — trust the
        # cache (the graph is a proof of a prior configure), record the
        # fingerprint so future runs skip.
        try:
            fp_file.write_text(cfg_fp, encoding='utf-8')
        except OSError:
            pass
    else:
        # Fresh dir, or a configuration-parameter change since the last run
        # (fingerprint mismatch): re-run cmake so e.g. a Fortran-flags
        # change actually reaches the build.  A mismatched fingerprint must
        # NOT trust the stale cache — ninja would keep building against the
        # old flags (gap_matmul_module_array_rhs: -fdefault-double-8 was
        # silently swallowed and the DOUBLE PRECISION ABI stayed broken).
        code, _ = _cmake(cfg_cmd, build_env, cfg_log)
        if code != 0:
            for r in _results_for(active, fc, int8, BUILD_FAIL,
                                  detail='cmake configure failed'):
                results.append(r)
            return results
        try:
            fp_file.write_text(cfg_fp, encoding='utf-8')
        except OSError:
            pass
    # CMake creates a gen/<test>/ dir for EVERY test at configure time
    # (RUNTIME_OUTPUT_DIRECTORY / Fortran module-dir generation), so a
    # single-stem run would otherwise leave hundreds of empty dirs behind.
    # Prune to the current run's tests immediately — gen/ then only ever
    # holds the stems actually built.
    _lap('configure (cmake)')
    _prune_gen_dirs(build_dir, set(active))

    # blacklist: bl already has common merged into gfortran/ifort (see
    # load_blacklist), so any blacklisted test is skipped here.
    todo = [t for t in active if t not in bl]
    skip_extra = [t for t in active if t not in todo]
    for t in skip_extra:
        r = RunResult(t, fc, int8, SKIP, detail='blacklisted')
        results.append(r)
        if on_result:
            on_result(r)

    # custom scenario tests (hand-written CMakeLists, own validation
    # method) skip the convert/cache pipeline entirely; standard tests go
    # through the three phases.
    #
    # runtime probes skip it for the same reason and by the same mechanism:
    # they have no Fortran source and no f2c_<t>_convert target, so the
    # convert phase can never put them in `converted` — and a test that
    # never reaches phase_c is a test that never gets a result.  They are
    # built and judged by their own ctest (deepf2c_add_runtime), which is
    # the only verdict they have.
    _skips_convert = (KIND_CUSTOM, KIND_RUNTIME)
    custom = [t for t in todo if classify_test(t) == KIND_CUSTOM]
    runtime_todo = [t for t in todo if classify_test(t) == KIND_RUNTIME]
    std_todo = [t for t in todo if classify_test(t) not in _skips_convert]

    # Which ninja targets actually exist?  Hand-written CMakeLists may
    # omit f2c_<t>_convert or define custom targets — requesting a
    # non-existent target makes ninja fail the whole invocation, so every
    # target list is filtered against this set (safety net on top of the
    # explicit custom classification).
    ninja_targets = _ninja_targets(build_dir, build_env)
    has_convert = {t for t in std_todo
                   if f'f2c_{t}_convert' in ninja_targets}
    conv_targets = [f'f2c_{t}_convert' for t in sorted(has_convert)]

    # ── Progress: per-phase counters (each starts from 0) ──
    # The bar shows ONE phase at a time: [convert k/N] <stem>: op.
    # When a phase ends its final counter stays on screen.  Counts of
    # PASS/DIFF/etc live ONLY in the final summary table.
    _prog = getattr(getattr(on_result, '__self__', None),
                    'phase_done', None)
    _prog_phase = getattr(getattr(on_result, '__self__', None),
                          'phase', None)
    _prog_end = getattr(getattr(on_result, '__self__', None),
                        'end_phase', None)
    _prog_op = getattr(getattr(on_result, '__self__', None),
                       'operating', None)
    _prog_setcfg = getattr(getattr(on_result, '__self__', None),
                           'set_config', None)
    if _prog_setcfg:
        _prog_setcfg(f'{"i8" if int8 else "i4"}_{fc_short}')
    # ── Phase A: convert (ninja decides per test whether deepf2c re-runs) ──
    if _prog_phase:
        _prog_phase('convert', len(conv_targets))
    conv_log = build_dir / 'cmake_convert.log'
    if conv_targets:  # never run bare `ninja` — it would build ALL
        conv_cmd = ['ninja', '-k', '0']
        if jobs > 1:
            conv_cmd += ['-j', str(jobs)]

        def _conv_on_line(line: str) -> None:
            # ninja convert output: "  [k/N] [f2c] <stem>" — the current
            # stem (no extension; a multi-file case shares one stem).
            if _prog_op:
                m = re.search(r'\[f2c\]\s+(\S+)', line)
                if m:
                    _prog_op(m.group(1), 'converting')

        _cmake(conv_cmd + conv_targets, build_env, conv_log, cwd=build_dir,
               on_line=_conv_on_line if _prog_op else None)
    if _prog:
        # Convert is a fast batch: count the whole phase as done at once
        # (ninja may skip no-op targets; the bar still reaches its total).
        _prog(len(conv_targets))
    if _prog_end:
        _prog_end()
    # A convert target may legitimately produce no artifacts ("nothing to
    # convert" no-op, e.g. multi_fallback_subdir whose validation runs in
    # its own test script) — such tests are not failures, they just skip
    # the convert/cache pipeline and go straight to their own CTest.
    converted = {t for t in has_convert
                 if any((build_dir / 'gen' / t).glob('*.cpp'))
                 or any((build_dir / 'gen' / t).glob('*.h'))}
    # Transient-failure guard: a conversion that failed under load is
    # retried once, serialized — tests must not permanently fail because
    # of a sibling's resource pressure.
    convert_failed = [t for t in sorted(has_convert) if t not in converted]
    if convert_failed:
        retry_log = build_dir / 'cmake_convert_retry.log'
        _cmake(['ninja', '-k', '0', '-j', '1']
               + [f'f2c_{t}_convert' for t in convert_failed],
               build_env, retry_log, cwd=build_dir)
        retried = {t for t in convert_failed
                   if any((build_dir / 'gen' / t).glob('*.cpp'))
                   or any((build_dir / 'gen' / t).glob('*.h'))}
        converted |= retried
        convert_failed = [t for t in convert_failed if t not in retried]
    for t in convert_failed:
        r = RunResult(t, fc, int8, CONVERT_FAIL,
                      detail='convert failed'
                      + _convert_error(t, conv_log,
                                       build_dir / 'cmake_convert_retry.log'))
        results.append(r)
        if on_result:
            on_result(r)
        # Stale-artifact guard: a failed conversion must not leave the
        # previous run's .cpp in gen/<test>, or ninja's incremental build
        # would report a false BUILD_FAIL on the NEXT run from that stale
        # artifact (the 2026-08-07 incident the old unconditional purge
        # was guarding against).  Targeted cleanup replaces the full-dir
        # purge for this purpose — precise, and it preserves the build
        # cache of every unaffected test.
        for stale in (build_dir / 'gen' / t).glob('*.cpp'):
            try:
                stale.unlink()
            except OSError:
                pass
        for stale in (build_dir / 'gen' / t).glob('*.h'):
            try:
                stale.unlink()
            except OSError:
                pass
    # The Fortran reference binary is a TEST-QUALITY gate, independent of the
    # transpiler chain: a convert-failed test still gets its reference built
    # (and run, caching its output) so the edd error-to-test flow can prove
    # the Fortran itself is valid.  Its C++ build and run/diff stay skipped.
    fortran_ref = [t for t in convert_failed if has_fortran_reference(t)
                   and f'f2c_{t}_{fc_short}' in ninja_targets]
    _drop_module_dirs(build_dir)

    _lap('convert (ninja f2c targets)')
    # ── Phase B: results cache on the re-converted artifact content ──
    cached: list[RunResult] = []
    to_build: list[str] = []
    for t in converted:
        # codegen_check has no runnable artifacts — its verdict IS the
        # structural CHECK assertions, which its ctest runs via
        # f2c_check.py against the freshly generated code.  A
        # fingerprint-cached PASS would short-circuit them: the
        # src-dependent fingerprint matches whenever src/ has not moved,
        # and the all-cached early return below skips the ctest phase
        # outright.  These tests therefore always rebuild their verdict
        # rather than reusing one.
        r = None if is_codegen_check(t) else _load_cached(t, fc, int8)
        if r is not None:
            cached.append(r)
            if on_result:
                on_result(r)
        else:
            to_build.append(t)
    # A runtime probe never appears in `converted` (it has no convert step),
    # so it is never cache-loaded here — it always needs its ctest phase, and
    # leaving it out of this guard would return "all 0 tests fresh" with the
    # probe silently unjudged.
    if not to_build and not fortran_ref and not custom and not runtime_todo:
        log.action(f"cache: all {len(cached)} tests fresh — reused results/",
                   action=Action.INFO)
        # Cached results were streamed via on_result but must ALSO land in
        # the returned list (summary table / save_results / todo sync).
        results.extend(cached)
        return results

    # Cache-hit tests (partial case): their PASS results were streamed via
    # on_result but must ALSO land in `results` — otherwise the summary
    # table / save_results / todo_v2 sync never see them and a fully-green
    # stem stays open.  (The all-hit fast path above extends results too.)
    results.extend(cached)

    # ── Phase C: compile + run for the non-redundant tests ──
    # convert-failed tests were reported above and short-circuit their C++
    # build + run/diff (chain break); their Fortran reference is still built
    # via fortran_ref (test-quality gate).  Custom tests validate themselves
    # via their own CTest — no compile of converted artifacts needed.
    # Runtime probes likewise compile nothing from a conversion; their
    # f2c_<t>_cpp target is the probe itself, built and judged by its ctest.
    phase_c = to_build + custom + runtime_todo
    cached_tests = _fortran_cache(phase_c + fortran_ref, fc_short, int8)
    targets = ([f'f2c_{t}_{fc_short}' for t in phase_c
                if t not in cached_tests and not is_codegen_check(t)
                and f'f2c_{t}_{fc_short}' in ninja_targets] +
               [f'f2c_{t}_cpp' for t in phase_c if not is_codegen_check(t)
                and f'f2c_{t}_cpp' in ninja_targets] +
               [f'f2c_{t}_{fc_short}' for t in fortran_ref
                if t not in cached_tests])
    build_log = build_dir / 'cmake_build.log'
    build_failed_live: set[str] = set()   # tests already reported convert fail
    _build_done = getattr(getattr(on_result, '__self__', None),
                          'phase_done', None)
    if _prog_phase:
        # Build phase: fortran + cpp targets in ONE phase (user model:
        # each stage is its own [k/N], counting from 0).  Cache-skipped
        # tests' targets are not in `targets` — they advance instantly.
        _prog_phase('build', len(targets))
    t2 = time.monotonic()
    if targets:  # never run bare `ninja` — it would build ALL
        def _ninja_for(n_jobs: int, tgts: list[str]) -> list[str]:
            cmd = ['ninja', '-k', '0']
            if n_jobs > 1:
                cmd += ['-j', str(n_jobs)]
            return cmd + list(tgts)

        _linked = 0

        def _on_build_line(line: str) -> None:
            nonlocal _linked
            m = re.search(r'Linking (?:Fortran|CXX) executable gen/(\S+)/', line)
            if m:
                _linked += 1
                if _build_done is not None:
                    _build_done(1)
                if _prog_op is not None:
                    _prog_op(m.group(1), 'building')

        still_failed = _build_with_victim_requeue(
            _ninja_for, build_env, build_log, build_dir, jobs, list(targets),
            fc_short=fc_short, on_line=_on_build_line)
        # Reported HERE, not as the FAILED line scrolled by: a failure
        # announced during the batch cannot be taken back, and a victim that
        # completes when re-run alone must leave no failure behind
        # (see _build_with_victim_requeue).
        #
        # Keyed by TARGET, not by test: one test owns several targets (the
        # conversion, the C++ executable, the Fortran reference), and a
        # failure of one must not mark the others failed — recording it under
        # the test's name made the Fortran reference's failure also condemn
        # the C++ target, which then reported CPP_BUILD_FAIL for a test whose
        # C++ had built fine.
        for _t in sorted(still_failed):
            if _t in build_failed_live:
                continue
            build_failed_live.add(_t)
            if on_result:
                on_result(RunResult(_target_label(_t, fc_short)[1], fc, int8,
                                    BUILD_FAIL, detail='build failed'))
    if _build_done:
        # ninja skips already-built targets — reconcile so the bar
        # reaches the announced phase total.
        _build_done(len(targets) - _linked if targets else 0)
    if _prog_end:
        _prog_end()
    build_elapsed = time.monotonic() - t2

    # Build success per target (artifact existence).  A FAILED ninja step
    # recorded in build_failed_live overrides the artifact check: a stale
    # exe from an earlier successful build must not be mistaken for this
    # run's binary (gap_matmul_module_array_rhs BUILD_FAIL-masked-as-PASS).
    ok_targets: set[str] = set()
    for t in targets:
        lp, name = _target_label(t, fc_short)
        if lp == 'f2c':
            gd = build_dir / 'gen' / name
            art = next(gd.glob('*.cpp'), None) if gd.is_dir() else None
        elif lp == 'C++':
            art = build_dir / 'gen' / name / f'f2c_{name}_cpp'
        else:
            art = build_dir / 'gen' / name / f'f2c_{name}_{fc_short}'
        if art and art.exists() and t not in build_failed_live:
            ok_targets.add(t)

    fail_targets = set(targets) - ok_targets
    # Build failures are split per stage: the C++ executable failing tells a
    # transpiler story, the Fortran reference failing a test-quality one.
    cpp_failed = {_target_label(t, fc_short)[1] for t in fail_targets
                  if _target_label(t, fc_short)[0] == 'C++'}
    fortran_failed = {_target_label(t, fc_short)[1] for t in fail_targets
                      if _target_label(t, fc_short)[0] == 'Fortran'}
    built_tests = {_target_label(t, fc_short)[1] for t in ok_targets}

    _lap('build cpp+fortran (ninja)')
    # ── Prune stale/bad Fortran-output caches before diff ──
    # Caching itself happens in f2c_diff.py after a diff PASS; here we only
    # remove entries that would make the diff compare against an outdated or
    # poisoned reference (wrong-cwd error output from the pre-PASS era).
    _prune_stale_fortran_cache(built_tests, phase_c + fortran_ref, fc_short,
                               int8, build_dir)
    _drop_module_dirs(build_dir)

    # ── ctest (run-and-diff) ──
    # Chain-break: a test whose C++ OR Fortran build failed is excluded —
    # diff needs BOTH binaries.  Custom tests validate themselves via their
    # own CTest regardless of the (intentionally sometimes broken)
    # reference-build state.
    broken_build = cpp_failed | fortran_failed
    # codegen_check is INCLUDED: its ctest is the f2c_check assertion run,
    # which is its only verdict — excluding it here is what left those
    # assertions unexecuted, and the assembly then reported the test PASS
    # on `is_codegen_check` alone.  It has no C++/Fortran targets, so the
    # broken-build guard never matches it.
    runnable = [t for t in phase_c
                if t not in to_build or t not in broken_build]
    passed: set[str] = set()
    diffed: set[str] = set()
    timed_out: set[str] = set()
    not_run: set[str] = set()
    failed_other: dict[str, str] = {}   # name -> ctest's own seal text
    ctest_seen: set[str] = set()
    _ctest_done = getattr(getattr(on_result, '__self__', None),
                          'phase_done', None)
    if _prog_phase:
        _prog_phase('diff', len(runnable))
    if runnable:
        pattern = '|'.join(f'^{tn}$' for tn in runnable)
        ctest_cmd = ['ctest', '--test-dir', str(build_dir)]
        if jobs > 1:
            ctest_cmd += ['-j', str(jobs)]
        ctest_cmd += ['-R', pattern]
        ctest_log = build_dir / 'ctest_output.log'

        def _on_ctest_line(line: str) -> None:
            # Live per-test status from the ctest stream:
            # " 12/863 Test #42: name ...... Passed 0.07 sec" (parallel,
            # unordered).  Forward each completed test to on_result so the
            # progress bar updates in real time; each completed ctest is
            # one diff target on the bar.
            nonlocal passed, diffed, timed_out, not_run, failed_other, \
                ctest_seen
            m = re.search(r'Test\s+#\d+:\s+(\S+)', line)
            if not m:
                return
            name = m.group(1)
            if name in ctest_seen:
                return
            ctest_seen.add(name)
            if _ctest_done is not None:
                _ctest_done(1)
            if _prog_op is not None:
                _prog_op(name, 'diffing')
            if '***Failed' in line:
                diffed.add(name)
                # For an e2e test ctest's ***Failed IS the output diff
                # (f2c_diff.py exits 1 on mismatch).  A runtime probe has no
                # reference to diff against — its ***Failed is the probe's
                # own CHECK asserting false, so naming it a diff would send
                # the reader looking for a reference that does not exist.
                r = RunResult(name, fc, int8, DIFF,
                              detail='output diff'
                              if classify_test(name) != KIND_RUNTIME
                              else 'runtime probe assertions failed')
            elif '***Timeout' in line:
                timed_out.add(name)
                r = RunResult(name, fc, int8, TIMEOUT, detail='ctest timeout')
            elif '***Not Run' in line:
                # A test ctest could not execute (BAD_COMMAND, missing
                # dependency, ...) must surface as a failure, never as
                # PASS — registering it in ctest_seen alone would make the
                # assembly below report it green (the gap_same_name_contains
                # BAD_COMMAND incident: the test never ran, yet the summary
                # showed 0 FAIL).
                not_run.add(name)
                r = RunResult(name, fc, int8, BUILD_FAIL,
                              detail='ctest not run')
            elif ' Passed ' in line:
                passed.add(name)
                r = RunResult(name, fc, int8, PASS)
            else:
                # Any OTHER seal ctest can print is a failure — "***Exception:
                # SegFault" above all, but also "***Failed to build" and
                # anything a future ctest names.  This branch used to just
                # `return`, which left the name in ctest_seen and in NO
                # status set, and the assembly below then reported it PASS.
                # e2e never exposed that (f2c_diff.py only ever exits 0 or 1,
                # so ctest only ever prints Passed or ***Failed); a runtime
                # probe that CRASHES is a real outcome, so the silent pass
                # became reachable the moment this kind existed.
                tail = re.sub(r'\s+', ' ',
                              line.split('...')[-1]).strip(' .')
                failed_other[name] = tail
                r = RunResult(name, fc, int8, BUILD_FAIL,
                              detail=tail or 'ctest reported a failure')
            if on_result:
                on_result(r)

        code, lines = _cmake(ctest_cmd, build_env, ctest_log,
                             on_line=_on_ctest_line)
    if _ctest_done and runnable:
        # Reconcile any ctest not streamed (e.g. skipped) so the bar
        # reaches the announced total.
        _ctest_done(len(runnable) - len(ctest_seen))
    if _prog_end:
        _prog_end()

    _lap('ctest (run + diff)')
    # ── Assemble results ──
    # EVERY test in phase_c must land in `results` — run_config's contract
    # is "return the full per-test result list" (consumers: summary table,
    # save_results, todo_v2 sync).  Tests already streamed live via
    # on_result (ctest / build phase) are re-appended here WITHOUT calling
    # on_result again (no duplicate progress lines).
    for t in sorted(phase_c):
        if t in to_build and t in cpp_failed:
            status, detail = CPP_BUILD_FAIL, 'c++ build failed'
        elif t in to_build and t in fortran_failed:
            status, detail = FORTRAN_BUILD_FAIL, 'fortran build failed'
        elif t in build_failed_live or any(
                tg in build_failed_live
                for tg in (f'f2c_{t}_cpp', f'f2c_{t}_{fc_short}',
                           f'f2c_{t}_convert')):
            status, detail = BUILD_FAIL, 'build failed'
        elif t in ctest_seen:
            if t in timed_out:
                status, detail = TIMEOUT, 'ctest timeout'
            elif t in diffed:
                status, detail = DIFF, (
                    'output diff' if classify_test(t) != KIND_RUNTIME
                    else 'runtime probe assertions failed')
            elif t in not_run:
                status, detail = BUILD_FAIL, 'ctest not run'
            elif t in failed_other:
                status, detail = BUILD_FAIL, \
                    failed_other[t] or 'ctest reported a failure'
            elif t in passed:
                status, detail = PASS, ''
            else:
                # ctest named the test but sealed it with nothing recorded
                # above.  A verdict this cannot interpret is a FAILURE —
                # defaulting it to PASS is what let a SEGFAULTing runtime
                # probe report green.
                status, detail = BUILD_FAIL, 'ctest reported no verdict'
        elif t in timed_out:
            status, detail = TIMEOUT, 'ctest timeout'
        elif t in diffed:
            status, detail = DIFF, 'output diff'
        elif t in passed:
            status, detail = PASS, ''
        elif is_codegen_check(t):
            # Reaching here means no ctest verdict was recorded for a
            # codegen-check test — its convert target produced no artifacts
            # to assert against, or the test never reached ctest.  Its
            # correctness IS those assertions, so an unrun assertion is a
            # failure, not a pass.  Reporting PASS on `is_codegen_check`
            # alone is what hid eight unexecuted CHECK sets.
            status, detail = BUILD_FAIL, 'codegen-check CHECK did not run'
        elif classify_test(t) == KIND_RUNTIME:
            # Same reasoning: a runtime probe's verdict IS its ctest (the
            # probe's exit status).  No verdict means it was not judged,
            # which is not a pass.
            status, detail = BUILD_FAIL, 'runtime probe ctest did not run'
        else:
            status, detail = BUILD_FAIL, 'no artifact'
        r = RunResult(t, fc, int8, status,
                      elapsed=build_elapsed, detail=detail)
        results.append(r)
        if on_result and t not in ctest_seen and not any(
                tg in build_failed_live
                for tg in (f'f2c_{t}_cpp', f'f2c_{t}_{fc_short}',
                           f'f2c_{t}_convert')):
            on_result(r)
    if phase_out is not None:
        _ph.pop('_last', None)
        phase_out(dict(_ph))
    return results


def _results_for(tests: list[str], fc: str, int8: bool,
                 status: str, detail: str) -> list[RunResult]:
    return [RunResult(t, fc, int8, status, detail=detail) for t in tests]


def _target_label(t: str, fc_short: str) -> tuple[str, str]:
    if t.endswith('_convert'):
        return 'f2c', t.removeprefix('f2c_').removesuffix('_convert')
    if t.endswith('_cpp'):
        return 'C++', t.removeprefix('f2c_').removesuffix('_cpp')
    return 'Fortran', t.removeprefix('f2c_').removesuffix(f'_{fc_short}')


# ── Resource limits ─────────────────────────────────────────────────
#
# A build must not be able to take the machine down.  Two things already
# bound it: parallelism (one worker per config, the cores split between them,
# so the number of concurrent compile jobs never exceeds the core count) and
# each job's size (a GENERATED test emits its cases as several SUBROUTINEs so
# no single C++ function gets big enough for the optimizer to explode on —
# see tests/e2e_gen/*/gen.py).
#
# Neither is a WALL, and this machine OOMed four times proving it: a 4952-case
# matrix became ONE 9915-line C++ function, cc1plus peaked at 13-20 GB on it,
# and with no cgroup in the way the kernel's global OOM killer roamed the
# machine and killed unrelated processes.  A test that ignores its unit
# budget, or a future generator that does, must fail ITSELF — not the desktop.
#
# So every external command runs inside a memory cgroup whose budget is
# derived from what the machine HAS, not from a constant tuned to this box.
# Exceeding it kills that command (exit 137) and the build reports a failure.
_MEM_BUDGET: int | None = None      # per-config bytes; None = no wall
_MEM_BUDGET_MIN = 1 << 30           # a build needs at least this much
_MEM_BUDGET_MAX = 32 << 30          # ...and never needs more than this
_CAN_CGROUP: bool | None = None


def _mem_budget_bytes(configs: int = 1) -> int:
    """Per-config memory budget derived from the machine, not a constant.

    ``MemAvailable`` is what the kernel believes it can hand out without
    swapping — the honest measure of "what this machine has free right now",
    and the same number means the right thing on a 16 GB laptop and on a
    512 GB server.  Four fifths of it, split across the configs that build in
    parallel, leaves room for the desktop and for the test framework itself.
    """
    try:
        for line in Path('/proc/meminfo').read_text().splitlines():
            if line.startswith('MemAvailable:'):
                avail = int(line.split()[1]) * 1024
                break
        else:
            return _MEM_BUDGET_MAX
    except (OSError, ValueError, IndexError):
        return _MEM_BUDGET_MAX
    per = int(avail * 0.8) // max(1, configs)
    return max(_MEM_BUDGET_MIN, min(per, _MEM_BUDGET_MAX))


def _systemd_run_available() -> bool:
    """Whether a transient user scope can be created (probed once)."""
    global _CAN_CGROUP
    if _CAN_CGROUP is None:
        try:
            r = subprocess.run(['systemd-run', '--user', '--scope', '-q',
                                '-p', 'MemoryMax=1G', 'true'],
                               capture_output=True, timeout=30)
            _CAN_CGROUP = r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            _CAN_CGROUP = False
    return _CAN_CGROUP


def _mem_capped(cmd: list[str]) -> list[str]:
    """*cmd*, wrapped so it and its descendants cannot exceed the budget.

    Verified before relying on it: a scope preserves the environment (so the
    Intel PATH from :func:`intel_env` survives), the cwd, and the command's
    exit code.

    A no-op when there is no budget or no cgroup support (a container, a
    non-systemd host): the wall is best-effort infrastructure, the build is
    not, and losing the wall must never lose the build.
    """
    if not _MEM_BUDGET or not _systemd_run_available():
        return cmd
    return ['systemd-run', '--user', '--scope', '-q',
            '-p', f'MemoryMax={_MEM_BUDGET}', '-p', 'MemorySwapMax=0',
            *cmd]


def _cmake(cmd: list[str], env: dict, log_path: Path,
           cwd: Path = PROJECT_ROOT,
           on_line=None, append: bool = False) -> tuple[int, list[str]]:
    """Run a subprocess, tee output to *log_path*, return (rc, lines).

    Every external command goes through here, so this is where the memory
    cgroup is applied (see _MEM_BUDGET).  A command the kernel kills for
    exceeding it surfaces as rc 137 — see :func:`_cgroup_kill`, which is what
    a caller should ask; a bare 137 does not by itself say the wall fired.

    ``on_line`` — optional ``Callable[[str], None]`` invoked per output
    line as it is produced (live progress parsing, e.g. ctest status).

    ``append`` — keep what is already in the log instead of truncating it, so
    a retry after a kill leaves the killed attempt's output in place.  The
    evidence of WHY it was killed is the first thing a later reading looks
    for, and truncating on retry would throw it away.
    """
    lines: list[str] = []
    with log_path.open('a' if append else 'w', encoding='utf-8') as lf:
        p = subprocess.Popen(_mem_capped(cmd), stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True,
                             bufsize=1, env=env, cwd=cwd)
        assert p.stdout is not None
        for raw in p.stdout:
            line = raw.rstrip()
            lines.append(line)
            lf.write(line + '\n')
            lf.flush()
            if on_line:
                on_line(line)
        rc = p.wait()
    return rc, lines


def _cgroup_kill(rc: int) -> bool:
    """Did the memory wall WE set kill this command?

    SIGKILL is 137 (128 + 9), and a bare 137 proves nothing about WHO sent it
    — any SIGKILL looks identical, including systemd's own scope teardown.  So
    this is only true when the command ran under a cgroup budget we applied
    that systemd actually honoured.

    It is NOT the build's failure verdict, and nothing retries on it.  A
    pressure kill is told apart from a real error by RE-RUNNING the failed
    target alone and reading the outcome — see
    :func:`_build_with_victim_requeue` for why that beats any inference from
    the exit code.
    """
    return rc == 137 and bool(_MEM_BUDGET) and _systemd_run_available()


def _build_with_victim_requeue(cmd_for, env: dict, log_path: Path, cwd: Path,
                               jobs: int, targets: list[str],
                               fc_short: str = '', on_line=None,
                               is_victim=None) -> set[str]:
    """Run the batch, re-run what it failed ALONE, and return only what still
    fails — the targets that are genuinely broken.

    Under memory pressure a compile is killed and writes nothing, so the
    artifact check reports CPP_BUILD_FAIL for a stem whose code is fine — 38 of
    them in one measured run, moving with scheduling and vanishing when the
    same tests ran alone.  A healthy build pays nothing: the batch goes out
    whole at the requested parallelism and only its failures are re-run.

    **Why this needs no OOM detection.**  Every attempt to identify a pressure
    kill from outside has failed: systemd reported ``Result=success`` for a
    scope a process had been OOM-killed in; the scope's cgroup — the only place
    ``memory.events`` lives — is reclaimed when it exits, and with
    ``memory.oom.group`` set the reader is killed with the group; a bare rc 137
    is any SIGKILL.  The outcome decides instead:

        killed by pressure -> nothing written -> the work is still pending
                           -> running it alone completes it
        genuine error      -> the compiler wrote ``error:`` -> it fails the
                              same way when it is the only thing running

    So a victim is re-queued once, ALONE — which is the terminal condition:
    failing with nothing else running is a real failure.  Nothing is inferred
    from the exit code, and a genuine failure costs only the one extra attempt
    that proves it.

    **Nothing is reported from the batch.**  ``on_line`` is used for progress
    display only; the caller reports BUILD_FAIL from the set this returns, so
    a victim that completes on its own leaves no failure behind — which is the
    point, and cannot be done while the failure is announced as it scrolls by.

    *is_victim* may narrow which failures are worth re-running; the default
    re-runs every one, because the isolation attempt is what distinguishes
    them and costs nothing when it succeeds.
    """
    failed: set[str] = set()

    def _watch(line: str) -> None:
        if line.startswith('FAILED:'):
            # ninja names the failing step's output path, which embeds the
            # target; match against the targets we asked for rather than
            # re-deriving a name from the path.
            failed.update(t for t in targets if t in line)
        if on_line is not None:
            on_line(line)

    _cmake(cmd_for(jobs, targets), env, log_path, cwd=cwd, on_line=_watch)
    # A step that died without a recognizable FAILED line is caught by its
    # missing artifact — the same criterion the caller's success check uses.
    failed |= {t for t in targets
               if not _artifact_present(cwd, t, fc_short)}
    if is_victim is not None:
        failed = {t for t in failed if is_victim(t)}
    if not failed:
        return set()

    still: set[str] = set()
    for t in sorted(failed):
        log.action(
            f'build target {t} failed in the batch — re-running it alone to '
            f'tell memory pressure from a real error',
            action=Action.INFO)
        rc, _ = _cmake(cmd_for(1, [t]), env, log_path, cwd=cwd,
                       on_line=on_line, append=True)
        if rc != 0 or not _artifact_present(cwd, t, fc_short):
            still.add(t)
    return still


def _artifact_present(build_dir: Path, target: str, fc_short: str) -> bool:
    """Does *target*'s artifact exist?  The build's own success criterion.

    *fc_short* is required to read a Fortran target's name back out of its
    label — ``f2c_<name>_<fc>`` cannot be split without knowing ``<fc>``, and
    passing '' silently leaves the suffix on the name, which then never
    matches an artifact and reports a healthy target as failed.
    """
    label, name = _target_label(target, fc_short)
    if label == 'f2c':
        gd = build_dir / 'gen' / name
        return bool(next(gd.glob('*.cpp'), None)) if gd.is_dir() else False
    if label == 'C++':
        return (build_dir / 'gen' / name / f'f2c_{name}_cpp').exists()
    # A Fortran target's file is named by its COMPILER (f2c_<name>_gfortran),
    # not by the 'Fortran' label this function gets back — spelling the label
    # here looks for f2c_<name>_Fortran, which never exists.
    return (build_dir / 'gen' / name / f'f2c_{name}_{fc_short}').exists()


def _convert_error(test: str, *logs: Path) -> str:
    """Extract a short error excerpt for *test* from conversion logs, for
    the BUILD_FAIL detail (empty when nothing relevant is found)."""
    for log_path in logs:
        if not log_path.is_file():
            continue
        lines = log_path.read_text(encoding='utf-8',
                                   errors='replace').splitlines()
        for i, line in enumerate(lines):
            if test in line and ('FAILED' in line or 'Traceback' in line
                                 or 'rror' in line):
                ctx = lines[max(0, i - 1):i + 4]
                excerpt = ' | '.join(x.strip() for x in ctx if x.strip())
                return ': ' + excerpt[:220]
    return ''


def _ninja_targets(build_dir: Path, build_env: dict) -> set[str]:
    """All ninja target names for *build_dir* (via ``ninja -t targets all``).

    Used to filter target requests: a non-existent target makes ninja fail
    the whole invocation, and hand-written test CMakeLists (custom tests
    like e2e_multi/multi_fallback) do not define the standard f2c_<t>_
    convert/cpp/<fc> targets."""
    log_path = build_dir / 'cmake_targets.log'
    rc, lines = _cmake(['ninja', '-t', 'targets', 'all'], build_env,
                       log_path, cwd=build_dir)
    if rc != 0:
        return set()
    targets: set[str] = set()
    for line in lines:
        m = re.match(r'([^:]+):', line)
        if m:
            targets.add(m.group(1).strip())
    return targets


def _fortran_cache(todo: list[str], fc_short: str, int8: bool) -> set[str]:
    """Return tests whose cached .txt is fresh (skip Fortran build).

    A cache only counts as fresh when it is newer than every source AND its
    content is not a poisoned runtime-failure text — a bad entry must not
    skip the Fortran build, or the diff runner would have no executable to
    regenerate the reference from.
    """
    cached: set[str] = set()
    for t in todo:
        if not has_fortran_reference(t):
            continue
        txt = txt_path(t, fc_short, int8)
        srcs = find_sources(t)
        if not (txt.is_file() and srcs
                and txt.stat().st_mtime >= max(s.stat().st_mtime
                                               for s in srcs)):
            continue
        try:
            content = txt.read_text(errors='replace')
        except OSError:
            content = ''
        if any(p in content for p in _BAD_CACHE_PATTERNS):
            continue
        cached.add(t)
    return cached


def _drop_module_dirs(build_dir: Path) -> None:
    """Remove per-test Fortran module directories from ``gen/``.

    CMake creates an empty ``gen/<test>/modules`` at configure time, and the
    Fortran compiler populates it during the build.  ``.mod`` files are
    compile-time only (recreated on the next build), so dropping the
    directory keeps gen/ down to build targets only.
    """
    for mod_dir in (build_dir / 'gen').glob('*/modules'):
        if mod_dir.is_dir():
            shutil.rmtree(mod_dir, ignore_errors=True)


def _prune_gen_dirs(build_dir: Path, keep: set[str]) -> None:
    """Drop gen/ dirs for tests NOT in the current run.

    CMake creates a ``gen/<test>/`` directory for EVERY test at configure
    time (Fortran module-dir generation), so a single-stem run would
    otherwise leave hundreds of empty dirs behind.  After convert, only the
    current run's tests keep their dirs (their artifacts build into them);
    everything else is configured-but-unbuilt and safe to remove.
    """
    for t_dir in (build_dir / 'gen').glob('*'):
        if t_dir.is_dir() and t_dir.name not in keep:
            shutil.rmtree(t_dir, ignore_errors=True)


def _prune_stale_fortran_cache(built_tests: set[str], todo: list[str],
                               fc_short: str, int8: bool,
                               build_dir: Path) -> None:
    """Delete stale/bad Fortran-output caches BEFORE the diff phase.

    Caching itself happens in f2c_diff.py *after* a diff PASS, so a cache
    file always holds a verified reference.  This pre-diff prune removes:
      - stale entries (older than ANY test source — a changed source means
        the cached reference is outdated and must be regenerated), and
      - poisoned entries whose content is a runtime failure text (the
        pre-PASS-cache era could write error output under a wrong cwd).
    Deleting them here makes the diff runner re-run the freshly built
    Fortran executable instead of comparing against an invalid reference.
    """
    for t in sorted(built_tests & set(todo)):
        if not has_fortran_reference(t):
            continue
        cache_path = txt_path(t, fc_short, int8)
        srcs = find_sources(t)
        stale = (cache_path.exists() and srcs
                 and cache_path.stat().st_mtime
                     < max(s.stat().st_mtime for s in srcs))
        bad = False
        if not stale and cache_path.exists():
            try:
                txt = cache_path.read_text(errors='replace')
            except OSError:
                txt = ''
            bad = any(p in txt for p in _BAD_CACHE_PATTERNS)
        if stale or bad:
            cache_path.unlink(missing_ok=True)


# ── aggregate API (used by test.py CLI, tdd, edd) ──────────────
def _run_unit_test(name: str, timeout: int = 300) -> RunResult:
    """Run one pytest unit test (no compiler configs — run once)."""
    test_file = pytest_test_file(name)
    assert test_file is not None, f'no unit test file for {name}'
    t0 = time.monotonic()
    vr = subprocess.run([sys.executable, '-m', 'pytest', str(test_file),
                         '-q', '-p', 'no:cacheprovider', '--no-cov'],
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
            on_result=None) -> list[RunResult]:
    """Run the requested tests across the requested configs.

    ``tests=None`` → all discovered tests. ``fc`` / ``int8`` filter configs
    (None = all).  Unit tests run once via pytest and runtime tests once via
    ctest (both kind-dispatched, no compiler configs); everything else runs
    per config through the CMake backend.  Returns flat per-(test, config)
    results.

    ``jobs=None`` (default) → use all logical cores; an explicit int pins
    the parallelism (user's "force highest core count" default).

    ``on_result`` — optional per-result callback (live progress display),
    forwarded to each ``run_config`` and used for the unit tests.
    """
    if tests is None:
        tests = discover_tests()
    elif isinstance(tests, str):
        tests = [tests]

    # Wall-clock accounting, emitted through the same interface as every
    # other line.  The phases below are SEQUENTIAL, so their sum is the
    # runner's total — which is what makes "does this add up to the run
    # tests phase" answerable.  The four compiler configs run in PARALLEL
    # inside one of those phases, so their own times overlap and a
    # per-config column could never sum; instead each worker reports its
    # internal phases (configure / convert / build / ctest) and this
    # records the SUM across configs, which is the CPU work done there.
    import time as _time
    _t_start = _time.monotonic()
    _phase: dict[str, float] = {}

    def _spend(label: str, t0: float) -> None:
        _phase[label] = _phase.get(label, 0.0) + (_time.monotonic() - t0)

    unit_tests = [t for t in tests if classify_test(t) in PYTEST_KINDS]
    # Unit tests run once via pytest (kind-dispatched, no compiler
    # configs).  Everything else — e2e single/multi, codegen-check, runtime
    # and custom — goes through ONE run_config pass per (fc, int8).  Keeping
    # a single pass per config matters: a second run_config for the same
    # config would re-run cmake configure AND prune the first call's gen/
    # artifacts (the second call then re-converts every test).  All of these
    # but e2e are config-independent, but their result naturally appears
    # once per config, which the consumers (fingerprint cache, todo_v2 sync)
    # count identically to the old replicate scheme.
    build_tests = [t for t in tests
                   if classify_test(t) not in PYTEST_KINDS]

    results: list[RunResult] = []
    _t_unit = _time.monotonic()
    for t in unit_tests:
        r = _load_cached_unit(t)
        if r is None:
            r = _run_unit_test(t)
        results.append(r)
        if on_result:
            on_result(r)
    if unit_tests:
        _spend('  unit (pytest, once)', _t_unit)

    if build_tests:
        int8_modes = [False, True] if int8 is None \
            else ([True] if int8 == 8 else [False])
        fc_list = ['ifort', 'gfortran'] if fc is None else [fc]
        configs = [(f, i8) for i8 in int8_modes for f in fc_list]
        _t_cfg = _time.monotonic()
        per_config: list[dict] = []
        results += _run_configs(configs, build_tests, jobs=jobs,
                                mode=mode, cc=cc, on_result=on_result,
                                phase_out=per_config)
        # The configs ran in PARALLEL, so their wall clock is one window;
        # each worker's internal phases are summed across configs, which is
        # the CPU time those phases cost.  Both are reported: the window is
        # what the whole run waited for, the sums are where it went.
        _phase['  configs (4 in parallel, WALL)'] = _time.monotonic() - _t_cfg
        for d in per_config:
            for k, v in d.items():
                _phase[f'    {k}'] = _phase.get(f'    {k}', 0.0) + v

    _report_phase_times(_phase, _time.monotonic() - _t_start)
    return results


def _report_phase_times(phase: dict[str, float],
                        total: float) -> None:
    """Emit the runner's sequential phase breakdown through ``log.action``.

    Same interface as every other line, so it lands in the log stream (and
    the tee'd file) rather than as a bare print.  The phases are
    sequential, so their sum is *total* — the block the caller's own
    "run tests" mark measures.
    """
    log.action(f"timing — runner phases ({len(phase)}, sequential, sum "
               f"{sum(phase.values()):.1f}s of {total:.1f}s)",
               action=Action.INFO)
    for label, dt in phase.items():
        log.action(f"  {label} — {dt:.1f}s", action=Action.INFO)


def _run_config_worker(cfg, tests, jobs_per, mode, cc, phase_out=None
                       ) -> list[RunResult]:
    """Module-level worker for :func:`_run_configs` (must be picklable)."""
    f, i8 = cfg
    return run_config(f, i8, tests, jobs=jobs_per, mode=mode, cc=cc,
                      on_result=None, phase_out=phase_out)


def _run_configs(configs: list[tuple[str, bool]], tests: list[str],
                 jobs: int | None, mode: str, cc: str,
                 on_result=None, _executor=None,
                 phase_out: list | None = None) -> list[RunResult]:
    """Run *configs* in parallel (one worker process per config).

    The 4 configs (ifort/gfortran × i4/i8) are independent: each has its
    own ``build_test_v2_*`` dir and its own cmake/ninja subprocess.  They
    were historically run serially in ``run_all``; with ≥2 configs and
    enough cores the wall clock drops ~2-4×.

    Worker processes keep the module-level fingerprint caches
    (``_COMPILER_ID`` / ``_RUNTIME_FP`` / ``_FINGERPRINT_CACHE``) private
    — thread pools would race on them, process pools isolate them.  The
    shared ``on_result`` callback (live progress) is NOT picklable, so
    each worker returns its full result list; the main process folds them
    back in config order and calls ``on_result`` per result, preserving
    the streaming display.
    """
    import concurrent.futures

    # Size the per-config memory wall against the configs that will build
    # CONCURRENTLY, so the wall covers the whole run and not one worker.
    global _MEM_BUDGET
    _MEM_BUDGET = _mem_budget_bytes(len(configs))

    single = len(configs) == 1
    # Split total cores across configs so 4 configs don't oversubscribe
    # (jobs=24 × 4 = 96 on a 24-core box).  jobs=None → all cores.
    n_cores = jobs if jobs is not None else (os.cpu_count() or 1)
    jobs_per = max(1, n_cores // len(configs)) if not single else jobs

    # Each worker fills its OWN dict, so the phases come back as separate
    # entries rather than racing on one shared mapping -- and they must be
    # separate: the configs run in parallel, so summing them is summing
    # CPU time, which is the only per-config number that means anything.
    local_out: list[dict] = []
    if single:
        flat = _run_config_worker(
            configs[0], tests, jobs_per, mode, cc,
            *((local_out.append,) if phase_out is not None else ()))
    else:
        executor_factory = _executor or concurrent.futures.ProcessPoolExecutor
        with executor_factory(max_workers=len(configs)) as ex:
            mgr = None
            outs = None
            if phase_out is not None:
                # A Manager list is picklable and shared, so the worker
                # processes can append their dicts through it.
                mgr = __import__('multiprocessing').Manager()
                outs = mgr.list()
            # Pass the 6th argument ONLY when phases are being collected:
            # _run_config_worker's arity is its contract, and the tests
            # substitute a 5-parameter fake worker for it.
            future_list = [ex.submit(
                _run_config_worker, c, tests, jobs_per, mode, cc,
                *( (outs.append,) if outs is not None else () ))
                for c in configs]
            # Keep config order stable for consumers (fingerprint cache,
            # todo_v2 sync count per-config identically).
            ordered = [f.result() for f in future_list]
            flat = [r for rs in ordered for r in rs]
            if outs is not None:
                local_out = list(outs)
                mgr.shutdown()
    if phase_out is not None:
        phase_out.extend(local_out)
    if on_result is not None:
        for r in flat:
            on_result(r)
    return flat


def _load_cached_unit(name: str) -> RunResult | None:
    """Reuse the cached unit PASS when the unit file/src fingerprints match."""
    cfg = 'i4_pytest'
    if _load_fingerprint(name, cfg) != _unit_fingerprint(name):
        return None
    return RunResult(name, 'pytest', False, PASS)


# ── content fingerprints (results cache) ──────────────────────
# The CMake convert target already re-runs deepf2c whenever any src/ .py,
# runtime .h or the test source changes (DEPENDS in deepf2c_test.cmake), so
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
        hdrs = sorted((PROJECT_ROOT / 'src' / 'runtime').glob('*.h'))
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
    m = max(m, newest_mtime(PROJECT_ROOT, 'src/runtime/*.h'))
    return f'{_md5_text(text) if srcs else ""}|{m:.6f}'


def _unit_fingerprint(name: str) -> str:
    return _src_dependent_fingerprint(pytest_test_file(name))


def _fingerprint(test: str, fc: str = 'gfortran', int8: bool = False) -> str:
    """Cache fingerprint for *test* under config (fc, int8).

    e2e tests fingerprint the generated artifact set (content md5) — an
    src/ change that does not alter a test's .cpp set makes re-running that
    test redundant.  unit/codegen_check tests have no runnable artifacts and
    stay conservatively tied to src/ mtime.
    """
    kind = classify_test(test)
    if kind == KIND_RUNTIME:
        # The probe and the shared assertion header together decide the
        # verdict — a change to either must miss the cache.
        return _src_dependent_fingerprint(
            [runtime_test_file(test), RUNTIME_DIR / 'check.h'])
    if kind in (*PYTEST_KINDS, KIND_CODEGEN_CHECK):
        return _src_dependent_fingerprint(find_source(test))
    return _cpp_set_fingerprint(test, fc, int8)


def _load_cached(test: str, fc: str, int8: bool) -> RunResult | None:
    """Reuse the cached PASS for (test, config) when the fingerprint matches.

    A 'MISSING-ARTIFACTS' fingerprint never matches: a failed conversion
    must not be cached, otherwise the cache hit would prevent ninja from
    ever re-running deepf2c and the failure would be permanent."""
    cfg = f'{"i8" if int8 else "i4"}_{compiler_short(fc)}'
    fp = _fingerprint(test, fc, int8)
    if fp == 'MISSING-ARTIFACTS' or _load_fingerprint(test, cfg) != fp:
        return None
    return RunResult(test, fc, int8, PASS)


# Single-file fingerprint cache for _load_fingerprint: (path, mtime_ns,
# size, parsed-data).  See the docstring below for why the whole yaml is
# parsed at most once per process.
_FINGERPRINT_CACHE: tuple = ()


def _load_fingerprint(test: str, cfg: str) -> str | None:
    """Return the cached fingerprint for (test, cfg) or None.

    RESULTS_YAML is parsed once per process and re-parsed only when the
    file changes (path/mtime/size) — parsing the full yaml on every call
    was the dominant cost of a full-suite run (~0.18s × ~900 tests)."""
    global _FINGERPRINT_CACHE
    try:
        st = RESULTS_YAML.stat()
        key = (str(RESULTS_YAML), st.st_mtime_ns, st.st_size)
    except OSError:
        return None
    if _FINGERPRINT_CACHE and _FINGERPRINT_CACHE[:3] == key:
        data = _FINGERPRINT_CACHE[3]
    else:
        try:
            data = yaml.safe_load(RESULTS_YAML.read_text(encoding='utf-8'))
        except (OSError, yaml.YAMLError):
            return None
        _FINGERPRINT_CACHE = (*key, data or {})
    return (data or {}).get(test, {}).get(cfg)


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


def aggregate_failures(results: list[RunResult]) -> dict[str, dict]:
    """Group failing results: ``{test: {"configs": [...], "fail_type": str,
    "kind": str}}``.

    fail_type is the worst status across configs, mapped to the todo_v2
    vocabulary (BUILD_FAIL / DIFF / TIMEOUT / ...).  kind comes from
    :func:`classify_test` (unit tests are excluded — callers pass them via
    the unit_failures channel of :func:`todo_v2.generate`).
    """
    FAIL_TYPE_RANK = {CONVERT_FAIL: 6, CPP_BUILD_FAIL: 5,
                      FORTRAN_BUILD_FAIL: 4, BUILD_FAIL: 3,
                      DIFF: 2, TIMEOUT: 1}
    out: dict[str, dict] = {}
    for r in results:
        if r.status not in (PASS, SKIP):
            e = out.setdefault(r.test, {'configs': [], 'fail_type': 'OTHER'})
            e['configs'].append(r.config)
            rank = FAIL_TYPE_RANK.get(r.status, 0)
            if FAIL_TYPE_RANK.get(e['fail_type'], 0) < rank:
                e['fail_type'] = r.status
            e['kind'] = classify_test(r.test)
    return out
