"""Conversion block: scan sources → generate state → run pipeline →
organize output → mark F2C_FAIL.  Same behavior as v1's action_f2c.
"""


import json
import hashlib
import shutil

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
    sub, name = key.rsplit('/', 1) if '/' in key else ('', key)
    cpp_path = cpp_candidates / sub / f'{Path(name).stem}.cpp'
    return cpp_path.exists() and not _is_fallback_stub(cpp_path)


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
                                                timeout=timeout)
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
    # from the artifact alone — a stem whose ``.cpp`` exists is TODO
    # (pending the next stage), one that produced none is F2C_FAIL — and
    # writes that whole set over whatever was there.  A full overwrite is
    # what makes a mark unable to go stale: a stem that was PASS and lost
    # its ``.cpp`` in this conversion is marked like any other, and a stem
    # that failed for the first time needs no special case.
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
    if status:
        for src in all_sources:
            # The STATE key is `stem_key`'s -- one spelling shared with the
            # dependency index and the bisect flow -- while the ARTIFACT is
            # looked for under `placed`, the rule the mover was given.  The
            # two differ only for a source at its tree's root, and mixing them
            # would split the state table from every other reader of it.
            key = convert_project.stem_key(src, stem_to_subdir)
            sub = placed.get(src, stem_to_subdir[src])
            artifact = f'{sub}/{src.name}' if sub else src.name
            if converted(cpp_candidates, artifact):
                status[key] = st.STATE_TODO
            else:
                status[key] = st.STATE_F2C_FAIL
                n_fail += 1
        st.save_state(state_path, status)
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
        cpp_path = cpp_candidates / sub / (src.stem + '.cpp')
        if not cpp_path.exists() or _is_fallback_stub(cpp_path):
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
