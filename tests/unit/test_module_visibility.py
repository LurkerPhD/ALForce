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
    def test_visibility_wired_through_ast_to_hir(self):
        # Full pipeline from dict AST: private_default/public_names must
        # survive AST → HIR and reach ModuleUsePass.
        from src.passes.pipeline_def import create_full_pipeline
        from src.parser.parser import FortranParser
        from src.lexer.lexer import tokenize
        from src.steps.step3_parse import ast_to_dict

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
        toks = tokenize(src, "t.f90", free_format=True)
        p = FortranParser(toks)
        units = [ast_to_dict(u) for u in p.parse()]
        parse_result = {
            "files": [{"status": "ok", "source_path": "t.f90", "id": "t",
                       "units": units}]
        }
        ctx = PassContext()
        pipe = create_full_pipeline()
        pipe.run(ctx, parse_result)
        assert ctx.module_visibility["m"]["pub"] == "public"
        assert ctx.module_visibility["m"]["secret"] == "private"
        imports = set()
        for names in ctx.module_use_map.values():
            imports.update(names)
        assert "pub" in imports
        assert "secret" not in imports
