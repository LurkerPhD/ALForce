"""Conversion block: scan sources → generate state → run pipeline →
organize output → mark F2C_FAIL.  Same behavior as v1's action_f2c.
"""


from collections.abc import Callable
import json
import hashlib
import shlex
import shutil
import subprocess
import tempfile
import time

from pathlib import Path
from typing import Optional

import convert_project  # from .github/skills/convert/scripts (see context)

from . import state as st
from alcorpora.verify import log
from alcorpora.verify.log import Action
from .config import PROJECT_ROOT

RUN_PIPELINE = PROJECT_ROOT / 'scripts_v2' / 'run_pipeline.py'
GEN_SNAPSHOT = '_gen_snapshot.json'


def _hash_cpp_tree(cpp_candidates: Path) -> dict:
    """SHA-256 of every generated .cpp under *cpp_candidates* (rel path → hash)."""
    out = {}
    for p in sorted(cpp_candidates.rglob('*.cpp')):
        if '.f2c_work' in p.parts:
            continue
        rel = str(p.relative_to(cpp_candidates))
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    return out


def _check_gen_snapshot(cpp_candidates: Path) -> None:
    """Warn when a re-conversion changed previously generated .cpp output.

    A src/ change that alters what the transpiler emits for a previously
    PASSing file is exactly the class of regression that gap tests and EDD
    per-stem runs miss (gap_char_arg_call_count / 4159bbc9 re-classified a
    CHARACTER array actual; only the full rebuild surfaced it).  Compare the
    current .cpp hashes against the last conversion's snapshot; a difference
    is a loud warning so the author decides whether it is intended.
    """
    snap = cpp_candidates / GEN_SNAPSHOT
    if not snap.exists():
        return
    try:
        prev = json.loads(snap.read_text())
    except (OSError, ValueError):
        return
    cur = _hash_cpp_tree(cpp_candidates)
    changed = []
    for rel, h in sorted(cur.items()):
        if prev.get(rel) != h:
            changed.append(rel)
    for rel in sorted(prev):
        if rel not in cur:
            changed.append(f"{rel} (removed)")
    if changed:
        log.action(
            f"Generated .cpp changed vs last conversion ({len(changed)} files): "
            f"{', '.join(changed[:8])}{' ...' if len(changed) > 8 else ''}",
            action=Action.WARN)


def _write_gen_snapshot(cpp_candidates: Path) -> None:
    """Persist the current .cpp hashes as the baseline for the next run."""
    (cpp_candidates / GEN_SNAPSHOT).write_text(
        json.dumps(_hash_cpp_tree(cpp_candidates), indent=0, sort_keys=True))


def pipeline_log_path(cpp_candidates: Path) -> Path:
    """The log ``run_pipeline`` writes for a conversion into *cpp_candidates*.

    It lands beside the output directory (``output_dir.parent``); naming that
    rule here keeps the consumer that READS the log from disagreeing with the
    producer that writes it.
    """
    return cpp_candidates.parent / 'pipeline.log'


def failure_key(key: str) -> str:
    """The spelling a pipeline marker and the state table agree on.

    ``[FAIL] src/json_kinds.cpp`` names ``src/json_kinds``; a state key is
    ``src/json_kinds.F90``.  Stripping the suffix is the rule ``run`` already
    compares with when it marks the state table, so a key looked up here is a
    key recorded there.
    """
    return Path(key).with_suffix('').as_posix()


def _pipeline_failed(cpp_candidates: Path) -> Optional[set]:
    """The keys the generator itself recorded as ``[FAIL]``, or None if no log.

    THE FIRST-HAND STATEMENT of which stems failed.  ``parse_pipeline_failures``
    reads the ``[FAIL] <key>.cpp — generator error, no .cpp produced`` lines the
    emitter writes when it cannot translate a source, so this is what the
    conversion SAID, not an inference from what happens to be on disk.

    Measured on the three corpora whose state tables disagreed:

        f2c_state.json        lapack 4847   mystran 1964   nastran 2
        pipeline.log [FAIL]   lapack    0   mystran    0   nastran 2 (+16 lines)

    The tables were wrong about two corpora whose conversion had completed with
    every ``.cpp`` written; the log was right about all three.  A judgment
    derived from the log therefore cannot drift from the conversion that made
    it, which the ``.cpp``-existence test can (it silently depends on "the
    failure branch writes no .cpp" — an implementation detail, not a contract).

    Memoised on (path, mtime, size): :func:`translated` is called once per
    source, and re-reading a 1 MB log per call would be quadratic.
    """
    log_path = pipeline_log_path(cpp_candidates)
    try:
        st = log_path.stat()
    except OSError:
        return None
    stamp = (str(log_path), st.st_mtime_ns, st.st_size)
    cached = _PIPELINE_FAILED_CACHE.get('stamp')
    if cached == stamp:
        return _PIPELINE_FAILED_CACHE['failed']
    failed = convert_project.parse_pipeline_failures(log_path)
    _PIPELINE_FAILED_CACHE['stamp'] = stamp
    _PIPELINE_FAILED_CACHE['failed'] = failed
    return failed


