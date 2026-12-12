"""Tests for the error-to-test task prompts (edd/fix.py).

Two distinct templates: per-stem incremental fix (error_to_test) and
baseline mixed-build triage (error_to_test_baseline).  The baseline
template must NOT be a patched copy of the stem one — it has no stem
attribution at all.
"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.fix import et_task_prompt  # noqa: E402
from edd import fix  # noqa: E402


def test_stem_prompt_has_stem_attribution():
    p = et_task_prompt('akapm', 'mis', 'BUILD_FAIL', '/s/akapm.f',
                       '/l/akapm.log', baseline=False)
    # stem attribution semantics: the prompt carries the stem name and
    # its file path (not the exact attribution wording)
    assert 'akapm' in p
    assert '/s/akapm.f' in p
    assert 'stem' in p


def test_baseline_prompt_is_a_distinct_template():
    bl = et_task_prompt('baseline', '', 'FAIL: 3 diffs', '',
                        '/l/baseline.log', baseline=True)
    # baseline 模板是独立模板：无 stem 归因、无 stem 占位，
    # 定位职责基于 build_log 调查而非预设归因某个 stem
    assert '调查 /l/baseline.log' in bl
    assert 'stem: baseline' not in bl
    assert '仅从当前失败的循环 stem' not in bl
    # 核心定位职责明确
    assert '定位到根因 stem' in bl
    # 日志捕获是脚本侧重定向,提示里不应再有报告文件指令
    assert 'report.json' not in bl
    assert '# 报告' not in bl


def test_baseline_prompt_keeps_common_contract():
    bl = et_task_prompt('baseline', '', 'CRASHED', '',
                        '/l/baseline.log', baseline=True)
    stem = et_task_prompt('x', 'mis', 'BUILD_FAIL', '', '/l/x.log',
                          baseline=False)
    # 两个模板共享格式阶梯 / 验证 / 约束
    for frag in ('tests/unit/test_gap_<原因描述>.py',
                 'Fortran 参考在全部 4 个配置',
                 '禁止在 tdd_log/ 下写入任何文件'):
        assert frag in bl, frag
        assert frag in stem, frag


def test_run_tdd_spawns_tdd_loop_unbuffered(monkeypatch):
    """tdd_loop must run with ``-u``: when its stdout is a PIPE (not a tty)
    the child's Python opens it block-buffered, so its framework lines sit
    in the 8KB buffer and the find_bad_apples pump only sees them in bursts
    when the child exits — the "screen output not real-time during tdd
    iterations" complaint."""
    class FakeArgs:
        agent = None

    class FakeCtx:
        args = FakeArgs()

    spawned = {}
    real_popen = fix.subprocess.Popen

    def fake_popen(cmd, **kw):
        spawned['cmd'] = cmd
        return real_popen([sys.executable, '-c', 'pass'],
                          stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT,
                          text=True, bufsize=1)

    def fake_thread(*a, **k):
        class T:
            def start(self):
                pass
        return T()

    monkeypatch.setattr(fix.subprocess, 'Popen', fake_popen)
    monkeypatch.setattr(fix.threading, 'Thread', fake_thread)
    assert fix._run_tdd(FakeCtx()) == 0
    assert spawned['cmd'][1] == '-u'
    assert spawned['cmd'][2].endswith('tdd_loop.py')
