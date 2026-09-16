"""Fix flow (edd --fix): error-to-test → verify → commit gap → tdd → reconvert.

Same phase structure as v1, but deterministic: the error-to-test agent follows
a fixed task book and must write an error-to-test report (files under tests/
only);
git commits and todo_v2.md mutations are done by the script, never the agent.
"""


import os
import subprocess
import sys
import threading
from pathlib import Path

from .config import PROJECT_ROOT
from . import log
from .log import C


def _load_prompt(key: str, root: Path) -> list[str]:
    """Load a prompt template from config.json (user-owned)."""
    import json
    cfg = json.loads((root / 'config.json').read_text(encoding='utf-8'))
    lines = cfg['prompt'][key]
    return lines if isinstance(lines, list) else [lines]


def et_task_prompt(stem: str, subdir: str, fail_summary: str,
                   src_file: str, build_log: str, baseline: bool) -> str:
    """Assemble the error-to-test task from config.json.

    Two distinct templates: the per-stem incremental fix uses
    ``error_to_test`` (fills {stem}/{subdir}/{src_file}), while a
    baseline failure — a mixed build of the whole PASS set with no
    attributable stem — uses ``error_to_test_baseline`` ({fail_summary}/
    {build_log} only) whose job is fast build-error triage first, test
    extraction second.
    """
    key = 'error_to_test_baseline' if baseline else 'error_to_test'
    kwargs = dict(stem=stem, subdir=subdir, fail_summary=fail_summary,
                  src_file=src_file, build_log=build_log)
    return '\n'.join(_load_prompt(key, PROJECT_ROOT)).format(**kwargs)


def _find_src_file(cfg: dict, stem: str) -> str:
    """The source file a stem key names, for the error-to-test prompt.

    The plan is the answer, not a directory list the plan replaced.  A corpus
    with a compile database gets its sources FROM the database
    (:func:`src.build_plan.resolve`), and the database also names the BUILD
    tree — so LAPACK's generated ``_64`` mirrors are in the plan and were
    never in any ``source_dirs``.  Walking ``source_dirs`` therefore answered
    '' both for a corpus that (correctly) declares none and for every mirror.

    ``source_dirs`` is kept as a fallback for callers that hold a raw config
    with no resolved plan; the plan wins whenever it is present.
    """
    srcs = cfg.get('sources')
    if srcs:
        for s in srcs:
            p = Path(s)
            if f'{p.parent.name}/{p.name}' == stem:
                return str(p.resolve())
        # A bare stem may still be what a caller holds.
        name = stem.rsplit('/', 1)[-1]
        for s in srcs:
            if Path(s).name == name:
                return str(Path(s).resolve())
        return ''
    for sd in cfg.get('source_dirs', []):
        for ext in ('.f', '.f90', '.F', '.F90'):
            p = Path(sd) / f'{stem}{ext}'
            if p.exists():
                return str(p.resolve())
    return ''


def _run_tdd(ctx) -> int:
    """Run the v2 tdd loop over every open todo_v2.yml entry — the tdd
    flow's job is to clear the whole table, and the gap entry just
    extracted by error-to-test is one of them (no entry name is passed:
    the fix must not be scoped to the new case alone). Returns exit code."""
    loop_cmd = [sys.executable, '-u',
                str(PROJECT_ROOT / 'scripts_v2' / 'tdd_loop.py')]
    if ctx.args.agent:
        loop_cmd += ['--agent', ctx.args.agent]
    # Inherit the parent's elapsed clock so tdd_loop output (banner, agent
    # start/result) aligns with the global timeline instead of restarting
    # at 0; log.py falls back to its own start when the var is absent.
    env = dict(os.environ)
    env['EDD_ELAPSED'] = str(log.elapsed())
    # Stream the child's output through sys.stdout instead of inheriting
    # fds 1/2.  install_tee (edd_loop.py) has already dup2'd fds 1/2 onto
    # edd_loop.log, so a plain subprocess.run would hand the tdd agent's
    # output straight to the log file and nothing would reach the screen.
    # Reading the child's stdout PIPE and re-emitting it via sys.stdout (a
    # _Tee) sends each line to both the console and the log without
    # double-writing the log.  ``-u`` matters: with stdout a PIPE (not a
    # tty) the child's Python opens it block-buffered, so its framework
    # lines would sit in the 8KB buffer — the pump only sees them in bursts
    # when the child exits, which read as "output not real-time" across
    # long agent iterations.
    proc = subprocess.Popen(loop_cmd, cwd=PROJECT_ROOT,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, bufsize=1, env=env)

    def _pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()

    pump = threading.Thread(target=_pump, daemon=True)
    pump.start()
    return proc.wait()