#: One-entry memo for :func:`_pipeline_failed`; the key is the log's identity.
_PIPELINE_FAILED_CACHE: dict = {}


def _is_fallback_stub(cpp_path: Path) -> bool:
    """Return True if *cpp_path* is a fallback stub emitted after parse failure."""
    try:
        with cpp_path.open('r', encoding='utf-8', errors='replace') as fh:
            first_line = fh.readline(128)
        return first_line.startswith('// Fallback stub')
    except OSError:
        return False


def _stem_in_failures(failed: set[str], stem: str) -> bool:
    """Match *stem* against *failed* (either exact key or absolute path suffix)."""
    if stem in failed:
        return True
    suffix = f'/{stem}'
    return any(f.endswith(suffix) for f in failed)


def candidate_cpp_paths(cpp_candidates: Path, key: str) -> list[Path]:
    """Return existing generated ``.cpp`` path(s) for *key*.

    Single-ABI conversions place outputs directly at ``<cpp_candidates>/<sub>/<stem>.cpp``.
    Dual-ABI conversions place outputs under ``<cpp_candidates>/_abi_i*_r*/<sub>/<stem>.cpp``.
    """
    sub, name = key.rsplit('/', 1) if '/' in key else ('', key)
    rel = Path(sub) / f'{Path(name).stem}.cpp'
    direct = cpp_candidates / rel
    if direct.exists():
        return [direct]
    if not cpp_candidates.is_dir():
        return []
    return [
        d / rel
        for d in sorted(cpp_candidates.glob('_abi_i*_r*'))
        if d.is_dir() and (d / rel).exists()
    ]


def translated(cpp_candidates: Path, key: str) -> bool:
    """Whether *key*'s stem has a conversion product ON DISK right now.

    This is the ARTIFACT question, and it stays the artifact question: the
    repair loop (``edd_fix_f2c_failures``) asks it after every fix round to
    decide which stems are still unfinished, so a stem that now has a
    ``.cpp`` — whether this conversion wrote it or a repair did — must answer
    True.  Reading the log here instead skipped exactly those stems
    (measured: a stem recorded [FAIL] whose repair then produced the file).
    The caller that wants "did THIS conversion fail this stem" asks
    :func:`conversion_failed`, which is a different question about a
    different authority.

    The key's DIRECTORY may be several levels deep (`Source/EMG/EMG1/x.f90`),
    so it is split at the LAST separator: `split('/', 1)` left `name` carrying
    the remaining path and looked for `<cand>/Source/x.cpp`, where the emitter
    wrote `<cand>/Source/EMG/EMG1/x.cpp`.  On a flat corpus (every directory
    one level) the two readings agree, which is why only the nested ones showed
    it — 019-mystran reported 1964 of 1964 stems untranslated and 014-lapack
    4847, both after a conversion that had written every `.cpp`.
    """
    paths = candidate_cpp_paths(cpp_candidates, key)
    return bool(paths) and all(not _is_fallback_stub(p) for p in paths)


def conversion_failed(cpp_candidates: Path, key: str) -> bool:
    """Whether THIS conversion reported *key* as a generator failure.

    The other question.  ``run`` asks it once, over the whole corpus, right
    after the conversion, because what it writes is the state table's record
    of what the conversion DID — and for that the generator's own statement
    is the authority.  It cannot drift from the conversion that produced it,
    which the artifact test can: that one silently depends on "the failure
    branch writes no .cpp", an implementation detail of the emitter and not a
    contract.

    Measured on the three corpora whose state tables disagreed:

        f2c_state.json        lapack 4847   mystran 1964   nastran 2
        pipeline.log [FAIL]   lapack    0   mystran    0   nastran 2

    The tables were wrong about two corpora whose conversion had completed
    with every ``.cpp`` written; the log was right about all three.  Both
    tables were produced by the artifact test reading a stale tree, which is
    the drift this answers.

    Absent log (None) answers False: with no record, the artifact decides —
    see :func:`converted`, which is what a caller normally wants.
    """
    stem = Path(key).with_suffix('').as_posix()
    failed = _pipeline_failed(cpp_candidates)
    return failed is not None and _stem_in_failures(failed, stem)


