"""Tests for human-readable bilingual (zh/en) Temporal workflow IDs."""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SCRIPTS_V2 = Path(__file__).resolve().parents[1]
REPO_ROOT = SCRIPTS_V2.parent
if str(SCRIPTS_V2) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_V2))
if str(REPO_ROOT / "ALCorpora") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "ALCorpora"))

from orch import cli  # noqa: E402
from orch.wf_ids import (  # noqa: E402
    child_fix_workflow_id,
    child_tdd_workflow_id,
    extract_time_anchor,
    infer_lang,
    normalize_corpus_name,
    top_workflow_id,
)

_SHELL_UNSAFE = re.compile(r'[\s/\\()\[\]{}<>:;"\'`]')


def test_normalize_corpus_and_anchor():
    assert normalize_corpus_name("configs/f2c_netcdf_fortran.json") == "netcdf_fortran"
    assert normalize_corpus_name("build_bspline_fortran") == "bspline_fortran"
    assert extract_time_anchor("自动修复-netcdf_fortran-续跑-1214_153512") == "153512"
    assert extract_time_anchor("auto-fix-netcdf_fortran-resume-1214_153512") == "153512"
    assert infer_lang("自动修复-netcdf_fortran-续跑-1214_153512") == "zh"
    assert infer_lang("auto-fix-netcdf_fortran-resume-1214_153512") == "en"


def test_top_workflow_ids_zh_and_en():
    ts = "1214_153512"
    zh_cases = [
        top_workflow_id("EddWorkflow", corpus="configs/f2c_netcdf_fortran.json", action="allcpp", fix=False, ts=ts, lang="zh"),
        top_workflow_id("EddWorkflow", corpus="configs/f2c_netcdf_fortran.json", action="allcpp", fix=True, ts=ts, lang="zh"),
        top_workflow_id("EddWorkflow", corpus="configs/f2c_netcdf_fortran.json", action="resume", fix=True, ts=ts, lang="zh"),
        top_workflow_id("BisectWorkflow", corpus="bspline_fortran", fix=True, ts=ts, lang="zh"),
        top_workflow_id("TddWorkflow", entry_id="", ts=ts, lang="zh"),
        top_workflow_id("TddWorkflow", entry_id="gap_foo", ts=ts, lang="zh"),
        top_workflow_id("FixWorkflow", corpus="netcdf_fortran", phase="f2c", stem="examples/F77/pres_temp_4D_rd.F", ts=ts, lang="zh"),
    ]
    assert zh_cases == [
        "全C++验证-netcdf_fortran-1214_153512",
        "全C++验证并修复-netcdf_fortran-1214_153512",
        "自动修复-netcdf_fortran-续跑-1214_153512",
        "二分修复-bspline_fortran-1214_153512",
        "清空待修队列-1214_153512",
        "修复用例-gap_foo-1214_153512",
        "提取并修复-netcdf_fortran-转换失败-pres_temp_4D_rd-1214_153512",
    ]
    for wid in zh_cases:
        assert not _SHELL_UNSAFE.search(wid), wid

    en_cases = [
        top_workflow_id("EddWorkflow", corpus="configs/f2c_netcdf_fortran.json", action="allcpp", fix=False, ts=ts, lang="en"),
        top_workflow_id("EddWorkflow", corpus="configs/f2c_netcdf_fortran.json", action="resume", fix=True, ts=ts, lang="en"),
        top_workflow_id("BisectWorkflow", corpus="bspline_fortran", fix=False, ts=ts, lang="en"),
        top_workflow_id("TddWorkflow", entry_id="", ts=ts, lang="en"),
        top_workflow_id("TddWorkflow", entry_id="gap_foo", ts=ts, lang="en"),
    ]
    assert en_cases == [
        "verify-allcpp-netcdf_fortran-1214_153512",
        "auto-fix-netcdf_fortran-resume-1214_153512",
        "bisect-failures-bspline_fortran-1214_153512",
        "drain-todo-queue-1214_153512",
        "fix-test-gap_foo-1214_153512",
    ]
    for wid in en_cases:
        assert not _SHELL_UNSAFE.search(wid), wid


def test_child_and_grandchild_inherit_language_and_avoid_snowball():
    zh_parent = "自动修复-netcdf_fortran-续跑-1214_153512"
    zh_fix = child_fix_workflow_id(
        zh_parent,
        corpus="build_netcdf_fortran",
        phase="f2c",
        stem_or_key="examples/F77/pres_temp_4D_rd.F",
        fix_round=1,
        continue_count=0,
    )
    assert zh_fix == "提取并修复-netcdf_fortran-转换失败-pres_temp_4D_rd-第1轮-153512"
    zh_fix_c2 = child_fix_workflow_id(
        zh_parent,
        corpus="build_netcdf_fortran",
        phase="f2c",
        stem_or_key="examples/F77/pres_temp_4D_rd.F",
        fix_round=1,
        continue_count=2,
    )
    assert zh_fix_c2 == "提取并修复-netcdf_fortran-转换失败-pres_temp_4D_rd-第1轮-第2次-153512"
    zh_tdd = child_tdd_workflow_id(
        zh_fix,
        corpus="build_netcdf_fortran",
        entry_id="gap_guarded_use_fallback_param",
        fix_round=1,
    )
    assert zh_tdd == "修复转译器-netcdf_fortran-gap_guarded_use_fallback_param-第1轮-153512"

    en_parent = "auto-fix-netcdf_fortran-resume-1214_153512"
    en_fix = child_fix_workflow_id(
        en_parent,
        corpus="build_netcdf_fortran",
        phase="f2c",
        stem_or_key="examples/F77/pres_temp_4D_rd.F",
        fix_round=1,
        continue_count=0,
    )
    assert en_fix == "extract-and-fix-netcdf_fortran-convert-pres_temp_4D_rd-try1-153512"
    en_tdd = child_tdd_workflow_id(
        en_fix,
        corpus="build_netcdf_fortran",
        entry_id="gap_guarded_use_fallback_param",
        fix_round=1,
    )
    assert en_tdd == "repair-transpiler-netcdf_fortran-gap_guarded_use_fallback_param-try1-153512"


def test_cli_default_workflow_id_respects_flag_and_env(monkeypatch):
    monkeypatch.delenv("ALFORCE_WF_ID_LANG", raising=False)
    ns_default = argparse.Namespace(action="resume", fix=True, wf_lang=None, corpus="", entry=None)
    wid_zh = cli._default_workflow_id("EddWorkflow", "configs/f2c_netcdf_fortran.json", ns_default)
    assert wid_zh.startswith("自动修复-netcdf_fortran-续跑-")

    monkeypatch.setenv("ALFORCE_WF_ID_LANG", "en")
    wid_env_en = cli._default_workflow_id("EddWorkflow", "configs/f2c_netcdf_fortran.json", ns_default)
    assert wid_env_en.startswith("auto-fix-netcdf_fortran-resume-")

    ns_flag_zh = argparse.Namespace(action="resume", fix=True, wf_lang="zh", corpus="", entry=None)
    wid_flag_zh = cli._default_workflow_id("EddWorkflow", "configs/f2c_netcdf_fortran.json", ns_flag_zh)
    assert wid_flag_zh.startswith("自动修复-netcdf_fortran-续跑-")
