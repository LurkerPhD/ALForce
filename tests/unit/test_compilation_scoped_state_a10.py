"""Tests for A10: compilation-scoped analysis caches, ContextVar retbuf counter, and seal cleanup."""

from __future__ import annotations

from pathlib import Path

from alforce.lowering import _call_slot, _expr_helpers, _stmt_decls, _stmt_storage
from alforce.lowering.bound_call import _next_retbuf_idx, retbuf_scope
from alforce.passes.declaration_collect import _EVENT_INDEX_CACHE, _LINE_TOKENS_CACHE
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from alforce.passes.scope_collect import _LOGICAL_EVENT_INDEX_CACHE
from alforce.passes.semantic_seal import SemanticSealPass
from tests.unit._helpers import parse_file_entry


def _compile_prog(tmp_path: Path, name: str, code: str) -> PassContext:
    p = tmp_path / f"{name}.f90"
    p.write_text(code, encoding="utf-8")
    parsed = parse_file_entry(
        {"id": name, "path": str(p), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    return ctx


def test_bound_program_cached_analysis_and_no_module_cache_globals(tmp_path: Path) -> None:
    ctx1 = _compile_prog(
        tmp_path,
        "p1",
        "module m1\n  integer, parameter :: arr(2) = (/ 1, 2 /)\nend module m1\n",
    )
    ctx2 = _compile_prog(
        tmp_path,
        "p2",
        "module m2\n  integer, parameter :: arr(2) = (/ 3, 4 /)\nend module m2\n",
    )
    bp1 = ctx1.bound_program
    bp2 = ctx2.bound_program
    assert bp1 is not None and bp2 is not None

    calls = 0

    def _compute() -> object:
        nonlocal calls
        calls += 1
        return object()

    v1a = bp1.cached_analysis("a10_probe", _compute)
    v1b = bp1.cached_analysis("a10_probe", _compute)
    v2 = bp2.cached_analysis("a10_probe", _compute)
    assert v1a is v1b
    assert v2 is not v1a
    assert calls == 2

    for mod, bad_attrs in (
        (_expr_helpers, ("_LAST_MPA_CID", "_LAST_MPA_EIDS")),
        (_stmt_decls, ("_LAST_REF_IDX_CID", "_LAST_REF_IDX_VAL")),
        (_stmt_storage, ("_LAST_PREPROC_MODS_CID", "_LAST_PREPROC_MODS_VAL")),
        (_call_slot, ("_retbuf_counter",)),
    ):
        for attr in bad_attrs:
            assert not hasattr(mod, attr), f"{mod.__name__}.{attr} should be removed"


def test_retbuf_scope_isolates_nested_counters() -> None:
    with retbuf_scope():
        assert _next_retbuf_idx() == 0
        assert _next_retbuf_idx() == 1
        with retbuf_scope():
            assert _next_retbuf_idx() == 0
        assert _next_retbuf_idx() == 2


def test_semantic_seal_clears_phase1_caches_on_failure() -> None:
    _EVENT_INDEX_CACHE[("dummy",)] = {}
    _LINE_TOKENS_CACHE[("dummy",)] = {}
    _LOGICAL_EVENT_INDEX_CACHE[("dummy",)] = {}
    ctx = PassContext()
    res = SemanticSealPass().run(ctx, {})
    assert not res.ok
    assert not _EVENT_INDEX_CACHE
    assert not _LINE_TOKENS_CACHE
    assert not _LOGICAL_EVENT_INDEX_CACHE