def converted(cpp_candidates: Path, key: str) -> bool:
    """Did the conversion SUCCEED for *key*: the log's verdict, then the file.

    The judgment ``run`` marks the corpus from.  The LOG is primary because
    it is the generator's own statement about what it could not translate, so
    it cannot drift from the conversion that produced it; the FILE is
    secondary, asked only when the log does not name the stem, and it catches
    a log recorded by a different run or a product that was removed — so
    "no [FAIL] for this key" cannot claim a success whose ``.cpp`` is not
    there.
    """
    return not conversion_failed(cpp_candidates, key) and translated(
        cpp_candidates, key)


def parse_pipeline_errors(pipeline_log: Path) -> dict[str, str]:
    """``{failure key: the generator's own error text}`` for one conversion.

    ``convert_project.parse_pipeline_failures`` records WHICH files produced
    no ``.cpp`` from their ``[FAIL]`` markers; the REASON is printed one line
    earlier (``[WARN] <source>: <error>``) and was never captured — so a
    consumer downstream of the conversion knew only the string "F2C_FAIL".
    The two markers are emitted as an adjacent pair per failed source
    (``src/steps/step6_transpile._write_fallback_headers``), which is what
    lets the reason be attached to the key without a second source→key map.

    The pairing is deliberately positional: ``[WARN]`` is printed by other
    steps too (the preprocessor prints one per unreadable file), and matching
    on "the last warning seen" would attribute a stray warning to an
    unrelated failure.  Only a warning IMMEDIATELY above the ``[FAIL]``
    counts, and a failure without one gets an empty string rather than a
    borrowed message.
    """
    errors: dict[str, str] = {}
    prev = ''
    if not pipeline_log.exists():
        return errors
    for raw in pipeline_log.read_text(encoding='utf-8',
                                      errors='replace').splitlines():
        line = raw.strip()
        if line.startswith('[FAIL]'):
            parts = line.split()
            if len(parts) >= 2:
                errors[failure_key(parts[1])] = _warn_reason(prev)
        if line:
            prev = line
    return errors


def _warn_reason(line: str) -> str:
    """The message of a ``[WARN] <source>: <message>`` line, or ''."""
    if not line.startswith('[WARN]'):
        return ''
    # Split once: the source path carries no ': ', the message may.
    return line[len('[WARN]'):].strip().split(': ', 1)[-1]


_PIPELINE_VALUE_FLAGS = frozenset({
    '--output-dir', '-o', '--work-dir', '-w', '--config', '-c',
    '--project', '--manifest', '--single', '--fc', '--include-dir',
    '--compile-commands', '--compile-commands-tree-root',
    '--compile-commands-corpus-root', '--tree-root', '--mod-dir',
    '--mod-out-dir', '--batch-size', '--batch-jobs', '--from-step',
    '--to-step', '--step', '--stop-after', '--pass-filter', '--bisect-limit',
})
_PIPELINE_DROP_VALUE_FLAGS = frozenset({'--output-dir', '-o', '--work-dir', '-w'})
_FORTRAN_SUFFIXES = frozenset({'.f', '.f77', '.for', '.f90', '.f95', '.f03', '.f08'})


def _match_source_to_key(
    source_path: str,
    candidate_keys: list[str],
) -> str | None:
    """Match a pipeline *source_path* string to a stem key in *candidate_keys*."""
    if not source_path:
        return None
    norm = Path(source_path).as_posix().replace('\\', '/')
    # 1) Exact match
    for k in candidate_keys:
        if k == norm:
            return k
    # 2) Longest '/<key>' suffix match (handles repo-relative / tree-root paths)
    suffix_matches = [k for k in candidate_keys if norm.endswith('/' + k)]
    if suffix_matches:
        return max(suffix_matches, key=len)
    # 3) Exact stem without suffix if unambiguous
    src_fk = failure_key(norm)
    fk_matches = [k for k in candidate_keys if failure_key(k) == src_fk]
    if len(fk_matches) == 1:
        return fk_matches[0]
    # 4) Basename match only when unique
    src_name = Path(norm).name
    name_matches = [k for k in candidate_keys if Path(k).name == src_name]
    if len(name_matches) == 1:
        return name_matches[0]
    return None


def _fmt_diag(d: dict) -> str:
    code = str(d.get('code') or '').strip()
    msg = str(d.get('message') or d.get('error') or '').strip()
    if code and msg:
        return f'error[{code}]: {msg}'
    return msg or code


