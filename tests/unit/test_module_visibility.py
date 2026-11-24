"""Unit tests for module USE visibility (PRIVATE) filtering and cycle detection.

Covers audit finding #8: PRIVATE module variables must not be importable via
USE, and USE dependency cycles must be diagnosed (not silently accepted).
"""

import pytest

from src.passes.infrastructure import PassContext, PassPipeline
from src.passes.module_use_pass import ModuleUsePass
from src.passes.ast_to_hir import FortranASTToHIRPass
from src.cpp_ir.cpp_types import CppFundamentalType
from src.hir.nodes import (
    HirUnit, HirUnitKind, HirDeclaration, HirSymbol, HirUseStmt,
)


def _make_ctx(h_units):
    ctx = PassContext()
    ctx.hir_units = h_units
    return ctx


def _module(name, body, private_default=False, private_names=None,
            public_names=None, contains=None):
    return HirUnit(
        kind=HirUnitKind.MODULE, name=name, file_id="t.f90",
        body=body,
        private_default=private_default,
        private_names=private_names or [],
        public_names=public_names or [],
        contains=contains or [],
    )


def _decl(varnames, attributes=None):
    return HirDeclaration(
        var_type="INTEGER",
        variables=[HirSymbol(name=n, cpp_name=n,
                             cpp_type=CppFundamentalType("f2c_integer", 4))
                   for n in varnames],
        attributes=attributes or [],
    )


def _use(module_name):
    return HirUseStmt(module_name=module_name)


def _prog(name):
    return HirUnit(kind=HirUnitKind.PROGRAM, name=name, file_id="t.f90",
                   body=[_use("m")])


class TestPrivateVisibility:
    def test_default_private_hides_vars(self):
        mod = _module("m", [_decl(["pub"]), _decl(["secret"])],
                      private_default=True, public_names=["pub"])
        ctx = _make_ctx([mod, _prog("p")])
        ModuleUsePass().run(ctx, {})
        assert ctx.module_visibility["m"] == {
            "pub": "public", "secret": "private"
        }
        # USE must only import public vars
        imports = set()
        for names in ctx.module_use_map.values():
            imports.update(names)
        assert "pub" in imports
        assert "secret" not in imports

    def test_private_attribute_hides_var(self):
        mod = _module("m", [_decl(["a"]), _decl(["b"], attributes=["PRIVATE"])])
        ctx = _make_ctx([mod, _prog("p")])
        ModuleUsePass().run(ctx, {})
        imports = set()
        for names in ctx.module_use_map.values():
            imports.update(names)
        assert "a" in imports
        assert "b" not in imports

    def test_public_default_imports_all(self):
        mod = _module("m", [_decl(["x"]), _decl(["y"])])
        ctx = _make_ctx([mod, _prog("p")])
        ModuleUsePass().run(ctx, {})
        imports = set()
        for names in ctx.module_use_map.values():
            imports.update(names)
        assert imports == {"x", "y"}

    def test_private_default_with_public_list(self):
        mod = _module("m", [_decl(["a"]), _decl(["b"])],
                      private_default=True, public_names=["b"])
        ctx = _make_ctx([mod, _prog("p")])
        ModuleUsePass().run(ctx, {})
        imports = set()
        for names in ctx.module_use_map.values():
            imports.update(names)
        assert imports == {"b"}


class TestUseCycleDetection:
    def test_no_cycle(self):
        a = _module("a", [_use("b")])
        b = _module("b", [])
        ctx = _make_ctx([a, b, _prog("p")])
        r = ModuleUsePass().run(ctx, {})
        assert not [d for d in r.diagnostics.diagnostics
                    if d.code == "W040"]

    def test_direct_self_cycle(self):
        a = _module("a", [_use("a")])
        ctx = _make_ctx([a, _prog("p")])
        r = ModuleUsePass().run(ctx, {})
        cycles = [d for d in r.diagnostics.diagnostics if d.code == "W040"]
        assert len(cycles) == 1
        assert "a" in cycles[0].message

    def test_two_module_cycle(self):
        a = _module("a", [_use("b")])
        b = _module("b", [_use("a")])
        ctx = _make_ctx([a, b, _prog("p")])
        r = ModuleUsePass().run(ctx, {})
        cycles = [d for d in r.diagnostics.diagnostics if d.code == "W040"]
        assert len(cycles) >= 1
        # the cycle path mentions both modules
        assert "a" in cycles[0].message and "b" in cycles[0].message

    def test_transitive_cycle(self):
        a = _module("a", [_use("b")])
        b = _module("b", [_use("c")])
        c = _module("c", [_use("a")])
        ctx = _make_ctx([a, b, c, _prog("p")])
        r = ModuleUsePass().run(ctx, {})
        cycles = [d for d in r.diagnostics.diagnostics if d.code == "W040"]
        assert len(cycles) >= 1


class TestPipelineWiring:
    def test_visibility_wired_through_ast_to_hir(self, tmp_path):
        from src.passes.pipeline_def import create_full_pipeline
        from src.steps.step2_preproc import _build_preproc_file_record
        from src.steps.step3_parse import _parse_file_worker

        src = (
            "module m\n"
            "  implicit none\n"
            "  private\n"
            "  public :: pub\n"
            "  integer :: pub = 1\n"
            "  integer :: secret = 2\n"
            "end module m\n"
            "program p\n"
            "  use m\n"
            "  integer :: x\n"
            "  x = pub\n"
            "end program p\n"
        )
        p = tmp_path / "t.f90"
        p.write_text(src, encoding="utf-8")
        preproc = _build_preproc_file_record(
            {"id": "t", "path": str(p), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        ctx = PassContext()
        res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]

        bad = tmp_path / "t_bad.f90"
        bad.write_text(
            src.replace("  integer :: x\n  x = pub", "  implicit none\n  integer :: x\n  x = secret"),
            encoding="utf-8",
        )
        bad_pre = _build_preproc_file_record(
            {"id": "t_bad", "path": str(bad), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        bad_parsed = _parse_file_worker(bad_pre)
        bad_res = create_full_pipeline().run(PassContext(), {"step": "parse", "files": [bad_parsed]}, fail_fast=False)
        assert not bad_res.ok
