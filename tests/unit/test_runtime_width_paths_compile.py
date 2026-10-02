"""A PARAMETER's bit-op name carries ONE width, from the declaration.

The runtime paths the generator emits at both widths are exercised by
``tests/runtime/runtime_width_paths_compile.cpp``; the MODEL inquiries'
ANSWERS are checked by ``tests/runtime/model_inquiry_intrinsics.cpp``.  What
is left here is the Python side: which width the renderer substitutes, and
that it refuses rather than emitting an unresolved placeholder.


**留 unit（2026-10-02 重审）**: 单条, `import src` 查 PARAMETER 渲染器(占位符只解析一次)。运行那半在 tests/runtime/runtime_width_paths_compile.cpp。
"""

from __future__ import annotations

import os
import sys

SRC_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "src"))


def test_parameter_renderer_resolves_the_placeholder_once():
    """A PARAMETER's bit-op name carries ONE width, from the declaration.

    The table entry carries ``{w}``; the PARAMETER renderer used to build its
    own ``f2c::bit_not<f2c_i4>`` on top, producing
    ``f2c::bit_not<f2c_i4><f2c_i4>`` (parameter_has_function).  The table is
    the single authority, so the renderer substitutes the placeholder — and
    returns None when it cannot, so an unresolved ``{w}`` never reaches the
    generated C++.
    """
    if SRC_DIR not in sys.path:
        sys.path.insert(0, SRC_DIR)
    import src.cpp_ir  # noqa: F401  (type_mapping import order)
    from src.hir.nodes import HirFunctionCall, HirLiteral
    from src.param_expr import _resolve_call

    call = HirFunctionCall(name="NOT",
                           args=[HirLiteral(lit_type="INTEGER", value="0")])

    class _T:
        name = "f2c_i8"

    assert _resolve_call(call, {}, _T()) == "f2c::bit_not<f2c_i8>(0)"
    # No declaration type: refuse rather than emit an unresolved placeholder.
    assert _resolve_call(call, {}, None) is None
    # A NESTED helper needs the same declaration type threaded into the
    # argument, or the inner placeholder goes unresolved and the whole
    # constant is dropped (a67777 in parameter_has_function).
    inner = HirFunctionCall(name="ISHFT", args=[
        HirLiteral(lit_type="INTEGER", value="0"),
        HirLiteral(lit_type="INTEGER", value="1")])
    outer = HirFunctionCall(name="ISHFT", args=[
        inner, HirLiteral(lit_type="INTEGER", value="-1")])
    assert _resolve_call(outer, {}, _T()) == (
        "f2c::ishft<f2c_i8>(f2c::ishft<f2c_i8>(0, 1), -1)")