def _read_json_file(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding='utf-8', errors='replace'))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _parse_work_parse_errors(
    work_dir: Path,
    candidate_keys: list[str],
) -> tuple[list[str], dict[str, str], dict[str, str]]:
    """Return ``(tier1_keys, tier1_details, ok_key_to_source)`` from ``parse.json``."""
    data = _read_json_file(work_dir / 'parse.json')
    if not data:
        return [], {}, {}

    tier1_keys: list[str] = []
    tier1_details: dict[str, str] = {}
    ok_key_to_source: dict[str, str] = {}
    seen_t1: set[str] = set()

    for entry in data.get('files') or ():
        if not isinstance(entry, dict):
            continue
        src = str(entry.get('source_path') or entry.get('file') or entry.get('path') or '').strip()
        key = _match_source_to_key(src, candidate_keys)
        if key is None:
            continue
        status = str(entry.get('status') or '')
        if status != 'ok':
            errs = entry.get('errors') or entry.get('diagnostics') or ()
            parts: list[str] = []
            for e in errs[:3]:
                if isinstance(e, dict):
                    txt = _fmt_diag(e)
                else:
                    txt = str(e).strip()
                if txt:
                    parts.append(txt)
            detail = '[parse] ' + ('; '.join(parts) if parts else f'parse status={status or "error"}')
            if key not in seen_t1:
                seen_t1.add(key)
                tier1_keys.append(key)
            tier1_details[key] = detail
        elif src:
            ok_key_to_source[key] = src

    return tier1_keys, tier1_details, ok_key_to_source


def _parse_work_generate_errors(
    work_dir: Path,
    candidate_keys: list[str],
) -> tuple[list[str], dict[str, str], bool, str]:
    """Return ``(tier2_keys, tier2_details, batch_poisoned, unattributed_summary)``."""
    data = _read_json_file(work_dir / 'generate.json')
    if not data:
        return [], {}, False, ''

    diags = data.get('diagnostics') or ()
    err_diags = [
        d for d in diags
        if isinstance(d, dict) and str(d.get('severity') or '').lower() in ('error', 'fatal')
    ]
    tier2_keys: list[str] = []
    per_key_msgs: dict[str, list[str]] = {}
    unattributed_msgs: list[str] = []
    seen_unattr: set[str] = set()

    for d in err_diags:
        formatted = _fmt_diag(d)
        fstr = str(d.get('file') or '').strip()
        key = _match_source_to_key(fstr, candidate_keys) if fstr else None
        if key is not None:
            if key not in per_key_msgs:
                tier2_keys.append(key)
                per_key_msgs[key] = []
            if formatted and formatted not in per_key_msgs[key] and len(per_key_msgs[key]) < 4:
                per_key_msgs[key].append(formatted)
        elif formatted and formatted not in seen_unattr and len(unattributed_msgs) < 5:
            seen_unattr.add(formatted)
            unattributed_msgs.append(formatted)

    tier2_details = {
        k: '[transpile] ' + ' | '.join(msgs)
        for k, msgs in per_key_msgs.items() if msgs
    }
    files_emitted = data.get('files') or []
    batch_poisoned = bool(len(files_emitted) == 0 and unattributed_msgs)
    summary = '; '.join(unattributed_msgs)
    return tier2_keys, tier2_details, batch_poisoned, summary


def _extract_pipeline_cmd_prefix(log_path: Path) -> list[str] | None:
    """Parse ``# command: ...`` from *log_path*, dropping output-dir & source paths."""
    if not log_path.is_file():
        return None
    cmd_line = ''
    try:
        for raw in log_path.read_text(encoding='utf-8', errors='replace').splitlines()[:12]:
            s = raw.strip()
            if s.startswith('# command:'):
                cmd_line = s[len('# command:'):].strip()
                break
    except OSError:
        return None
    if not cmd_line:
        return None
    try:
        argv = shlex.split(cmd_line)
    except ValueError:
        return None
    if not argv:
        return None

    prefix: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        # Keep interpreter and runner script / entrypoint module
        if i < 2 and not tok.startswith('-'):
            prefix.append(tok)
            i += 1
            continue
        if any(tok.startswith(f + '=') for f in _PIPELINE_DROP_VALUE_FLAGS):
            i += 1
            continue
        if tok in _PIPELINE_DROP_VALUE_FLAGS:
            i += 2
            continue
        if any(tok.startswith(f + '=') for f in _PIPELINE_VALUE_FLAGS):
            prefix.append(tok)
            i += 1
            continue
        if tok in _PIPELINE_VALUE_FLAGS:
            prefix.append(tok)
            if i + 1 < len(argv):
                prefix.append(argv[i + 1])
            i += 2
            continue
        if tok.startswith('-'):
            prefix.append(tok)
            i += 1
            continue
        # Positional Fortran source paths are replaced per probe
        if Path(tok).suffix.lower() in _FORTRAN_SUFFIXES:
            i += 1
            continue
        prefix.append(tok)
        i += 1

    return prefix or None


