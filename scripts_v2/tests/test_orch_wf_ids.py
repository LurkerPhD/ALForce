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
    assert extract_time_anchor("EDD主流程-netcdf_fortran-续跑-1214_153512") == "153512"
    assert extract_time_anchor("EDD-netcdf_fortran-resume-1214_153512") == "153512"
    assert infer_lang("EDD主流程-netcdf_fortran-续跑-1214_153512") == "zh"
    assert infer_lang("EDD-netcdf_fortran-resume-1214_153512") == "en"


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
        "EDD验证-netcdf_fortran-全C++-1214_153512",
        "EDD验证并修复-netcdf_fortran-全C++-1214_153512",
        "EDD主流程-netcdf_fortran-续跑-1214_153512",
        "EDD二分修复-bspline_fortran-1214_153512",
        "TDD主流程-清空待修队列-1214_153512",
        "TDD单测-gap_foo-1214_153512",
        "EDD↳提取-netcdf_fortran-转换失败-pres_temp_4D_rd-1214_153512",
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
        "EDD-verify-netcdf_fortran-allcpp-1214_153512",
        "EDD-netcdf_fortran-resume-1214_153512",
        "EDD-bisect-bspline_fortran-1214_153512",
        "TDD-drain-queue-1214_153512",
        "TDD-fix-gap_foo-1214_153512",
    ]
    for wid in en_cases:
        assert not _SHELL_UNSAFE.search(wid), wid


def test_child_and_grandchild_inherit_language_and_avoid_snowball():
    zh_parent = "EDD主流程-netcdf_fortran-续跑-1214_153512"
    zh_fix = child_fix_workflow_id(
        zh_parent,
        corpus="build_netcdf_fortran",
        phase="f2c",
        stem_or_key="examples/F77/pres_temp_4D_rd.F",
        fix_round=1,
        continue_count=0,
    )
    assert zh_fix == "EDD↳提取-netcdf_fortran-转换失败-pres_temp_4D_rd-第1轮-153512"
    zh_fix_c58 = child_fix_workflow_id(
        zh_parent,
        corpus="build_netcdf_fortran",
        phase="f2c",
        stem_or_key="examples/F77/pres_temp_4D_rd.F",
        fix_round=2,
        continue_count=58,
    )
    assert zh_fix_c58 == "EDD↳提取-netcdf_fortran-转换失败-pres_temp_4D_rd-第2轮-153512"
    assert "第58次" not in zh_fix_c58
    zh_tdd = child_tdd_workflow_id(
        zh_fix,
        corpus="build_netcdf_fortran",
        entry_id="gap_guarded_use_fallback_param",
        fix_round=1,
    )
    assert zh_tdd == "EDD↳提取↳TDD-netcdf_fortran-gap_guarded_use_fallback_param-第1轮-153512"

    en_parent = "EDD-netcdf_fortran-resume-1214_153512"
    en_fix = child_fix_workflow_id(
        en_parent,
        corpus="build_netcdf_fortran",
        phase="f2c",
        stem_or_key="examples/F77/pres_temp_4D_rd.F",
        fix_round=1,
        continue_count=0,
    )
    assert en_fix == "EDD-Fix-netcdf_fortran-convert-pres_temp_4D_rd-try1-153512"
    en_tdd = child_tdd_workflow_id(
        en_fix,
        corpus="build_netcdf_fortran",
        entry_id="gap_guarded_use_fallback_param",
        fix_round=1,
    )
    assert en_tdd == "EDD-Fix-TDD-netcdf_fortran-gap_guarded_use_fallback_param-try1-153512"


def test_cli_default_workflow_id_respects_flag_and_env(monkeypatch):
    monkeypatch.delenv("ALFORCE_WF_ID_LANG", raising=False)
    ns_default = argparse.Namespace(action="resume", fix=True, wf_lang=None, corpus="", entry=None)
    wid_zh = cli._default_workflow_id("EddWorkflow", "configs/f2c_netcdf_fortran.json", ns_default)
    assert wid_zh.startswith("EDD主流程-netcdf_fortran-续跑-")

    monkeypatch.setenv("ALFORCE_WF_ID_LANG", "en")
    wid_env_en = cli._default_workflow_id("EddWorkflow", "configs/f2c_netcdf_fortran.json", ns_default)
    assert wid_env_en.startswith("EDD-netcdf_fortran-resume-")

    ns_flag_zh = argparse.Namespace(action="resume", fix=True, wf_lang="zh", corpus="", entry=None)
    wid_flag_zh = cli._default_workflow_id("EddWorkflow", "configs/f2c_netcdf_fortran.json", ns_flag_zh)
    assert wid_flag_zh.startswith("EDD主流程-netcdf_fortran-续跑-")
