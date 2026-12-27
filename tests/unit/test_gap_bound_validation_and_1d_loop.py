"""Regression tests for BoundProgram.invalid_guard_for_node indexing and 1D whole-vec slice loop lowering."""

from __future__ import annotations

from pathlib import Path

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
from alforce.parser.source_parse import parse_file_to_source_program
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline


def test_bound_program_invalid_guard_for_node_is_indexed() -> None:
    """BoundProgram.invalid_guard_for_node must use a cached node index rather than linear scan."""
    arena = GuardArena()
    cid = CompilationID("d", ("abi",), ("ext",), "sem")
    exp = ExpansionID(None, ("root", "t.f90"), 0)

    nids: list[NodeID] = []
    recs: list[InvalidSubdomainRecord] = []
    for i in range(40):
        fid = FileID((f"f{i}.f90",))
        orig = OriginID(fid, SourceSpan(1, 1, 1, 10), exp)
        nid = NodeID(orig, ("unit", "Subroutine", i))
        sc = ScopeID(file_id=fid, parent=None, kind=ScopeKind.PROCEDURE, owner_node=nid)
        g = arena.atom(("m", i), ("e", 0), (f"MACRO_{i}",))
        nids.append(nid)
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
    from alforce.hir.bound_program import validate_and_seal

    bp = validate_and_seal(builder)
    g0 = bp.invalid_guard_for_node(nids[0], arena)
    assert g0 != arena.false()
    # Must populate a cached index inside _lazy rather than scanning invalid_subdomains linearly.
    assert "_invalid_guards_by_node" in bp._lazy


def test_1d_slice_loop_lowers_whole_vec_and_dummy_accum(tmp_path: Path) -> None:
    """1D slice assignments mixing whole 1D arrays and scalar ArrayRef must lower to slice_span_1d loops."""
    src = tmp_path / "vec_accum.f90"
    src.write_text(
        "module m_va\n"
        "  implicit none\n"
        "contains\n"
        "  subroutine step(nat, trans, amat_sd, amat_dd)\n"
        "    integer, intent(in) :: nat\n"
        "    real(8), intent(in) :: trans(3, nat)\n"
        "    real(8), intent(inout) :: amat_sd(:)\n"
        "    real(8), intent(inout) :: amat_dd(:, :)\n"
        "    real(8) :: vec(3), dg1(3), dg2(3), rij(3)\n"
        "    real(8), allocatable :: gloc(:, :)\n"
        "    integer :: i\n"
        "    allocate(gloc(3, nat))\n"
        "    rij = 1.0d0\n"
        "    dg1 = 2.0d0\n"
        "    dg2 = 3.0d0\n"
        "    do i = 1, nat\n"
        "      vec(:) = rij + trans(:, i)\n"
        "      amat_sd = amat_sd + vec * 0.5d0\n"
        "      amat_dd(:, 1) = amat_dd(:, 1) - vec * vec(1) * 3.0d0\n"
        "      gloc(:, i) = gloc(:, i) - (dg1 + dg2) * 0.5d0\n"
        "    end do\n"
        "    deallocate(gloc)\n"
        "  end subroutine step\n"
        "end module m_va\n",
        encoding="utf-8",
    )
    prog = parse_file_to_source_program(str(src), [str(tmp_path)], "gfortran")
    assert prog is not None
    ctx = PassContext.from_config({"int_width": 4, "real_width": 4})
    ctx._live_source_programs = {"f0": prog}
    ctx._prevalidated_source_programs.add(id(prog))
    res = create_full_pipeline().run(
        ctx, {"step": "parse", "files": [{"id": "f0", "source_path": str(src), "status": "ok"}]}
    )
    assert res.ok
    emitted = next(iter(ctx._emitted.values()))["cpp"]
    # All 4 vector statements inside the loop must lower to slice_span_1d loops.
    assert emitted.count("f2c::for_each_1d") >= 4, (
        f"expected >= 4 scalarized 1D loops, got {emitted.count('f2c::for_each_1d')}:\n{emitted}"
    )
