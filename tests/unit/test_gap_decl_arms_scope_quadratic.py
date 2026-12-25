"""OpenFAST SubDyn_Output_Params.f90 — O(N^2) semantic-solve slowdown in
``SemanticBuilder.decl_arms_for_scope()`` and ``SemanticBuilder.add_dependency()``.

Provenance:
  - Trigger stem: ``SubDyn_Output_Params``
    (``benchmark/032-openfast/openfast/modules/subdyn/src/SubDyn_Output_Params.f90``,
    33,261 lines, ~21,981 PARAMETER declarations plus large PARAMETER arrays such
    as ``MNfmKe`` and ``ParamIndxAry1..13`` referencing all scalar PARAMETERs in
    the same module scope).
  - ``step6_transpile`` takes ~25-28 minutes on this single module while earlier
    passes finish in <7s.

Root causes:
  1. Primary O(N^2) in ``src/alforce/hir/semantic_builder.py:4423``:
     ``SemanticBuilder.decl_arms_for_scope(scope_id)`` rebuilds
     ``{name: tuple(arms) for name, arms in by_name.items()}`` on every call
     with no per-scope cache (contrast ``scope_decls_by_key()`` at line 4434,
     which caches and invalidates on ``add_decl_arm`` / ``replace_decl_arms``).
  2. Five pass call sites invoke ``decl_arms_for_scope(scope).get(name, ())`` or
     ``.values()`` inside per-entity / per-call loops instead of O(1)
     ``decl_arms_for_key(scope, name)``:
     - ``src/alforce/passes/_solve_decls.py:615`` (main SubDyn_Output_Params stall:
       called once per referenced PARAMETER dependency -> O(N^2) dict copies)
     - ``src/alforce/passes/_const_types.py:848``
     - ``src/alforce/passes/_const_derived.py:107``
     - ``src/alforce/passes/operation_plan.py:578``
     - ``src/alforce/passes/implicit_entity.py:958,977,983,1042``
  3. Secondary O(N^2) in ``semantic-solve`` at
     ``src/alforce/hir/semantic_builder.py:2537-2545``:
     ``SemanticBuilder.add_dependency(dependent, dependency)`` stores edges in a
     Python ``list`` and checks ``if dependency not in edges:`` linearly. When a
     single array PARAMETER cell (e.g. ``MNfmKe`` or ``ParamIndxAry``) depends
     on N scalar PARAMETERs, adding those N edges performs N*(N-1)/2 ``CellKey``
     equality comparisons.
  4. Audit note (downstream ``bound-lowering``):
     ``src/alforce/lowering/bound_unit.py:798-803`` also scans
     ``(*global_vars, *mod_gvs)`` linearly for every module ``constexpr``
     PARAMETER (O(N^2) in module PARAMETER count).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from alforce.hir.guards import GuardArena
from alforce.hir.semantic_builder import (
    CellKey,
    CollectedDeclArm,
    SemanticBuilder,
)
from alforce.hir.semantic_values import (
    CompilationID,
    EntityID,
    EntityKind,
    ExpansionID,
    FileID,
    NodeID,
    OriginID,
    ScopeID,
    ScopeKind,
    SourceSpan,
)
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def _make_builder_and_scopes() -> tuple[SemanticBuilder, GuardArena, ScopeID, ScopeID, FileID]:
    arena = GuardArena()
    builder = SemanticBuilder(CompilationID("decl-arms-cache-test", (), (), "sem"), arena.snapshot())
    file_id = FileID(("synthetic_params.f90",))
    origin_a = OriginID(file_id, SourceSpan(1, 1, 1, 10), ExpansionID(None, (), 0))
    origin_b = OriginID(file_id, SourceSpan(20, 1, 20, 10), ExpansionID(None, (), 0))
    scope_a = ScopeID(file_id, None, ScopeKind.MODULE, NodeID(origin_a, ("unit", 0)))
    scope_b = ScopeID(file_id, None, ScopeKind.MODULE, NodeID(origin_b, ("unit", 1)))
    builder.add_scope(scope_a)
    builder.add_scope(scope_b)
    return builder, arena, scope_a, scope_b, file_id


def _make_arm(
    file_id: FileID,
    scope_id: ScopeID,
    arena: GuardArena,
    name: str,
    idx: int,
    var_type: str = "INTEGER",
) -> CollectedDeclArm:
    origin = OriginID(file_id, SourceSpan(idx + 2, 1, idx + 2, 20), ExpansionID(None, (), 0))
    decl_node = NodeID(origin, ("decl", idx))
    eid = EntityID(EntityKind.DATA, scope_id, decl_node, idx)
    return CollectedDeclArm(
        entity_id=eid,
        scope_id=scope_id,
        var_name=name,
        guard=arena.true(),
        var_type=var_type,
        kind_value=4,
        kind_name="",
        kind_selector_node=None,
        kind_selector_token="",
        is_parameter=True,
        initializer_node=None,
        decl_node_id=decl_node,
        origin=origin,
    )


def _build_large_param_module_source(param_count: int) -> str:
    """Synthetic module mirroring SubDyn_Output_Params.f90's scalar + array PARAMETER layout."""
    lines = [
        "module mod_kinds",
        "  implicit none",
        "  integer, parameter :: IntKi = 4",
        "end module mod_kinds",
        "",
        "module big_params",
        "  use mod_kinds",
        "  implicit none",
        "  public",
        "  integer, parameter :: Time = 0",
    ]
    for i in range(1, param_count + 1):
        lines.append(f"  integer(IntKi), parameter :: P_{i:05d} = {i}")
    lines.append(f"  integer(IntKi), parameter :: MaxOutPts = {param_count}")
    elems = ", ".join(f"P_{i:05d}" for i in range(1, param_count + 1))
    lines.append(f"  integer(IntKi), parameter :: ParamIndxAry({param_count}) = (/ {elems} /)")
    lines.append("end module big_params")
    return "\n".join(lines) + "\n"