_TRACEBACK_STOP_PREFIXES = (
    '[F2C_ERROR]', '[ERROR]', '[DONE]', '[RUN ]', '[OK]', '[FAIL]', '# return code:',
)


def _extract_crash_summary(text: str) -> str:
    """Extract a concise traceback/crash summary from pipeline output text."""
    lines = text.splitlines()
    last_tb_idx = -1
    for idx, raw in enumerate(lines):
        if 'Traceback (most recent call last):' in raw:
            last_tb_idx = idx

    if last_tb_idx >= 0:
        last_file = ''
        src_line = ''
        exc_line = ''
        expect_src = False
        for raw in lines[last_tb_idx + 1:]:
            s = raw.strip()
            if not s:
                if exc_line:
                    break
                continue
            if s.startswith(_TRACEBACK_STOP_PREFIXES):
                break
            if raw.startswith('  File ') or s.startswith('File "'):
                last_file = s
                src_line = ''
                expect_src = True
                continue
            if expect_src:
                if set(s) <= set('^~ '):
                    continue
                src_line = s
                expect_src = False
                continue
            if not raw[0].isspace():
                exc_line = s
        parts = [p for p in (last_file, src_line, exc_line) if p]
        if parts:
            return ' | '.join(parts)[:400]

    for raw in reversed(lines):
        s = raw.strip()
        if '[F2C_ERROR]' in s:
            msg = s.split('[F2C_ERROR]', 1)[-1].strip().lstrip(':').strip()
            if msg:
                return msg[:400]
            return '[F2C_ERROR]'

    for raw in reversed(lines):
        s = raw.strip()
        if s.startswith('# return code:'):
            rc_str = s.split(':', 1)[-1].strip()
            if rc_str and rc_str != '0':
                return f'pipeline exited with rc={rc_str}'[:400]
    return ''


def _parse_pipeline_crash(log_path: Path) -> str:
    """Return a concise crash summary when *log_path* records a pipeline crash."""
    if not log_path.is_file():
        return ''
    return _extract_crash_summary(log_path.read_text(encoding='utf-8', errors='replace'))


def _probe_transpile_subset(
    cmd_prefix: list[str],
    sources: list[str],
    *,
    timeout_s: float,
) -> tuple[bool, str]:
    """Run an isolated transpile probe on *sources*; return ``(failed, summary)``."""
    with tempfile.TemporaryDirectory(prefix='alforce_triage_') as tmpdir:
        out_dir = Path(tmpdir) / 'out'
        cmd = [*cmd_prefix, '--output-dir', str(out_dir), '--force', *sources]
        try:
            proc = subprocess.run(
                cmd,
                cwd=PROJECT_ROOT,
                capture_output=True,
                text=True,
                timeout=max(5.0, float(timeout_s)),
            )
        except subprocess.TimeoutExpired:
            return False, ''
        except OSError:
            return False, ''

        work_dir = out_dir / '.f2c_work'
        gen_data = _read_json_file(work_dir / 'generate.json')
        if gen_data:
            err_msgs: list[str] = []
            seen: set[str] = set()
            for d in gen_data.get('diagnostics') or ():
                if isinstance(d, dict) and str(d.get('severity') or '').lower() in ('error', 'fatal'):
                    txt = _fmt_diag(d)
                    if txt and txt not in seen and len(err_msgs) < 4:
                        seen.add(txt)
                        err_msgs.append(txt)
            if err_msgs:
                return True, '; '.join(err_msgs)
            if len(gen_data.get('files') or []) == 0 and sources:
                return True, f'transpile produced 0 files for {len(sources)} input(s)'
            return False, ''

        if proc.returncode != 0:
            combined = (proc.stdout or '') + '\n' + (proc.stderr or '')
            summary = _extract_crash_summary(combined)
            if not summary:
                tail = combined.splitlines()[-3:]
                summary = ' | '.join(ln.strip() for ln in tail if ln.strip())
            return True, summary
        return False, ''


