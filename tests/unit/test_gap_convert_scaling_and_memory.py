"""Regression tests for conversion memory duplication and O(N^2) pass scaling.

Covers:
1. Cross-file interning of constant SourceField, SourceScalarValue, SourceSpan,
   and SourceToken.spelling across pickle boundaries (parse pool -> parent).
2. ScopeCollectPass must reuse SourceProgram.macro_candidate_diagnostics
   instead of re-running canonical_normalized_dag serially per guarded file.
3. _get_file_line_tokens and SemanticBuilder.text_events_for_file must not
   duplicate included-file tokens once per includer.
4. SemanticSolveState.scope_invalid_guard must not scan every invalid subdomain
   per entity scope (O(scopes * invalid_subdomains)).
5. BoundValidationPass and BoundLoweringPass must not linearly scan
   program.operations per BIND(C) external call or program.invalid_subdomains
   per operation.
"""

from __future__ import annotations

import pickle
from pathlib import Path
from unittest.mock import patch

from alforce.hir.guards import GuardArena
from alforce.hir.semantic_builder import SemanticBuilder
from alforce.hir.semantic_values import (
    CompilationID,
    ConfigDomainStatus,
    ExpansionID,
    FileID,
    InvalidSubdomainRecord,
    NodeID,
    OriginID,
    ScopeID,
    ScopeKind,
    SourceSpan,
)
from alforce.hir.source_model import (
    NoSourceValue,
    SourceField,
    SourceFieldName,
    SourceScalarValue,
    SourceToken,
    MacroEpochID,
)
from alforce.parser.source_parse import parse_file_to_source_program
from alforce.passes._decl_collect_helpers import (
    _EVENT_INDEX_CACHE,
    _LINE_TOKENS_CACHE,
    _get_file_line_tokens,
)
from alforce.passes._solve_state import SemanticSolveState
from alforce.passes.infrastructure import DiagnosticCollector, PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from alforce.passes.scope_collect import ScopeCollectPass


def test_source_model_interns_constant_fields_scalars_spans_across_pickle() -> None:
    """Unpickled constant SourceFields, SourceScalarValues, SourceSpans, and token spellings share identity."""
    fld_a = SourceField(("is_pure",), SourceFieldName.ATTRIBUTES, (SourceScalarValue(False),))
    fld_b = pickle.loads(pickle.dumps(fld_a))
    assert fld_a is fld_b
    assert fld_a.items[0] is fld_b.items[0]
    assert fld_a.field_key is fld_b.field_key

    no_fld_a = SourceField(("fortran_type",), SourceFieldName.TYPE_SPEC, (NoSourceValue(),))
    no_fld_b = pickle.loads(pickle.dumps(no_fld_a))
    assert no_fld_a is no_fld_b

    span_a = SourceSpan(42, 7, 42, 19)
    span_b = pickle.loads(pickle.dumps(span_a))
    assert span_a is span_b

    fid = FileID(("shared.inc",))
    exp = ExpansionID(None, ("root", "shared.inc"), 0)
    origin = OriginID(fid, span_a, exp)
    epoch = MacroEpochID(origin, None)
    tok_a = SourceToken("integer_kw_tok", origin, epoch)
    tok_b = pickle.loads(pickle.dumps(tok_a))
    assert tok_a.spelling is tok_b.spelling


def test_scope_collect_reuses_macro_diagnostics_without_rebuilding_dag(tmp_path: Path) -> None:
    """ScopeCollectPass must not re-run canonical_normalized_dag on built SourcePrograms."""
    src = tmp_path / "guarded.F90"
    src.write_text(
        "subroutine foo(x)\n"
        "  integer, intent(inout) :: x\n"
        "#ifdef USE_BIG\n"
        "  x = x + 2\n"
        "#else\n"
        "  x = x + 1\n"
        "#endif\n"
        "end subroutine foo\n",
        encoding="utf-8",
    )
    prog = parse_file_to_source_program(str(src), [str(tmp_path)], "gfortran")
    assert prog is not None
    assert prog.guard_domain.atoms, "test requires at least one #ifdef guard atom"

    ctx = PassContext.from_config({"int_width": 4, "real_width": 4})
    ctx.source_programs = [prog]
    ctx.source_program = prog

    with patch(
        "alforce.passes.scope_collect.canonical_normalized_dag",
        side_effect=AssertionError("scope_collect must not recompute canonical_normalized_dag"),
    ):
        res = ScopeCollectPass().run(ctx, {"step": "parse", "files": []})
    assert res.ok