def _build_single_key_callsites_source(repeat_count: int) -> str:
    """Valid Fortran exercising single-key/loop callers in semantic-solve,
    implicit-entity, and operation-plan with a controllable statement count."""
    spec_lines = [
        f"    integer :: arr_out_{i}(ovl(mod_arr))" for i in range(1, repeat_count + 1)
    ]
    call_lines = []
    for i in range(1, repeat_count + 1):
        call_lines.append(f"    res = res + size(arr_out_{i}) + ovl(mod_pair) + helper({i}) + mod_arr(1)")
        call_lines.append("    call mod_cb(res)")
    return "\n".join([
        "module mod_base",
        "  implicit none",
        "  type :: pair_t",
        "    integer :: a = 1",
        "  end type pair_t",
        "  type(pair_t), parameter :: mod_pair = pair_t(7)",
        "  integer :: mod_arr(4)",
        "  abstract interface",
        "    subroutine cb_iface(x)",
        "      integer, intent(inout) :: x",
        "    end subroutine cb_iface",
        "  end interface",
        "  procedure(cb_iface), pointer :: mod_cb => null()",
        "  interface ovl",
        "    module procedure ovl_scalar, ovl_arr, ovl_pair",
        "  end interface",
        "contains",
        "  pure integer function ovl_scalar(x)",
        "    integer, intent(in) :: x",
        "    ovl_scalar = x",
        "  end function ovl_scalar",
        "  pure integer function ovl_arr(x)",
        "    integer, intent(in) :: x(:)",
        "    ovl_arr = size(x)",
        "  end function ovl_arr",
        "  pure integer function ovl_pair(p)",
        "    type(pair_t), intent(in) :: p",
        "    ovl_pair = p%a",
        "  end function ovl_pair",
        "  integer function helper(x)",
        "    integer, intent(in) :: x",
        "    helper = x + 1",
        "  end function helper",
        "end module mod_base",
        "",
        "module mod_caller",
        "  use mod_base",
        "  implicit none",
        "  integer, parameter :: c1 = mod_pair%a",
        "contains",
        "  subroutine run_calls(res)",
        "    integer, intent(out) :: res",
        *spec_lines,
        "    res = c1",
        *call_lines,
        "  end subroutine run_calls",
        "end module mod_caller",
        "",
    ])


