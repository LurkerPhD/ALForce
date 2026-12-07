"""Tests for bounded-memory parallel step3_parse and Phase 1 AST purge."""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from alforce.steps import step2_preproc
from alforce.steps.step2_preproc import _build_preproc_file_record
from alforce.steps.step3_parse import _parse_file_worker, run_parse


def test_parallel_parse_preserves_include_dirs_and_drains_live_models(
    tmp_path: Path, monkeypatch,
) -> None:
    inc_dir = tmp_path / "inc"
    inc_dir.mkdir()
    (inc_dir / "hdr.inc").write_text("      INTEGER X\n", encoding="utf-8")

    # Pad each file with a comment >180 KB so 3 files exceed the 500 KB parallel threshold.
    pad = "C " + ("A" * 70) + "\n"
    pad_block = pad * 2500  # ~182 KB
    sources = []
    for idx in range(3):
        p = tmp_path / f"u{idx}.f"
        p.write_text(
            f"      SUBROUTINE S{idx}()\n"
            f"      INCLUDE 'hdr.inc'\n"
            f"{pad_block}"
            f"      X = {idx}\n"
            f"      END\n",
            encoding="utf-8",
        )
        sources.append(p)

    monkeypatch.setattr(step2_preproc, "setup_logging", lambda *_args: None)
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    manifest = {
        "files": [
            {"id": f"f{idx}", "path": str(p), "flags": {}, "external_macro_candidate_sets": []}
            for idx, p in enumerate(sources)
        ]
    }
    monkeypatch.setattr(step2_preproc, "read_json", lambda *_args: manifest)
    preproc_out: dict = {}
    monkeypatch.setattr(
        step2_preproc, "write_json",
        lambda _wd, _name, value: preproc_out.update(value),
    )

    live_models: dict = {}
    step2_preproc.run_preproc(
        str(work_dir),
        include_dirs=[str(inc_dir)],
        fc="ifort",
        force=True,
        live_models_out=live_models,
    )
    assert preproc_out["include_dirs"] == [str(inc_dir)]
    assert preproc_out["fc"] == "ifort"
    assert len(live_models) == 3

    par_progs: dict = {}
    par_res = run_parse(
        str(work_dir),
        jobs=2,
        preproc_result=preproc_out,
        live_preproc_models=live_models,
        live_source_programs_out=par_progs,
    )
    assert live_models == {}
    assert [f["status"] for f in par_res["files"]] == ["ok", "ok", "ok"]
    assert set(par_progs) == {"f0", "f1", "f2"}


def test_full_pipeline_purges_phase1_source_programs_after_hir_conversion(
    tmp_path: Path,
) -> None:
    f90 = tmp_path / "p.f90"
    f90.write_text("program p\n  integer :: x\n  x = 1\nend program p\n", encoding="utf-8")
    pre = _build_preproc_file_record({"id": "f001", "path": str(f90), "flags": {}}, [str(tmp_path)], "gfortran")
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = PassContext.from_config(
        {"int_width": 4, "real_width": 4, "name_suffix": "_", "fortran_compiler": "gfortran", "saveall": False}
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, res.diagnostics.errors()
    assert ctx.bound_program is not None
    assert ctx.source_program is None
    assert ctx.source_programs == []
    assert ctx._live_source_programs == {}