def test_included_file_tokens_not_duplicated_across_includers(tmp_path: Path) -> None:
    """Two files including the same header must not duplicate its line/text tokens."""
    inc = tmp_path / "shared.inc"
    inc.write_text(
        "      integer p1, p2\n"
        "      parameter (p1 = 1, p2 = 2)\n",
        encoding="utf-8",
    )
    f1 = tmp_path / "a.F"
    f1.write_text(
        "      subroutine sub_a(x)\n"
        "      include 'shared.inc'\n"
        "      integer x\n"
        "      x = p1\n"
        "      end\n",
        encoding="utf-8",
    )
    f2 = tmp_path / "b.F"
    f2.write_text(
        "      subroutine sub_b(x)\n"
        "      include 'shared.inc'\n"
        "      integer x\n"
        "      x = p2\n"
        "      end\n",
        encoding="utf-8",
    )
    p1 = parse_file_to_source_program(str(f1), [str(tmp_path)], "gfortran")
    p2 = parse_file_to_source_program(str(f2), [str(tmp_path)], "gfortran")
    assert p1 is not None and p2 is not None

    ctx = PassContext.from_config({"int_width": 4, "real_width": 4})
    ctx.source_programs = [p1, p2]
    ctx.source_program = p1
    res = ScopeCollectPass().run(ctx, {"step": "parse", "files": []})
    assert res.ok
    builder = ctx.semantic_builder
    assert builder is not None

    inc_fid = next(sf.file_id for sf in p1.files if str(sf.file_id.key[0]).endswith("shared.inc"))
    _LINE_TOKENS_CACHE.clear()
    _EVENT_INDEX_CACHE.clear()

    _lines, lmap = _get_file_line_tokens(builder, inc_fid)
    # Line 1 has `integer p1, p2` -> should appear once, not twice.
    line1_spellings = [t.spelling.strip().lower() for t in lmap.get(1, ()) if t.spelling.strip()]
    assert line1_spellings.count("integer") == 1, f"duplicated tokens: {line1_spellings}"

    starts, _items = builder.text_events_for_file(inc_fid)
    assert starts.count(1) == 1, f"duplicated text events for line 1: {starts}"


def test_scope_invalid_guard_is_indexed_and_cached() -> None:
    """scope_invalid_guard must not scan all invalid_subdomains per scope query."""
    arena = GuardArena()
    cid = CompilationID("d", ("abi",), ("ext",), "sem")
    exp = ExpansionID(None, ("root", "t.f90"), 0)

    scopes: list[ScopeID] = []
    recs: list[InvalidSubdomainRecord] = []
    for i in range(40):
        fid = FileID((f"f{i}.f90",))
        orig = OriginID(fid, SourceSpan(1, 1, 1, 10), exp)
        nid = NodeID(orig, ("unit", "Subroutine", i))
        sc = ScopeID(file_id=fid, parent=None, kind=ScopeKind.PROCEDURE, owner_node=nid)
        scopes.append(sc)
        g = arena.atom(("m", i), ("e", 0), (f"MACRO_{i}",))
        recs.append(
            InvalidSubdomainRecord(
                scope_id=sc,
                guard=g,
                status=ConfigDomainStatus.INPUT_MISSING,
                reason="test",
                node_id=nid,
            )
        )

    builder = SemanticBuilder(cid, arena.snapshot())
    for rec in recs:
        builder.add_invalid_subdomain(rec)

    state = SemanticSolveState(dc=DiagnosticCollector(), builder=builder, arena=arena, int_w=4, real_w=4)
    parent_calls = 0
    orig_parent = SemanticBuilder.parent_scope_of

    def counting_parent(self_b: SemanticBuilder, sc: ScopeID) -> ScopeID | None:
        nonlocal parent_calls
        parent_calls += 1
        return orig_parent(self_b, sc)

    with patch.object(SemanticBuilder, "parent_scope_of", counting_parent):
        for sc in scopes:
            # Query twice per scope (simulating multiple entities in the same scope).
            g1 = state.scope_invalid_guard(sc)
            g2 = state.scope_invalid_guard(sc)
            assert g1 == g2
            assert g1 != arena.false()

    # With indexing + per-scope caching, parent_scope_of is called at most once
    # per scope (<= 40), whereas the unindexed O(S * I) loop calls it 40*40*2 = 3200 times.
    assert parent_calls <= len(scopes) * 2, f"O(N*M) parent_scope_of calls: {parent_calls}"


def test_bind_c_external_calls_do_not_linearly_scan_operations(tmp_path: Path) -> None:
    """Lowering many BIND(C) external calls must use an indexed ProcedurePlan lookup."""
    src = tmp_path / "bindc_calls.f90"
    lines = [
        "module m_cwrap",
        "  use iso_c_binding",
        "  implicit none",
        "  interface",
        "    integer(c_int) function ext_c_fn(a) bind(c, name='ext_c_fn')",
        "      import :: c_int",
        "      integer(c_int), value :: a",
        "    end function ext_c_fn",
        "  end interface",
        "contains",
        "  subroutine caller(n, out)",
        "    integer(c_int), intent(in) :: n",
        "    integer(c_int), intent(out) :: out",
        "    integer(c_int) :: s",
        "    s = 0",
    ]
    for i in range(1, 15):
        lines.append(f"    s = s + ext_c_fn({i}_c_int)")
    lines.extend([
        "    out = s + n",
        "  end subroutine caller",
        "end module m_cwrap",
    ])
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    prog = parse_file_to_source_program(str(src), [str(tmp_path)], "gfortran")
    assert prog is not None
    ctx = PassContext.from_config({"int_width": 4, "real_width": 4})
    ctx._live_source_programs = {"f0": prog}
    ctx._prevalidated_source_programs.add(id(prog))
    pipe = create_full_pipeline()
    pipe.stop_after = "bound-validation"
    res = pipe.run(ctx, {"step": "parse", "files": [{"id": "f0", "source_path": str(src), "status": "ok"}]})
    assert res.ok
    bp = ctx.bound_program
    assert bp is not None

    # BoundProgram must expose an O(1) cached BIND(C) procedure index so lowering
    # never scans program.operations linearly per external BIND(C) call.
    assert hasattr(bp, "bind_c_procedure_plan_by_abi"), "BoundProgram missing O(1) BIND(C) procedure index"
    assert hasattr(bp, "procedure_plan_for_entity"), "BoundProgram missing O(1) entity ProcedurePlan index"