def _bisect_transpile_culprit(
    log_path: Path,
    ok_key_to_source: dict[str, str],
    eligible_keys: list[str],
    *,
    per_probe_timeout_s: float = 25.0,
    total_timeout_s: float = 75.0,
    max_steps: int = 8,
) -> tuple[list[str], dict[str, str]]:
    """Binary-search *eligible_keys* when a batch failure has unattributed diagnostics."""
    cmd_prefix = _extract_pipeline_cmd_prefix(log_path)
    if not cmd_prefix:
        return [], {}
    pool = [k for k in eligible_keys if k in ok_key_to_source]
    if len(pool) < 2:
        return [], {}

    deadline = time.monotonic() + float(total_timeout_s)
    last_summary = ''
    steps = 0
    found_failing = False

    while len(pool) > 1 and steps < max_steps:
        rem = deadline - time.monotonic()
        if rem < 5.0:
            break
        mid = len(pool) // 2
        left, right = pool[:mid], pool[mid:]

        steps += 1
        left_fail, left_msg = _probe_transpile_subset(
            cmd_prefix,
            [ok_key_to_source[k] for k in left],
            timeout_s=min(per_probe_timeout_s, rem),
        )
        if left_fail:
            pool = left
            found_failing = True
            if left_msg:
                last_summary = left_msg
            continue

        rem = deadline - time.monotonic()
        if rem < 5.0 or steps >= max_steps:
            break
        steps += 1
        right_fail, right_msg = _probe_transpile_subset(
            cmd_prefix,
            [ok_key_to_source[k] for k in right],
            timeout_s=min(per_probe_timeout_s, rem),
        )
        if right_fail:
            pool = right
            found_failing = True
            if right_msg:
                last_summary = right_msg
            continue

        # Cross-file interaction: neither half failed alone, stop at minimal pair/slice.
        found_failing = True
        break

    if not found_failing:
        return [], {}

    if len(pool) == 1 and not last_summary:
        rem = deadline - time.monotonic()
        if rem >= 5.0:
            ok_fail, msg = _probe_transpile_subset(
                cmd_prefix,
                [ok_key_to_source[pool[0]]],
                timeout_s=min(per_probe_timeout_s, rem),
            )
            if ok_fail and msg:
                last_summary = msg

    details: dict[str, str] = {}
    if last_summary:
        for k in pool:
            details[k] = f'[transpile-bisect] {last_summary}'
    else:
        for k in pool:
            details[k] = '[transpile-bisect] isolated failing transpile subset'
    return pool, details


def triage_f2c_failures(
    cpp_candidates: Path,
    eligible_keys: list[str],
    *,
    log_path: Path | None = None,
    bisect_fn: Callable[..., tuple[list[str], dict[str, str]]] | None = None,
) -> tuple[list[str], dict[str, str]]:
    """Order *eligible_keys* so true culprit files run before batch-poisoned victims.

    Three deterministic tiers:
      1. ``parse.json`` per-file failures (never poisoned by sibling files).
      2. ``generate.json`` file-attributed ``error`` diagnostics.
      3. Bounded file-level bisect when ``generate.json`` emitted 0 files and
         its error diagnostics carry empty ``file`` fields.
    """
    if not eligible_keys:
        return [], {}

    work_dir = cpp_candidates / '.f2c_work'
    eligible_set = set(eligible_keys)
    eff_log = log_path if log_path is not None else pipeline_log_path(cpp_candidates)

    t1_keys, t1_details, ok_key_to_source = _parse_work_parse_errors(work_dir, eligible_keys)
    t2_keys, t2_details, batch_poisoned, unattr_summary = _parse_work_generate_errors(
        work_dir, eligible_keys,
    )
    if not t2_keys and not batch_poisoned:
        crash_summary = _parse_pipeline_crash(eff_log)
        if crash_summary:
            batch_poisoned = True
            unattr_summary = crash_summary

    ordered: list[str] = []
    seen: set[str] = set()
    details: dict[str, str] = {}

    for k in t1_keys:
        if k in eligible_set and k not in seen:
            seen.add(k)
            ordered.append(k)
            if k in t1_details:
                details[k] = t1_details[k]

    for k in t2_keys:
        if k in eligible_set and k not in seen:
            seen.add(k)
            ordered.append(k)
            if k in t2_details:
                details[k] = t2_details[k]

    if not ordered and batch_poisoned and len(eligible_keys) >= 2:
        bisector = bisect_fn if bisect_fn is not None else _bisect_transpile_culprit
        b_keys, b_details = bisector(eff_log, ok_key_to_source, eligible_keys)
        for k in b_keys:
            if k in eligible_set and k not in seen:
                seen.add(k)
                ordered.append(k)
                if k in b_details:
                    details[k] = b_details[k]

    for k in eligible_keys:
        if k not in seen:
            seen.add(k)
            ordered.append(k)
            if unattr_summary and k not in details:
                details[k] = f'[transpile-batch] {unattr_summary}'

    return ordered, details


