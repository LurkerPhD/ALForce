"""Tests for the error-to-test task prompts (edd/fix.py).

Two distinct templates: per-stem incremental fix (error_to_test) and
baseline mixed-build triage (error_to_test_baseline).  The baseline
template must NOT be a patched copy of the stem one — it has no stem
attribution at all.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.fix import et_task_prompt  # noqa: E402


def test_stem_prompt_has_stem_attribution():
    p = et_task_prompt('akapm', 'mis', 'BUILD_FAIL', '/s/akapm.f',
                       '/l/akapm.log', baseline=False)
    assert '仅从当前失败的循环 stem: akapm' in p
    assert 'akapm' in p
    assert '/s/akapm.f' in p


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
    # 报告契约等公共部分仍在
    assert 'edd_log/<测试名>_report.json' in bl


def test_baseline_prompt_keeps_common_contract():
    bl = et_task_prompt('baseline', '', 'CRASHED', '',
                        '/l/baseline.log', baseline=True)
    stem = et_task_prompt('x', 'mis', 'BUILD_FAIL', '', '/l/x.log',
                          baseline=False)
    # 两个模板共享格式阶梯 / 验证 / 约束 / 报告契约
    for frag in ('tests/unit/test_gap_<原因描述>.py',
                 'gfortran 编译 + 运行正确',
                 '禁止在 tdd_log/ 下写入任何文件',
                 '"conclusion": "created | not_created"'):
        assert frag in bl, frag
        assert frag in stem, frag
