"""EQUIVALENCE element byte size must never silently default to INTEGER (4 bytes).

Round-20 audit finding (group C, finding 5): assumed-length ``CHARACTER(LEN=*)``
and deferred-length ``CHARACTER(LEN=:)`` do not have statically known byte
widths, so ``_elem_byte_size_from_decl`` / ``_elem_byte_size`` must return
``None`` (never ``4``), while statically sized types return their exact width.
"""

from __future__ import annotations

from pathlib import Path

from src.hir.guards import GuardArena
from src.hir.semantic_builder import make_guarded_value
from src.hir.semantic_plans import (
    BoundDeclaration,
    NoInitializer,
    NoShape,
    NoStorage,
    StaticByteExtent,
    TypeLayout,
)
from src.hir.semantic_values import (
    AssumedCharacterLength,
    CoverageEvidenceKind,
    DefaultKind,
    DeferredCharacterLength,
    DerivedTypeExpr,
    EntityID,
    EntityKind,
    ExpansionID,
    ExplicitCharacterLength,
    ExplicitKind,
    FileID,
    GuardedCase,
    IntegerLiteral,
    IntentMode,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NoCharacterLength,
    NodeID,
    OriginID,
    PlanFamily,
    PlanID,
    Role,
    ScopeID,
    ScopeKind,
    SourceSpan,
    StorageKind,
    TypeID,
)
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.passes.solve_array_const import _elem_byte_size
from src.passes.storage_lifecycle_plan import _elem_byte_size_from_decl
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _dummy_bdecl(texpr) -> BoundDeclaration:
    arena = GuardArena()
    g = arena.true()
    fid = FileID(("test.f90",))
    exp = ExpansionID(None, ("test",), 0)
    orig = OriginID(fid, SourceSpan(1, 1, 1, 1), exp)
    nid = NodeID(orig, ("root", "decl"))
    scope = ScopeID(fid, None, ScopeKind.PROGRAM, nid)
    eid = EntityID(EntityKind.DATA, scope, nid, 0)
    default_role = Role(
        EntityKind.DATA,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
        IntentMode.UNSPECIFIED,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
        False,
    )
    return BoundDeclaration(
        entity=eid,
        guard=g,
        type=make_guarded_value(arena, g, (GuardedCase(g, texpr, (orig,)),), kind=CoverageEvidenceKind.SCOPE_RESOLUTION),
        shape=make_guarded_value(arena, g, (GuardedCase(g, NoShape(), (orig,)),), kind=CoverageEvidenceKind.SCOPE_RESOLUTION),
        role=make_guarded_value(arena, g, (GuardedCase(g, default_role, (orig,)),), kind=CoverageEvidenceKind.SCOPE_RESOLUTION),
        owner=scope,
        initializer=make_guarded_value(arena, g, (GuardedCase(g, NoInitializer(), (orig,)),), kind=CoverageEvidenceKind.SCOPE_RESOLUTION),
        storage=make_guarded_value(arena, g, (GuardedCase(g, NoStorage(), (orig,)),), kind=CoverageEvidenceKind.SCOPE_RESOLUTION),
        name_plan_id=PlanID(PlanFamily.NAME, eid),
    )


def test_assumed_length_character_is_not_four_bytes() -> None:
    """``CHARACTER(LEN=*)`` must never default to 4 bytes."""
    texpr = IntrinsicTypeExpr(IntrinsicCategory.CHARACTER, DefaultKind(), AssumedCharacterLength())
    assert _elem_byte_size(texpr, 4, 4) is None
    assert _elem_byte_size_from_decl(_dummy_bdecl(texpr), {}, 4, 4) is None


def test_deferred_length_character_is_not_four_bytes() -> None:
    """``CHARACTER(LEN=:)`` has no static byte size and must never return 4."""
    texpr = IntrinsicTypeExpr(IntrinsicCategory.CHARACTER, DefaultKind(), DeferredCharacterLength())
    assert _elem_byte_size(texpr, 4, 4) is None
    assert _elem_byte_size_from_decl(_dummy_bdecl(texpr), {}, 4, 4) is None


