#!/usr/bin/env python3
"""flow driver — a CMake-native test flow with the ORIGINAL's I/O surface.

The dependency/staleness engine is CMake+Ninja (see CMakeLists.txt); this
driver only reproduces what the original runner shows and writes:

  * the per-config run (4 configs: ifort/gfortran x i4/i8),
  * the status classification (PASS / DIFF / F2C_FAIL / CPP_FAIL / FORTRAN_FAIL),
  * the screen summary  — count.test_summary (shared with the original),
  * the todo table read/write — verify.sync_todo_v2_from_results (shared).

Nothing here computes staleness: that is entirely Ninja's job.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import inspect
import os
import re
import select
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
PROJ = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(PROJ / 'ALCorpora'))

from edd import runner, count, verify                     # noqa: E402
from alcorpora.verify import log                          # noqa: E402
from alcorpora.verify.log import Action                   # noqa: E402
try:
    from check_no_scratch_debris import cleanup_new_root_debris, snapshot_root_debris
except ImportError:
    from util.check_no_scratch_debris import (  # type: ignore[no-redef]
        cleanup_new_root_debris,
        snapshot_root_debris,
    )
try:
    from .runtime_sync import sync_runtime_headers
except ImportError:
    from runtime_sync import sync_runtime_headers  # type: ignore[no-redef]

_kind = runner.classify_test


def normalize_build_mode(mode: str | None) -> str:
    """Normalize CLI/harness build mode to ``'release'`` or ``'debug'``."""
    raw = str(mode or 'release').strip().lower()
    if raw in ('debug', 'd'):
        return 'debug'
    return 'release'


def build_dir(fc: str, int8: bool, tests_root: Path | None = None,
              mode: str = 'release') -> Path:
    root = Path(tests_root).resolve() if tests_root else None
    base = runner._build_dir(fc, int8, root)
    if normalize_build_mode(mode) == 'debug':
        return base.with_name(f'{base.name}_debug')
    return base


def _foreign_source(bd: Path) -> str | None:
    """The source dir a build dir was configured from, IF it is not HERE.

    CMake writes ``CMAKE_HOME_DIRECTORY`` into CMakeCache.txt and refuses to
    reuse a cache generated from a different source dir.  A source-directory
    rename (flow_v2 -> flow) therefore makes every existing build dir
    unconfigurable, and reconfiguring in place cannot fix it — the dir must be
    rebuilt from scratch.  Returns the stale path so the caller can log what it
    moved from, or ``None`` when the dir is fresh or already ours.
    """
    cache = bd / 'CMakeCache.txt'
    if not cache.exists():
        return None
    for ln in cache.read_text(errors='replace').splitlines():
        if ln.startswith('CMAKE_HOME_DIRECTORY:INTERNAL='):
            src = ln.split('=', 1)[1]
            return src if src != str(HERE) else None
    return None


_NINJA_PROGRESS_RE = re.compile(r'^\[(\d+)/(\d+)\]\s*(.*)$')


def _run_ninja(
    cmd: list[str],
    env=None,
    on_progress: Callable[[int, int, str], None] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess:
    """Run Ninja via Popen, streaming lines and emitting ``[n/N]`` progress.

    Preserves return code, captured output (combined into ``stdout`` with
    ``stderr=""`` so ``stdout + stderr`` holds the full log without pipe
    deadlocks), and raises ``subprocess.TimeoutExpired`` if *timeout* expires.
    """
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors='replace',
        bufsize=1,
        env=env,
    )
    assert proc.stdout is not None
    lines: list[str] = []
    deadline = None if timeout is None else time.monotonic() + timeout
    try:
        while True:
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    proc.kill()
                    proc.wait()
                    raise subprocess.TimeoutExpired(
                        cmd, timeout, output=''.join(lines), stderr='',
                    )
                ready, _, _ = select.select([proc.stdout], [], [], min(remaining, 0.5))
                if not ready:
                    continue
            line = proc.stdout.readline()
            if not line:
                break
            lines.append(line)
            if on_progress is not None:
                stripped = line.rstrip('\r\n')
                m = _NINJA_PROGRESS_RE.match(stripped.strip())
                if m:
                    try:
                        on_progress(int(m.group(1)), int(m.group(2)), stripped)
                    except Exception:
                        pass
        rem = None if deadline is None else max(0.0, deadline - time.monotonic())
        rc = proc.wait(timeout=rem)
    except subprocess.TimeoutExpired:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        raise
    finally:
        proc.stdout.close()
    return subprocess.CompletedProcess(cmd, rc, stdout=''.join(lines), stderr='')


def _run(cmd: list[str], env=None) -> subprocess.CompletedProcess:
    if cmd and cmd[0] == 'ninja' and '-t' not in cmd:
        return _run_ninja(cmd, env=env)
    return subprocess.run(cmd, capture_output=True, text=True, env=env)


def _label(fc: str, int8: bool) -> str:
    """The configuration as one token, for the start/end log lines."""
    return f"{fc} i{'8' if int8 else '4'}"


@contextmanager
def _convert_server(env: dict[str, str]):
    """Run a pre-warmed fork-zygote converter server around a Ninja build."""
    tmp_dir = tempfile.mkdtemp(prefix='f2c_conv_')
    sock_path = os.path.join(tmp_dir, 'conv.sock')
    r_fd, w_fd = os.pipe()
    proc = None
    try:
        proc = subprocess.Popen(
            [sys.executable, str(HERE / 'convert_server.py'),
             '--socket', sock_path, '--ready-fd', str(w_fd)],
            env=env,
            pass_fds=(w_fd,),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        os.close(w_fd)
        w_fd = -1
        ready, _, _ = select.select([r_fd], [], [], 15.0)
        line = os.read(r_fd, 64) if ready else b''
        os.close(r_fd)
        r_fd = -1
        if not line.startswith(b'OK'):
            log.action('[convert_server] failed to start cleanly; falling back '
                       'to direct subprocesses', action=Action.INFO)
            yield env
        else:
            ninja_env = dict(env)
            ninja_env['F2C_CONVERT_SOCKET'] = sock_path
            yield ninja_env
    finally:
        if w_fd >= 0:
            os.close(w_fd)
        if r_fd >= 0:
            os.close(r_fd)
        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            if proc.stderr:
                proc.stderr.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _cmake_fingerprint(cfg_args: list[str], tests_root: Path) -> str:
    """Everything that decides what this build dir's build.ninja SHOULD hold.

    Skipping the reconfigure means NOTHING else will regenerate it —
    CMAKE_SUPPRESS_REGENERATION keeps Ninja from re-running cmake itself, so
    this hash owns the whole decision.  Owning it means covering every input,
    or a change slips through silently (a filtered run's stale ``ONLY``
    surviving into a full run is exactly that failure, one axis of it):

      * the -D axis (compiler, width, the ONLY/SKIP sets, and the test ROOT);
      * the root itself, by path — so a configure for one test tree can never
        be reused for another (its ``-DTESTS_ROOT`` sits in cfg_args too, but
        the CACHE is the tree's own CMake sources, so an edit to the tree the
        run walks must invalidate the configure even when none of its CMake
        files changed);
      * every CMake source below the test tree and the flow — a CMakeLists
        edit changes what is registered;
      * the test set — a new/removed ``.f`` changes the GLOB.

    A missed input is not a slow run, it is a wrong one (tests reported green
    without being built), so the set is deliberately the whole input set.
    """
    parts = ['\n'.join(cfg_args), f'root:{tests_root}']
    files = []
    for base in (tests_root, HERE):
        files += list(base.rglob('CMakeLists.txt'))
        files += list(base.rglob('*.cmake'))
    # Per-e2e macro matrices change the generated target graph without
    # changing a Fortran source or CMake list; they are configure inputs too.
    files += list(tests_root.rglob('*.branch'))
    e2e_gen_dir = tests_root / 'e2e_gen'
    if e2e_gen_dir.is_dir():
        files += list(e2e_gen_dir.rglob('*.py'))
    for f in sorted(set(files)):
        try:
            st = f.stat()
            parts.append(f'{f}:{st.st_mtime_ns}:{st.st_size}')
        except OSError:
            pass
    parts.append('tests:' + ','.join(sorted(runner.discover_tests())))
    return hashlib.sha1('\n'.join(parts).encode()).hexdigest()


def _registered(bd: Path) -> list[str]:
    """The tests CMake registered, read back from ctest (no second list)."""
    out = _run(['ctest', '--test-dir', str(bd), '-N']).stdout
    return re.findall(r'Test\s+#\d+:\s+(\S+)', out)


def _not_applicable(bd: Path, fc: str, int8: bool) -> set[str]:
    """Tests declared inapplicable to this configuration in CMakeLists.txt."""
    record = bd / 'f2c_not_applicable.txt'
    if not record.is_file():
        return set()
    width = 'i8' if int8 else 'i4'
    keys = {width, f'{fc}_{width}', f'{width}_{fc}'}
    names: set[str] = set()
    for line in record.read_text(encoding='utf-8').splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] in keys:
            names.add(parts[1])
    return names


def _targets_for_tests(bd: Path, tests: list[str]) -> list[str]:
    """Resolve each test to its isolated Ninja verdict target.

    Tests registered through the shared flow own ``f2c_<name>_verdict``;
    raw tests in e2e_multi directories are wrapped as
    ``f2c_<name>_flow_verdict``. Missing targets are an infrastructure error:
    silently falling back to the default target would run the full corpus.
    """
    result = _run(['ninja', '-C', str(bd), '-t', 'targets', 'all'])
    if result.returncode != 0:
        raise RuntimeError(f"could not inspect Ninja targets in {bd}: "
                           f"{result.stderr.strip()}")
    available = {line.split(':', 1)[0].strip()
                 for line in result.stdout.splitlines() if ':' in line}
    targets = []
    missing = []
    for test in tests:
        candidates = (f'f2c_{test}_verdict', f'f2c_{test}_flow_verdict')
        target = next((name for name in candidates if name in available), None)
        if target is None:
            missing.append(test)
        else:
            targets.append(target)
    if missing:
        raise RuntimeError('registered tests have no verdict Ninja target: '
                           + ', '.join(missing))
    return targets


def _failed_stages(ninja_out: str, tests: list[str], fc: str) -> dict[str, str]:
    """Map a test to the stage whose target failed, from Ninja's FAILED lines.

    Ninja prints one FAILED line per failed edge followed by the command; the
    edge's OUTPUT is the first whitespace-separated token on that line.  Match
    the SHAPE, not a substring — a substring test on ``gen/<t>/<t>.cpp`` would
    also fire on the generated code's own compile edge
    (``.../gen/<t>/<t>.cpp.o``), reporting a C++ build failure as a conversion
    failure.

    A conversion output is ``gen/<t>/<anything>.cpp|.h``, and the basename is
    NOT required to equal the test name: an e2e_multi directory is named after
    the CHECK, not after its sources (``alt_ret_allcpp`` converts main.f and
    sub.f, so its edge's outputs are ``gen/alt_ret_allcpp/main.cpp`` …).  An
    exact-name test therefore misses its conversion failure, the test falls
    through to a stale ``verdict.txt`` and the gate reports the PASS of an era
    when the .cpp still existed — the very mask this matching exists to
    prevent.  Measured: 299 of 306 e2e_multi directories have no source named
    after their directory.  Nothing else under ``gen/<t>/`` has that shape —
    the executables end in ``_cpp``/``_<fc>``, the object files are spelled
    ``CMakeFiles/...dir/...``, and the remaining artifacts are ``.txt`` — so
    the shape is exactly the conversion edge.

    Ninja ≥1.13 prefixes the exit code, ``FAILED: [code=1] <outputs>``; taking
    ``split()[0]`` blindly then yields ``[code=1]`` and NOTHING matches — every
    build failure is left unattributed, and a stale ``verdict.txt`` from an
    earlier PASS masks it (the whole point of the verdict-as-build-artifact
    design is that a failed build cannot be a PASS).  Strip that prefix first.
    """
    fail: dict[str, str] = {}
    for m in re.finditer(r'^FAILED: (.*)$', ninja_out, re.M):
        rest = re.sub(r'^\[code=\d+\]\s*', '', m.group(1).strip())
        for out in rest.split():
            for t in tests:
                if out.startswith(f'gen/{t}/') and out.endswith(('.cpp', '.h')):
                    fail.setdefault(t, runner.CONVERT_FAIL)
                # Both spellings: flow_add_e2e names the target <t>_cpp, but an
                # e2e_multi directory builds its own and calls it f2c_<t>_cpp.
                elif out in (f'gen/{t}/{t}_cpp', f'gen/{t}/f2c_{t}_cpp') \
                        or out.startswith(f'CMakeFiles/{t}_cpp.dir/') \
                        or re.match(
                            rf'(?:.*/)?CMakeFiles/f2c_{re.escape(t)}_cpp\.dir/',
                            out) \
                        or re.match(
                            rf'(?:.*/)?CMakeFiles/'
                            rf'f2c_{re.escape(t)}_matrix_.+_cpp\.dir/',
                            out) \
                        or re.match(
                            rf'gen/{re.escape(t)}/f2c_{re.escape(t)}_'
                            rf'matrix_[^/]+_cpp$', out):
                    fail.setdefault(t, runner.CPP_BUILD_FAIL)
                elif out in (f'gen/{t}/{t}_ref', f'gen/{t}/f2c_{t}_{fc}') \
                        or out.startswith(f'CMakeFiles/{t}_ref.dir/') \
                        or re.match(
                            rf'(?:.*/)?CMakeFiles/'
                            rf'f2c_{re.escape(t)}_{re.escape(fc)}\.dir/',
                            out) \
                        or re.match(
                            rf'(?:.*/)?CMakeFiles/'
                            rf'f2c_{re.escape(t)}_matrix_.+_ref\.dir/',
                            out) \
                        or re.match(
                            rf'gen/{re.escape(t)}/f2c_{re.escape(t)}_'
                            rf'matrix_[^/]+_ref$', out):
                    fail.setdefault(t, runner.FORTRAN_BUILD_FAIL)
    return fail



def _test_elapsed_from_ninja_log(bd: Path, start_offset: int = 0) -> dict[str, float]:
    """Sum per-test edge durations (seconds) from ``.ninja_log`` since ``start_offset``."""
    nlog = bd / '.ninja_log'
    if not nlog.is_file():
        return {}
    spans: dict[str, set[tuple[int, int]]] = {}
    try:
        with nlog.open('rb') as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(start_offset if 0 < start_offset <= size else 0)
            text = fh.read().decode('utf-8', errors='replace')
    except OSError:
        return {}
    for line in text.splitlines():
        if not line or line.startswith('#'):
            continue
        parts = line.split('\t', 4)
        if len(parts) < 4:
            continue
        out = parts[3]
        idx = out.find('gen/')
        if idx < 0:
            continue
        rest = out[idx + 4:]
        t = rest.split('/', 1)[0]
        if not t:
            continue
        try:
            s_ms = int(parts[0])
            e_ms = int(parts[1])
        except ValueError:
            continue
        if e_ms >= s_ms:
            spans.setdefault(t, set()).add((s_ms, e_ms))
    return {t: sum(e - s for s, e in se) / 1000.0 for t, se in spans.items()}


def _verdicts(bd: Path, tests: list[str]) -> dict[str, str]:
    """Read each test's verdict artifact — the SINGLE status source.

    Every kind's outcome is written to ``gen/<t>/verdict.txt`` by the build
    itself (verify.py for an e2e diff, make_verdict.py for a check or a probe),
    so the driver reads what the build concluded and never re-judges a test
    whose inputs did not change.  There is no ctest pass to classify: ctest
    only re-asserts the verdicts, and the original's ``-R`` pattern over the
    whole set overflows the regex engine.
    """
    out: dict[str, str] = {}
    for t in tests:
        v = bd / 'gen' / t / 'verdict.txt'
        if v.exists():
            out[t] = v.read_text().strip()
    return out


def _ctest_names(bd: Path, names: list[str], env=None) -> dict[str, str]:
    """ctest's verdict for tests that produced no verdict artifact.

    Most tests write their verdict during the build, so nothing re-judges them.
    A few cannot: a self-contained e2e_multi directory that builds its own
    targets without the compat file, or a bespoke check whose command is its
    own script.  For exactly those, ctest IS the judge — the same way it judged
    them in the original.

    Names are handed over in bounded REGEX chunks.  One pattern for the whole
    set overflows the regex engine's expression size (the original's 1601-name
    pattern was 39 KB and made ctest run zero tests), so the set is split.
    """
    status: dict[str, str] = {}
    names = sorted(names)
    for i in range(0, len(names), 100):
        pat = '|'.join(f'^{re.escape(n)}$' for n in names[i:i + 100])
        out = _run(['ctest', '--test-dir', str(bd), '-R', pat,
                    '--output-on-failure'], env=env)
        for line in out.stdout.splitlines():
            m = re.match(r'\s*\d+/\d+\s+Test\s+#\d+:\s+(\S+)', line)
            if not m or m.group(1) not in names:
                continue
            # Seal on the whole line: ctest pads short names with dots but
            # prints the longest with only the literal separator, so a pattern
            # that consumes the whitespace before the status would misread it.
            if ' Passed ' in line:
                status[m.group(1)] = runner.PASS
            elif '***Timeout' in line:
                status[m.group(1)] = runner.TIMEOUT
            elif '***Not Run' in line or '***Failed to build' in line:
                status[m.group(1)] = runner.BUILD_FAIL
            else:
                status[m.group(1)] = runner.DIFF
    return status


def _blacklist() -> dict:
    import json
    # ``runner.BLACKLIST_PATH``, not a second spelling of ``<repo>/tests/
    # blacklist.json``: the blacklist is the REPOSITORY's policy and does not
    # follow ``--dir`` (see runner.set_test_dir), so the path has one owner.
    p = runner.BLACKLIST_PATH
    return json.loads(p.read_text()) if p.exists() else {}


def run_config(fc: str, int8: bool, selected: list[str] | None,
               on_result=None, cc: str = 'g++',
               tests_root: Path | None = None,
               mode: str = 'release',
               on_progress: Callable[[int, int, str], None] | None = None) -> list[runner.RunResult]:
    # Every configuration brackets its work with a start and an end line, so a
    # long 4-config run reports WHICH config is in flight and how each ended.
    # These go through the unified logger, so the screen and the tee'd log both
    # carry them — and its own timestamp/elapsed is the timing.
    eff_mode = normalize_build_mode(mode)
    label = _label(fc, int8) + (' [debug]' if eff_mode == 'debug' else '')
    log.action(f"[config] {label} — start", action=Action.INFO)
    # The test TREE this config builds, resolved once: discovery already ran
    # against it (set_test_dir), and every path below — the build dir, the -D
    # that tells CMake where to glob, the configure fingerprint, the
    # registration read back from ctest — has to be the same tree.
    root = Path(tests_root).resolve() if tests_root else runner.TEST_DIR
    bd_sig = inspect.signature(build_dir)
    bd = (
        build_dir(fc, int8, root, mode=eff_mode)
        if 'mode' in bd_sig.parameters
        else build_dir(fc, int8, root)
    )
    bd.mkdir(parents=True, exist_ok=True)
    sync_runtime_headers(PROJ / 'src' / 'alforce' / 'runtime', bd / '_runtime_mirror')
    bl = _blacklist()
    # The blacklist is keyed by COMPILER (``gfortran`` / ``ifort``), by BUILD
    # WIDTH (``i4`` / ``i8``), and by ``common`` for every configuration.
    #
    # The width axis is SEPARATE from the compiler one, not a qualifier on it:
    # a case that hard-codes a default width is wrong at that width whichever
    # compiler runs it — ``gap_dg_pr81509_1`` asserts ``kind(...) /= 4``,
    # which F2018 16.9.72 makes true at i4 and false at i8 for BOTH
    # compilers.  Spelling it ``gfortran_i8`` + ``ifort_i8`` would state one
    # fact twice and leave a third compiler unhandled.
    _width_key = 'i8' if int8 else 'i4'
    skip = sorted(set(bl.get(fc, []))
                  | set(bl.get(_width_key, []))
                  | set(bl.get('common', [])))
    # An 8-byte configuration promotes REAL as well as INTEGER — the original
    # runner turned REAL8 and GFORTRAN_DP8 on for every i8 run, so REAL(DOUBLE)
    # stays 8 bytes under gfortran's -fdefault-real-8.  Without it the
    # conversion types REAL as f2c_r4 and the DATA-initialised EQUIVALENCE
    # overlaps come out 0-filled (gap_equiv_data_cross_type DIFFs on i8 only).
    int_args = ['-DREAL8=ON', '-DGFORTRAN_DP8=ON'] if int8 else []
    # Keep CMake's graph complete. Subsets select verdict targets below and
    # therefore do not alter this configure fingerprint.
    only_arg = ['-DONLY=']
    # The compiler NAMES come from the config; their PATHS come from the
    # environment.  An ifort configuration needs Intel oneAPI sourced (that is
    # what puts `ifort` on PATH and gives it its runtime), and CMake must be
    # told which compilers to use or it picks the system default and the
    # "ifort" config silently builds gfortran.
    env = runner.intel_env()
    # The fingerprint covers the WHOLE input set (see _cmake_fingerprint): the
    # -D axis, every CMake source, and the test set.  It has to, because
    # skipping the reconfigure means nothing else will regenerate build.ninja.
    cmake_build_type = 'Debug' if eff_mode == 'debug' else 'Release'
    cfg_args = [f'-DFC_COMPILER={fc}',
                f'-DCMAKE_Fortran_COMPILER={fc}',
                f'-DCMAKE_CXX_COMPILER={cc}',
                f'-DCMAKE_BUILD_TYPE={cmake_build_type}',
                f'-DINT8={"ON" if int8 else "OFF"}',
                *only_arg, *int_args, f'-DSKIP={",".join(skip)}',
                f'-DCMAKE_CXX_COMPILER_LAUNCHER={shutil.which("ccache") or ""}',
                # The test tree CMake globs its kinds from.  Spelled like every
                # other axis, and for the same reason: this driver OWNS the
                # configure (see CMAKE_SUPPRESS_REGENERATION below), so a build
                # dir whose cache still holds another tree's TESTS_ROOT would
                # register that tree's tests — and be reported as this run's.
                f'-DTESTS_ROOT={root}',
                # ON: Ninja must NOT re-run cmake itself.  At its default it
                # fires a SECOND configure at the start of every build
                # (measured: the ifort config went 53s -> 102s).
                '-DCMAKE_SUPPRESS_REGENERATION=ON']
    args_fp = _cmake_fingerprint(cfg_args, root)
    fp_file = bd / '.cmake_args.fp'
    reg_file = bd / '.cmake_registered.txt'
    # Reuse needs TWO agreements, not one.  The fingerprint says the INPUTS are
    # unchanged; the saved registration says the OUTCOME still matches them.
    # A build dir whose registration drifted is rebuilt, so a reused dir can
    # never test fewer tests than it then reports PASS for — which is exactly
    # the false green (1/1 PASS for a config that should run 1832) that a
    # fingerprint alone let through once.  Reading the registration is cheap
    # (`ctest -N`), so this check is paid on every reuse, not only on suspicion.
    tests: list[str] = []
    warm = False
    if ((bd / 'build.ninja').exists() and fp_file.exists()
            and fp_file.read_text().strip() == args_fp
            and reg_file.exists()):
        tests = _registered(bd)
        warm = sorted(reg_file.read_text().splitlines()) == sorted(tests)
    # A build dir is only reusable if it was configured from THIS source dir.
    # CMake bakes the source path into the cache and REFUSES to configure a
    # cache generated from a different one ("source ... does not match the
    # source ... used to generate cache"), so a directory rename (flow_v2 ->
    # flow) leaves every existing build dir unconfigurable — reconfiguring in
    # place cannot repair it, only a fresh dir can.  The fingerprint above
    # cannot catch this on its own: the source path changing is what makes the
    # cached build dir invalid, and the fix is to WIPE it, not to reconfigure.
    moved = _foreign_source(bd)
    if moved is not None:
        log.action(f"[config] {label} — source dir moved ({moved} -> {HERE}); "
                   f"rebuilding the build dir", action=Action.INFO)
        # Rename aside, then delete: a crash mid-delete can only leave
        # `*.stale-<pid>`, never a half-deleted build dir.
        stale = bd.with_name(f'{bd.name}.stale-{os.getpid()}')
        try:
            os.rename(bd, stale)
            shutil.rmtree(stale, ignore_errors=True)
        except OSError:
            shutil.rmtree(bd, ignore_errors=True)
        bd.mkdir(parents=True, exist_ok=True)
        warm = False
    log.action(f"[config] {label} — "
               f"{'reuse build dir' if warm else 'configure'}", action=Action.INFO)
    if not warm:
        cfg = _run(['cmake', '-GNinja', '-S', str(HERE), '-B', str(bd),
                    *cfg_args], env=env)
        if cfg.returncode != 0:
            log.action(f"cmake configure failed ({label})", action=Action.FAIL)
            log.action(f"[config] {label} — end (configure failed)",
                       action=Action.FAIL)
            return [runner.RunResult(
                test=f'__infra__:{label}',
                fc=fc,
                int8=int8,
                status=runner.BUILD_FAIL,
                detail='cmake configure failed',
            )]
        fp_file.write_text(args_fp)
        tests = _registered(bd)
        reg_file.write_text('\n'.join(tests))
    def _not_applicable_skips(active_tests: list[str]) -> list[runner.RunResult]:
        active_set = set(active_tests)
        selected_set = set(selected) if selected is not None else None
        na_selected = sorted(
            t for t in _not_applicable(bd, fc, int8)
            if t not in active_set and (selected_set is None or t in selected_set)
        )
        return [
            runner.RunResult(t, fc, int8, runner.SKIP, elapsed=0.0,
                             detail=runner.NOT_APPLICABLE_DETAIL)
            for t in na_selected
        ]

    if selected is not None:
        tests = [t for t in tests if t in set(selected)]
    na_results = _not_applicable_skips(tests)
    if not tests:
        if na_results:
            if on_result:
                for r in na_results:
                    on_result(r)
            log.action(f"[config] {label} — end (0 tests selected, "
                       f"{len(na_results)} not applicable)", action=Action.INFO)
            return na_results
        log.action(f"[config] {label} — end (0 tests selected)",
                   action=Action.INFO)
        return []
    # Build EVERYTHING (verdicts are build artifacts) and keep going past
    # failures so one broken test does not hide the rest. A subset names only
    # its registered verdict targets; a full run uses Ninja's default target.
    with _convert_server(env) as ninja_env:
        targets = (_targets_for_tests(bd, tests) if selected is not None else [])
        nlog_path = bd / '.ninja_log'
        nlog_offset = nlog_path.stat().st_size if nlog_path.is_file() else 0
        ninja_cmd = ['ninja', '-C', str(bd), '-k', '0', *targets]
        nj = (_run_ninja(ninja_cmd, env=ninja_env, on_progress=on_progress)
              if on_progress is not None else _run(ninja_cmd, env=ninja_env))
        failed = _failed_stages(nj.stdout + nj.stderr, tests, fc)
        # A NON-ZERO ninja exit that no test accounts for is the BUILD being
        # broken, not the tests failing, and the two must not be reported the same
        # way.  Ninja can abort the whole configuration on its own state — e.g.
        #
        #   ninja: src/build.cc:435: bool Plan::RefreshDyndepDependents(...):
        #          Assertion `edge && !edge->outputs_ready()' failed.
        #
        # which names no test, so every test then fell through to "no verdict" and
        # was reported as a DIFF: a red for a build that never ran, in a tree the
        # flow had made itself.  The build dir is DERIVED state owned by this
        # driver (that is why it configures it at all, with
        # CMAKE_SUPPRESS_REGENERATION=ON), so the self-consistent answer is to
        # regenerate it and try once more rather than report its wreckage as test
        # results.  Whatever the directory is left in — a partial delete, an
        # interrupted build, a narrower `ONLY` from an earlier filtered run — the
        # next run recovers instead of inheriting the damage.
        if nj.returncode != 0 and not failed:
            log.action(f"[config] {label} — the build failed without any test "
                       f"accounting for it; regenerating the build dir",
                       action=Action.INFO)
            stale = bd.with_name(f'{bd.name}.stale-{os.getpid()}')
            try:
                os.rename(bd, stale)
                shutil.rmtree(stale, ignore_errors=True)
            except OSError:
                shutil.rmtree(bd, ignore_errors=True)
            bd.mkdir(parents=True, exist_ok=True)
            sync_runtime_headers(PROJ / 'src' / 'alforce' / 'runtime', bd / '_runtime_mirror')
            cfg = _run(['cmake', '-GNinja', '-S', str(HERE), '-B', str(bd),
                        *cfg_args], env=env)
            if cfg.returncode != 0:
                log.action(f"cmake configure failed ({label})", action=Action.FAIL)
                log.action(f"[config] {label} — end (configure failed)",
                           action=Action.FAIL)
                return [runner.RunResult(
                    test=f'__infra__:{label}',
                    fc=fc,
                    int8=int8,
                    status=runner.BUILD_FAIL,
                    detail='cmake configure failed',
                )]
            fp_file.write_text(args_fp)
            tests = _registered(bd)
            reg_file.write_text('\n'.join(tests))
            if selected is not None:
                tests = [t for t in tests if t in set(selected)]
            na_results = _not_applicable_skips(tests)
            if not tests:
                if na_results:
                    if on_result:
                        for r in na_results:
                            on_result(r)
                    log.action(f"[config] {label} — end (0 tests selected, "
                               f"{len(na_results)} not applicable)", action=Action.INFO)
                    return na_results
                return []
            targets = (_targets_for_tests(bd, tests)
                       if selected is not None else [])
            nlog_offset = 0
            ninja_cmd = ['ninja', '-C', str(bd), '-k', '0', *targets]
            nj = (_run_ninja(ninja_cmd, env=ninja_env, on_progress=on_progress)
                  if on_progress is not None else _run(ninja_cmd, env=ninja_env))
            failed = _failed_stages(nj.stdout + nj.stderr, tests, fc)
            if nj.returncode != 0 and not failed:
                # Still broken after a clean regeneration: that is an
                # infrastructure failure and must be reported as one, never as
                # tests that happened to produce no verdict.
                log.action(f"[config] {label} — end (build failed after a fresh "
                           f"configure; not a test result)", action=Action.FAIL)
                return [runner.RunResult(
                    test=f'__infra__:{label}',
                    fc=fc,
                    int8=int8,
                    status=runner.BUILD_FAIL,
                    detail='ninja build failed without test attribution',
                )]
    verdicts = _verdicts(bd, tests)
    residue = [t for t in tests if t not in failed and t not in verdicts]
    ctest_st = _ctest_names(bd, residue, env=env)
    elapsed_by_test = _test_elapsed_from_ninja_log(bd, start_offset=nlog_offset)

    results: list[runner.RunResult] = []
    for t in tests:
        if t in failed:
            st = failed[t]
            detail = {runner.CONVERT_FAIL: 'convert failed',
                      runner.CPP_BUILD_FAIL: 'c++ build failed',
                      runner.FORTRAN_BUILD_FAIL: 'fortran build failed'}[st]
        elif t in verdicts:
            v = verdicts[t]
            if v == 'PASS':
                st, detail = runner.PASS, ''
            elif v == 'TIMEOUT':
                st, detail = runner.TIMEOUT, 'timed out'
            elif v == 'DIFF':
                st, detail = runner.DIFF, 'output diff'
            else:
                # A check or probe whose assertion failed.  An e2e FAIL cannot
                # reach here — its verdict is PASS/DIFF only.
                st = runner.DIFF
                detail = ('runtime probe assertions failed'
                          if _kind(t) == 'runtime' else 'structural check failed')
        elif t in ctest_st:
            st = ctest_st[t]
            if st == runner.DIFF:
                detail = ('runtime probe assertions failed'
                          if _kind(t) == 'runtime' else 'output diff')
            else:
                detail = ''
        else:
            # Registered and built, but neither the build nor ctest spoke.
            st, detail = runner.BUILD_FAIL, 'no verdict'
        results.append(runner.RunResult(
            t, fc, int8, st, elapsed=elapsed_by_test.get(t, 0.0), detail=detail))
    results.extend(na_results)
    if on_result:
        for r in results:
            on_result(r)
    n_pass = sum(1 for r in results if r.status == runner.PASS)
    log.action(f"[config] {label} — end ({n_pass}/{len(results)} PASS)",
               action=Action.INFO)
    return results


def run_all(tests: list[str] | None = None, fc: str | None = None,
            int8: int | None = None, jobs: int | None = None,
            mode: str = 'release', cc: str = 'g++',
            on_result=None,
            tests_root: Path | None = None,
            on_progress: Callable[[int, int, str], None] | None = None,
            stop_after_config: Callable[[list[runner.RunResult]], bool] | None = None,
            ) -> list[runner.RunResult]:
    """Drive the CMake-native flow for the BUILD tests, per (fc, int8).

    Unit tests are NOT here: ``edd.runner.run_all`` judges them by running
    pytest in-process (never as a build target), so this flow only ever sees
    a build test.  Same signature and result type as ``edd.runner.run_all``,
    which is the one entry every consumer calls.

    ``tests_root`` — the tree to build, defaulting to the process's test tree
    (what ``runner.set_test_dir`` set, i.e. ``<repo>/tests`` for every run
    that does not pass ``test.py run --dir``).

    ``stop_after_config`` — called with each finished configuration's
    results; a true answer ends the run there and returns what has run so
    far.  A gate that only needs to know whether the answer can still be
    "no regression" uses it to stop paying for configurations after the one
    that already decided it.  ``None`` (the default) runs every configuration.
    """
    want_all = tests is None
    if tests is None:
        tests = runner.discover_tests()
    elif isinstance(tests, str):
        tests = [tests]
    root = Path(tests_root).resolve() if tests_root else runner.TEST_DIR

    # Sweep build dirs left renamed-aside by a rebuild that crashed mid-delete
    # (`.stale-<pid>`).  They are not build dirs, so they must not accumulate.
    for stale in sorted(PROJ.glob('build_test_v2_*.stale-*')):
        shutil.rmtree(stale, ignore_errors=True)

    build_tests = [t for t in tests if runner.classify_test(t) != 'unit']
    int8_modes = [False, True] if int8 is None else ([True] if int8 == 8 else [False])
    if fc is None:
        env_path = runner.intel_env().get('PATH')
        fc_list = [c for c in ('ifort', 'gfortran') if shutil.which(c, path=env_path)]
        if not fc_list:
            fc_list = ['gfortran']
    else:
        fc_list = [fc]
    # Only a PARTIAL selection needs the ONLY list: when everything is wanted
    # the globs already register everything, and an ONLY list of 2000 names
    # would only add a giant command line.
    partial = None if want_all else build_tests

    import inspect
    eff_mode = normalize_build_mode(mode)
    supports_mode = 'mode' in inspect.signature(run_config).parameters
    results: list[runner.RunResult] = []
    before_debris = snapshot_root_debris(PROJ)
    try:
        for i8 in int8_modes:
            for f in fc_list:
                kw: dict = {'cc': cc, 'tests_root': root}
                if on_progress is not None:
                    kw['on_progress'] = on_progress
                if supports_mode:
                    kw['mode'] = eff_mode
                res = run_config(f, i8, partial, **kw)
                for r in res:
                    if on_result:
                        on_result(r)
                results += res
                if stop_after_config is not None and stop_after_config(res):
                    return results
    finally:
        cleanup_new_root_debris(PROJ, before_debris)
    return results


def main() -> int:
    ap = argparse.ArgumentParser(prog='flow')
    ap.add_argument('tests', nargs='*')
    ap.add_argument('--fc')
    ap.add_argument('-i', '--int8', type=int, choices=[4, 8])
    args = ap.parse_args()

    # Delegates to run_all — the same entry test.py drives — so the standalone
    # CLI cannot drift from the real flow.
    log.action(f"flow — {'all configs' if not args.fc else args.fc}"
               f"{'' if args.int8 is None else f' i{args.int8}'}", action=Action.INFO)
    results = run_all(args.tests or None, fc=args.fc, int8=args.int8)
    print(count.test_summary(results))
    if not any(r.test.startswith('__infra__:') for r in results):
        verify.sync_todo_v2_from_results(results)
    if not results or any(r.status not in (runner.PASS, runner.SKIP) for r in results):
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