def judge_stems_from_artifacts(
    cpp_candidates: Path,
    cfg: dict,
    all_sources: list[Path],
    stem_to_subdir: dict[Path, str],
    existing_status: Optional[dict[str, str]] = None,
    *,
    reset: bool = False,
    placed: Optional[dict] = None,
) -> tuple[dict[str, str], int, int, int]:
    """Derive stem states from generated ``.cpp`` artifacts without dropping verified states."""
    resolved_placed = (
        placed
        if placed is not None
        else convert_project.placement_dirs(all_sources, cfg.get('tree_roots'))
    )
    status = dict(existing_status or {})
    n_todo = 0
    n_preserved = 0
    n_fail = 0
    for src in all_sources:
        key = convert_project.stem_key(src, stem_to_subdir)
        sub = resolved_placed.get(src, stem_to_subdir[src])
        artifact = f'{sub}/{src.name}' if sub else src.name
        if converted(cpp_candidates, artifact):
            prev = status.get(key)
            if reset or prev in (None, '', st.STATE_F2C_FAIL):
                status[key] = st.STATE_TODO
                n_todo += 1
            else:
                n_preserved += 1
        else:
            status[key] = st.STATE_F2C_FAIL
            n_fail += 1
    return status, n_todo, n_preserved, n_fail