def _run_pipeline_counting_decl_arms_for_scope(
    tmp_path: Path,
    filename: str,
    source: str,
    monkeypatch: Any,
) -> tuple[bool, dict[str, int], int]:
    src = tmp_path / filename
    src.write_text(source, encoding="utf-8")
    parsed = parse_source_file(src)
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = PassContext.from_config({
        "fortran_compiler": "gfortran",
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
    })
    pipe = create_full_pipeline()

    active_pass = [""]
    calls_by_pass: dict[str, int] = {}
    total_copied_entries = 0

    for ps in pipe.passes:
        orig_run = ps.run

        def _make_wrapped(pass_name: str, fn: Any) -> Any:
            def _wrapped(c: Any, d: Any) -> Any:
                prev = active_pass[0]
                active_pass[0] = pass_name
                try:
                    return fn(c, d)
                finally:
                    active_pass[0] = prev

            return _wrapped

        ps.run = _make_wrapped(ps.name, orig_run)

    orig_decl_arms_for_scope = SemanticBuilder.decl_arms_for_scope

    def _counted_decl_arms_for_scope(self: SemanticBuilder, scope_id: ScopeID) -> Any:
        nonlocal total_copied_entries
        pname = active_pass[0]
        calls_by_pass[pname] = calls_by_pass.get(pname, 0) + 1
        res = orig_decl_arms_for_scope(self, scope_id)
        total_copied_entries += len(res)
        return res

    with monkeypatch.context() as patch:
        patch.setattr(SemanticBuilder, "decl_arms_for_scope", _counted_decl_arms_for_scope)
        result = pipe.run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)

    errors = [(d.code, d.message) for d in result.diagnostics.errors()]
    assert result.ok, errors
    return result.ok, calls_by_pass, total_copied_entries


def test_decl_arms_for_scope_caches_per_scope_and_invalidates_on_write() -> None:
    builder, arena, scope_a, scope_b, file_id = _make_builder_and_scopes()
    arm_a0 = _make_arm(file_id, scope_a, arena, "p0", 0)
    arm_b0 = _make_arm(file_id, scope_b, arena, "q0", 1)
    builder.add_decl_arm(arm_a0)
    builder.add_decl_arm(arm_b0)

    # Repeated reads without intervening writes must reuse the cached mapping
    # instead of rebuilding {name: tuple(arms) for ...} on every call.
    m1 = builder.decl_arms_for_scope(scope_a)
    m2 = builder.decl_arms_for_scope(scope_a)
    assert m1 is m2, "decl_arms_for_scope rebuilt a fresh dict on consecutive reads"
    assert m1["p0"] == (arm_a0,)
    assert builder.decl_arms_for_key(scope_a, "p0") == (arm_a0,)

    # add_decl_arm must invalidate the cache for scope_a.
    arm_a1 = _make_arm(file_id, scope_a, arena, "p1", 2)
    builder.add_decl_arm(arm_a1)
    m3 = builder.decl_arms_for_scope(scope_a)
    m4 = builder.decl_arms_for_scope(scope_a)
    assert m3 is not m1
    assert m3 is m4
    assert m3["p0"] == (arm_a0,)
    assert m3["p1"] == (arm_a1,)
    assert builder.decl_arms_for_scope(scope_b)["q0"] == (arm_b0,)

    # replace_decl_arms must also invalidate the cache for scope_a.
    arm_a0_new = _make_arm(file_id, scope_a, arena, "p0", 3, var_type="REAL")
    builder.replace_decl_arms(scope_a, "p0", [arm_a0_new])
    m5 = builder.decl_arms_for_scope(scope_a)
    m6 = builder.decl_arms_for_scope(scope_a)
    assert m5 is not m3
    assert m5 is m6
    assert m5["p0"] == (arm_a0_new,)
    assert builder.decl_arms_for_key(scope_a, "p0") == (arm_a0_new,)