def test_known_character_length_is_honoured() -> None:
    texpr = IntrinsicTypeExpr(
        IntrinsicCategory.CHARACTER,
        DefaultKind(),
        ExplicitCharacterLength(IntegerLiteral(10, DefaultKind())),
    )
    assert _elem_byte_size(texpr, 4, 4) == 10
    assert _elem_byte_size_from_decl(_dummy_bdecl(texpr), {}, 4, 4) == 10


def test_fundamental_size_is_honoured() -> None:
    i4 = IntrinsicTypeExpr(
        IntrinsicCategory.INTEGER,
        ExplicitKind(IntegerLiteral(4, DefaultKind())),
        NoCharacterLength(),
    )
    r8 = IntrinsicTypeExpr(
        IntrinsicCategory.REAL,
        ExplicitKind(IntegerLiteral(8, DefaultKind())),
        NoCharacterLength(),
    )
    assert _elem_byte_size(i4, 4, 4) == 4
    assert _elem_byte_size(r8, 4, 4) == 8
    assert _elem_byte_size_from_decl(_dummy_bdecl(i4), {}, 4, 4) == 4
    assert _elem_byte_size_from_decl(_dummy_bdecl(r8), {}, 4, 4) == 8


def test_named_type_size_is_honoured() -> None:
    arena = GuardArena()
    g = arena.true()
    fid = FileID(("dt.f90",))
    exp = ExpansionID(None, ("test",), 0)
    orig = OriginID(fid, SourceSpan(1, 1, 1, 1), exp)
    nid = NodeID(orig, ("root", "dt"))
    scope = ScopeID(fid, None, ScopeKind.PROGRAM, nid)
    eid = EntityID(EntityKind.DERIVED_TYPE, scope, nid, 0)
    tid = TypeID(eid, nid)
    layout = TypeLayout(
        type_id=tid,
        guard=g,
        parent_types=(),
        members=(),
        bindings=(),
        generics=(),
        finals=(),
        size=make_guarded_value(arena, g, (GuardedCase(g, StaticByteExtent(24), (orig,)),), kind=CoverageEvidenceKind.PLAN_CONSTRUCTION),
        alignment=make_guarded_value(arena, g, (GuardedCase(g, 8, (orig,)),), kind=CoverageEvidenceKind.PLAN_CONSTRUCTION),
    )
    dt_texpr = DerivedTypeExpr(type_id=tid, polymorphic=False, parameters=())
    assert _elem_byte_size_from_decl(_dummy_bdecl(dt_texpr), {tid: layout}, 4, 4) == 24


def test_equivalence_storage_plan_byte_sizes_end_to_end(tmp_path: Path) -> None:
    """End-to-end StoragePlan honors CHARACTER*10 and derived-type byte widths."""
    src = tmp_path / "eq_bytes.f90"
    src.write_text(
        """\
program p
  type :: pt
    real(8) :: x, y, z
  end type pt
  character*10 :: c10
  character*1 :: c1(10)
  type(pt) :: p1, p2
  equivalence (c10, c1(1)), (p1, p2)
  c1(10) = 'z'
  p2%z = 1.0d0
end program p
""",
        encoding="utf-8",
    )
    pre = _build_preproc_file_record({"id": "eq_bytes", "path": str(src), "flags": {}}, [str(tmp_path)], "gfortran")
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, res.diagnostics.errors()
    bp = ctx.bound_program
    assert bp is not None
    eq_sizes = sorted(
        sp.byte_size.cases[0].value.byte_count
        for sp in bp.storage
        if sp.storage_id.kind is StorageKind.EQUIVALENCE
        and isinstance(sp.byte_size.cases[0].value, StaticByteExtent)
    )
    assert eq_sizes == [10, 24]
