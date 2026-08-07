"""Fix flow (edd --fix): extract-gap → verify → commit gap → tdd → reconvert.

Same phase structure as v1, but deterministic: the extract-gap agent follows
a fixed task book and must write a gap report (files under tests/ only);
git commits and todo_v2.md mutations are done by the script, never the agent.
"""


import subprocess
import sys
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


def gap_task_prompt(stem: str, subdir: str, fail_summary: str,
                    src_file: str, build_log: str, baseline: bool,
                    report_path: Path, report_id: str) -> str:
    """Assemble the gap-extraction task: the user-owned error_to_gap
    template from config.json (contract included in the template), filled
    in, plus the baseline note for baseline failures."""
    prompt = '\n'.join(_load_prompt('error_to_gap', PROJECT_ROOT)).format(
        stem=stem, subdir=subdir, fail_summary=fail_summary,
        src_file=src_file, build_log=build_log)
    if baseline:
        prompt += ('\n\n**注意:这是 baseline 失败(整个 PASS 集合的混合构建'
                   '+benchmark),无预设归因 stem,请从日志定位真正出问题的 '
                   'stem。**')
    return prompt


def _gap_report_id(key: str) -> str:
    return f'gap_{Path(key).name}'


def _find_src_file(cfg: dict, stem: str) -> str:
    for sd in cfg.get('source_dirs', []):
        for ext in ('.f', '.f90', '.F', '.F90'):
            p = Path(sd) / f'{stem}{ext}'
            if p.exists():
                return str(p.resolve())
    return ''


def _run_tdd(ctx, entry_id: str) -> int:
    """Run the v2 tdd loop focused on one entry. Returns its exit code."""
    loop_cmd = [sys.executable, str(PROJECT_ROOT / 'scripts_v2' / 'tdd_loop.py'),
                '--entry', entry_id]
    if ctx.args.agent:
        loop_cmd += ['--agent', ctx.args.agent]
    try:
        return subprocess.run(loop_cmd, cwd=PROJECT_ROOT, timeout=7200).returncode
    except subprocess.TimeoutExpired:
        log.raw(f"    [{C['red']}TIMEOUT{C['reset']}] tdd_loop.py timed out after 7200s")
        return -1