def test_large_param_module_semantic_solve_avoids_quadratic_decl_arms_for_scope(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    _, calls_small, _ = _run_pipeline_counting_decl_arms_for_scope(
        tmp_path,
        "big_params_40.f90",
        _build_large_param_module_source(40),
        monkeypatch,
    )
    _, calls_large, _ = _run_pipeline_counting_decl_arms_for_scope(
        tmp_path,
        "big_params_160.f90",
        _build_large_param_module_source(160),
        monkeypatch,
    )

    ss_small = calls_small.get("semantic-solve", 0)
    ss_large = calls_large.get("semantic-solve", 0)
    # _solve_decls.py:615 must use O(1) decl_arms_for_key(ent_scope, ent_name)
    # instead of decl_arms_for_scope(ent_scope).get(ent_name, ()) inside the
    # per-PARAMETER dependency loop (currently 83 calls at N=40 -> 323 at N=160).
    assert ss_large == 0, (
        f"semantic-solve called decl_arms_for_scope {ss_small} times at N=40 "
        f"and {ss_large} times at N=160; expected 0 (use decl_arms_for_key)"
    )

    total_small = sum(calls_small.values())
    total_large = sum(calls_large.values())
    assert total_large == total_small, (
        f"decl_arms_for_scope calls grew with PARAMETER count: "
        f"{total_small} (N=40) -> {total_large} (N=160); breakdown={calls_large}"
    )


def test_single_key_pass_callers_use_decl_arms_for_key(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    _, calls_2, _ = _run_pipeline_counting_decl_arms_for_scope(
        tmp_path,
        "callsites_2.f90",
        _build_single_key_callsites_source(2),
        monkeypatch,
    )
    _, calls_8, _ = _run_pipeline_counting_decl_arms_for_scope(
        tmp_path,
        "callsites_8.f90",
        _build_single_key_callsites_source(8),
        monkeypatch,
    )

    # semantic-solve (_solve_decls:615, _const_types:848, _const_derived:107)
    # and operation-plan (operation_plan:578) only need single-key lookups and
    # must use decl_arms_for_key instead of decl_arms_for_scope.
    assert calls_8.get("semantic-solve", 0) == 0, (
        f"semantic-solve still calls decl_arms_for_scope: {calls_8}"
    )
    assert calls_8.get("operation-plan", 0) == 0, (
        f"operation-plan still calls decl_arms_for_scope: {calls_8}"
    )

    # implicit-entity's per-call loop (implicit_entity:958,977,983,1042) must not
    # invoke decl_arms_for_scope per call site (only O(units) scope snapshots).
    ie_2 = calls_2.get("implicit-entity", 0)
    ie_8 = calls_8.get("implicit-entity", 0)
    assert ie_8 == ie_2, (
        f"implicit-entity decl_arms_for_scope calls scaled with call-site count: "
        f"{ie_2} (M=2) -> {ie_8} (M=8)"
    )


def test_add_dependency_deduplication_is_not_quadratic() -> None:
    """Secondary O(N^2) hotspot in semantic-solve: SemanticBuilder.add_dependency
    checks ``if dependency not in edges:`` on a list, causing N*(N-1)/2 CellKey
    comparisons when a large PARAMETER array depends on N scalar PARAMETERs."""

    class _CountedSubject:
        eq_calls = 0

        def __init__(self, idx: int) -> None:
            self.idx = idx

        def __hash__(self) -> int:
            return hash(("counted_dep_subject", self.idx))

        def __eq__(self, other: object) -> bool:
            _CountedSubject.eq_calls += 1
            return isinstance(other, _CountedSubject) and self.idx == other.idx

    arena = GuardArena()
    builder = SemanticBuilder(CompilationID("dep-scaling-test", (), (), "sem"), arena.snapshot())
    dependent = CellKey(_CountedSubject(-1), "R2", "param_value")
    n_deps = 200
    targets = [CellKey(_CountedSubject(i), "R2", "param_value") for i in range(n_deps)]

    _CountedSubject.eq_calls = 0
    for dep in targets:
        builder.add_dependency(dependent, dep)
    distinct_eq_calls = _CountedSubject.eq_calls

    # Re-adding duplicates must stay deduplicated without linear list scans.
    for dep in targets[:10]:
        builder.add_dependency(dependent, dep)

    # On current HEAD, distinct_eq_calls == 200 * 199 / 2 == 19,900 (O(N^2)).
    # With O(1) hash-based deduplication, distinct keys trigger O(1) eq calls.
    assert distinct_eq_calls <= n_deps, (
        f"quadratic list membership scan in SemanticBuilder.add_dependency: "
        f"{distinct_eq_calls} __eq__ comparisons for {n_deps} distinct edges"
    )

    # Verify dependency ordering and deduplication remain intact for solve_sccs.
    visited: list[CellKey] = []
    builder.solve_sccs(lambda scc: visited.extend(scc))
    assert len(visited) == n_deps + 1
    assert visited[-1] == dependent