def run(ctx, reset: bool = False, force: bool = False,
        targets: list[str] | None = None,
        timeout: int | None = None, explicit: bool = False) -> None:
    """Scan sources, generate f2c_state.json, run the alforce pipeline.

    When *explicit* is True (user passed the f2c action), the pipeline
    always runs, ignoring the ``_pipeline_done`` sentinel.
    """
    cfg = ctx.cfg
    target_dir = ctx.target_dir
    cpp_candidates = ctx.cpp_candidates
    state_path = ctx.state_path

    # Read the plan resolved at config load (see scripts_v2.build_plan.resolve).
    from scripts_v2.build_plan import from_plan
    log.action("Reading the resolved source plan ...", action=Action.INFO)
    all_sources, stem_to_subdir = from_plan(cfg)
    per_dir = {}
    for s in all_sources:
        d = stem_to_subdir.get(s) or s.parent.name
        per_dir[d] = per_dir.get(d, 0) + 1
    dir_summary = ', '.join(f'{k}={v}' for k, v in sorted(per_dir.items()))
    log.action(f"Found {len(all_sources)} Fortran files ({dir_summary})",
               action=Action.INFO)

    # Generate state
    existing_status = None if reset else st.load_state(state_path)
    if existing_status:
        n_pass = sum(1 for v in existing_status.values() if v == st.STATE_PASS)
        n_wip = sum(1 for v in existing_status.values() if v == st.STATE_WIP)
        log.action(f"Merging with existing state ({n_pass} PASS, {n_wip} WIP)",
                   action=Action.INFO)
    existing = {'stem_status': existing_status} if existing_status else None

    state = convert_project.generate_state(all_sources, stem_to_subdir, existing)
    n_todo = sum(1 for v in state['stem_status'].values() if v == st.STATE_TODO)
    n_pass = sum(1 for v in state['stem_status'].values() if v == st.STATE_PASS)
    n_other = len(state['stem_status']) - n_todo - n_pass

    target_dir.mkdir(parents=True, exist_ok=True)
    st.save_state(state_path, {k: st._coerce(v) for k, v in state['stem_status'].items()})
    log.action(f"Saved stem state ({n_todo} TODO, {n_pass} PASS, "
               f"{n_other} other)", action=Action.INFO)

    # Target filter
    if targets:
        target_stems = {t.split('/', 1)[1].rsplit('.', 1)[0] if '/' in t
                        else t.rsplit('.', 1)[0] for t in targets}
        sources = [s for s in all_sources if s.stem in target_stems]
        log.action(f"Target filter: {len(sources)} of {len(all_sources)} files",
                   action=Action.INFO)
    else:
        sources = all_sources

    # Sentinel (skip only when not explicit and not forced)
    done_sentinel = cpp_candidates / '_pipeline_done'
    if not explicit and not force and done_sentinel.exists():
        log.action("Pipeline already done — skipping (use --force to re-run)",
                   action=Action.INFO)
        log.action("DONE", indent=0, action=Action.OK)
        return

    if force and cpp_candidates.exists():
        log.action("--force: removing old cpp_candidates/ ...",
                   action=Action.INFO)
        shutil.rmtree(cpp_candidates)
    else:
        _check_gen_snapshot(cpp_candidates)

    # Run pipeline
    pipeline_log = convert_project.run_pipeline(sources, cpp_candidates, cfg,
                                                timeout=timeout,
                                                exit_on_error=False)
    # ``placement_dirs`` (assign_dirs), not ``stem_to_subdir`` (final_dirs):
    # the two differ for a source at its tree's root, where the emitter writes
    # flat and ``final_dirs`` would name the root's own directory — i.e. the
    # mover would move a correctly-placed file away from where the build looks.
    convert_project.organize_pipeline_output(
        cpp_candidates,
        convert_project.placement_dirs(sources, cfg.get('tree_roots')))
    _write_gen_snapshot(cpp_candidates)
    done_sentinel.touch()

    # Parse & judge.  The conversion phase keeps no state while it runs and
    # makes no incremental mark: after the conversion it judges EVERY stem
    # from the artifact alone.  A stem that produced no ``.cpp`` is always
    # marked ``F2C_FAIL`` (even if it previously held ``PASS``, so a real
    # conversion regression never leaves a stale pass).  A stem that HAS a
    # ``.cpp`` moves to ``TODO`` on ``reset=True`` or when previously
    # ``F2C_FAIL`` / unset, while on ``reset=False`` (e.g. post-fix
    # reconversion during runtime EDD) existing verified/runtime states such
    # as ``PASS`` and ``WIP`` are preserved.
    pipeline_failed = convert_project.parse_pipeline_failures(pipeline_log)
    # WHERE the .cpp actually is, asked of the same rule the mover above was
    # handed.  `stem_to_subdir` is `final_dirs`, which differs from
    # `placement_dirs` for exactly one shape: a source at the ROOT of its
    # tree.  For those the emitter writes `<out>/u.cpp` while `final_dirs`
    # names `<out>/<rootname>/`, so judging by the latter looked in a
    # directory the mover had correctly left empty and marked the stem
    # F2C_FAIL -- a conversion failure reported for a conversion that
    # succeeded (measured: 018-arpack-ng's dbgini.f and staini.f, both
    # written to cpp_candidates/ and both marked F2C_FAIL, which aborted the
    # run before the build).
    # Keyed on ALL_SOURCES, not on `sources`: the latter is narrowed by
    # `target_stems` below, and a map missing a key would silently fall back
    # to `stem_to_subdir` -- the very answer this replaces.
    placed = convert_project.placement_dirs(all_sources,
                                           cfg.get('tree_roots'))
    n_fail = 0
    status = st.load_state(state_path)
    if all_sources:
        status, n_todo, n_preserved, n_fail = judge_stems_from_artifacts(
            cpp_candidates,
            cfg,
            all_sources,
            stem_to_subdir,
            status,
            reset=reset,
            placed=placed,
        )
        st.save_state(state_path, status)
        if n_preserved:
            log.action(f"Conversion judgment: {n_todo} stem(s) → TODO, "
                       f"{n_preserved} existing state(s) preserved, {n_fail} "
                       f"produced none → {st.color_status(st.STATE_F2C_FAIL)}",
                       action=Action.INFO)
        else:
            log.action(f"Conversion judgment: {len(all_sources) - n_fail} "
                       f"stem(s) have a .cpp → TODO, {n_fail} produced none → "
                       f"{st.color_status(st.STATE_F2C_FAIL)}",
                       action=Action.INFO)

    # Summary
    categorize = []
    for src in sources:
        sub = placed.get(src, stem_to_subdir[src])
        stem_no_ext = convert_project.stem_key(src, stem_to_subdir).rsplit('.', 1)[0]
        if _stem_in_failures(pipeline_failed, stem_no_ext):
            categorize.append(src)
            continue
        rel_key = f'{sub}/{src.name}' if sub else src.name
        if not translated(cpp_candidates, rel_key):
            categorize.append(src)

    if not targets:
        convert_project.write_failure_logs(target_dir, pipeline_failed,
                                           categorize, stem_to_subdir)

    n_ok = len(sources) - len(categorize)
    log.action(f"Converted: {n_ok} / {len(sources)} files have .cpp",
               action=Action.INFO)
    # The verdict is the same artifact judgment the table was marked from
    # (not the marker count, which differs: step3_parse prints one for a
    # file that failed to parse but was still emitted), so the run's own
    # line can never contradict the state it just wrote.
    if n_fail:
        # NOT an OK: the conversion did not finish, and the flow stops on
        # this before the build (``edd_f2c_failures_are_fatal``).  An OK
        # here printed a success line two lines above the abort, which is
        # how a run with 18 unconverted files read as a pass (016-json-
        # fortran, 2026-10-08: the author read the count from the table on
        # disk because the run never said it).
        log.action(f"F2C INCOMPLETE — {n_fail} file(s) produced "
                   f"no .cpp", action=Action.ERROR)
    else:
        log.action("F2C COMPLETE", action=Action.OK)
