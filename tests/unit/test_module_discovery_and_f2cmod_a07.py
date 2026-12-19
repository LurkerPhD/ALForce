"""Tests for A07: decoupled module discovery, .f2cmod freshness, and write-after-seal."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from alforce.hir.f2cmod import build_f2cmod_artifact, read_f2cmod, write_f2cmod
from alforce.parser.source_parse import parse_file_to_source_program
from alforce.passes.ast_to_hir import FortranASTToHIRPass
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_f2cmod_stale_disk_source_is_rejected(tmp_path: Path) -> None:
    proj = tmp_path / "stale_mod"
    proj.mkdir()
    mod_src = proj / "prov_m.f90"
    mod_text = "module prov_m\n  integer :: val = 1\nend module prov_m\n"
    mod_src.write_text(mod_text, encoding="utf-8")
    mod_prog = parse_file_to_source_program(str(mod_src), [str(proj)], "gfortran")
    assert mod_prog is not None
    art = build_f2cmod_artifact(
        source_path=str(mod_src),
        source_sha256=hashlib.sha256(mod_src.read_bytes()).hexdigest(),
        flags={"compiler": "gfortran", "int_width": 4, "real_width": 4},
        program=mod_prog,
    )
    mod_dir = tmp_path / "mods"
    write_f2cmod(mod_dir / "prov_m.f2cmod", art)

    # Mutate disk source after writing .f2cmod
    mod_src.write_text("module prov_m\n  integer :: val = 99\nend module prov_m\n", encoding="utf-8")

    caller = proj / "caller.f90"
    caller.write_text("program p\n  use prov_m\nend program p\n", encoding="utf-8")
    parsed = parse_file_entry({"id": "caller", "path": str(caller), "flags": {}}, [str(proj)], "gfortran")
    ctx = PassContext()
    ctx.mod_dirs = (str(mod_dir),)
    ctx.allow_heuristic_module_scan = False
    res = FortranASTToHIRPass().run(ctx, {"files": [parsed]})
    assert res.ok
    assert not ctx.external_module_file_ids
    assert any("Skipped stale .f2cmod" in d.message for d in res.diagnostics.diagnostics)


def test_f2cmod_written_only_after_semantic_seal(tmp_path: Path) -> None:
    bad_dir = tmp_path / "bad_mod"
    good_dir = tmp_path / "good_mod"
    out_bad = tmp_path / "out_bad"
    out_good = tmp_path / "out_good"
    bad_dir.mkdir()
    good_dir.mkdir()

    bad_src = bad_dir / "broken_m.f90"
    bad_src.write_text(
        "module broken_m\n  implicit none\ncontains\n  subroutine s()\n    x = 1\n  end subroutine s\nend module broken_m\n",
        encoding="utf-8",
    )
    bad_parsed = parse_file_entry({"id": "broken_m", "path": str(bad_src), "flags": {}}, [str(bad_dir)], "gfortran")
    ctx_bad = PassContext()
    ctx_bad.mod_out_dir = str(out_bad)
    res_bad = create_full_pipeline().run(ctx_bad, {"step": "parse", "files": [bad_parsed]}, fail_fast=False)
    assert not res_bad.ok
    assert not (out_bad / "broken_m.f2cmod").exists()

    good_src = good_dir / "valid_m.f90"
    good_src.write_text("module valid_m\n  integer :: k = 7\nend module valid_m\n", encoding="utf-8")
    good_parsed = parse_file_entry({"id": "valid_m", "path": str(good_src), "flags": {}}, [str(good_dir)], "gfortran")
    ctx_good = PassContext()
    ctx_good.mod_out_dir = str(out_good)
    res_good = create_full_pipeline().run(ctx_good, {"step": "parse", "files": [good_parsed]}, fail_fast=False)
    assert res_good.ok
    written = out_good / "valid_m.f2cmod"
    assert written.is_file()
    assert read_f2cmod(written).artifact_stage == "semantic_verified"


def test_explicit_manifest_disables_heuristic_scan(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "manifest_proj"
    proj.mkdir()
    mod_src = proj / "explicit_m.f90"
    mod_src.write_text("module explicit_m\n  integer :: n = 3\nend module explicit_m\n", encoding="utf-8")
    caller = proj / "use_m.f90"
    caller.write_text("program p\n  use explicit_m\n  print *, n\nend program p\n", encoding="utf-8")

    def _forbid_walk(*args, **kwargs):
        raise AssertionError("os.walk must not run when manifest satisfies external modules")

    monkeypatch.setattr(os, "walk", _forbid_walk)
    parsed = parse_file_entry({"id": "use_m", "path": str(caller), "flags": {}}, [str(proj)], "gfortran")
    ctx = PassContext()
    ctx.allow_heuristic_module_scan = False
    ctx.external_module_manifest = {"explicit_m": str(mod_src)}
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok
    assert {ctx.source_file_paths[fid] for fid in ctx.external_module_file_ids} == {str(mod_src)}


def test_duplicate_heuristic_module_emits_ambiguity_warning(tmp_path: Path) -> None:
    proj = tmp_path / "dup_proj"
    proj.mkdir()
    (proj / "a_dup.f90").write_text("module dup_m\n  integer :: v = 1\nend module dup_m\n", encoding="utf-8")
    (proj / "b_dup.f90").write_text("module dup_m\n  integer :: v = 2\nend module dup_m\n", encoding="utf-8")
    caller = proj / "caller.f90"
    caller.write_text("program p\n  use dup_m\nend program p\n", encoding="utf-8")

    parsed = parse_file_entry({"id": "caller", "path": str(caller), "flags": {}}, [str(proj)], "gfortran")
    ctx = PassContext()
    res = FortranASTToHIRPass().run(ctx, {"files": [parsed]})
    assert res.ok
    assert any(d.code == "W_MOD_AMBIG" for d in res.diagnostics.warnings())


def test_ast_to_hir_does_not_import_steps() -> None:
    txt = (REPO_ROOT / "src" / "alforce" / "passes" / "ast_to_hir.py").read_text(encoding="utf-8")
    assert "alforce.steps" not in txt
