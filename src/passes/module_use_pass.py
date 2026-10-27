"""
ModuleUsePass — analyze MODULE-level variables and USE statement imports.

Three responsibilities (pure analysis — no transformations):
1. Collect top-level variable declarations from each MODULE unit's body
2. Find all USE statements and map each using unit to the module's variables
3. Populate ctx.module_vars and ctx.module_use_map for the lowering pass

Populates:
  - ctx.module_vars: ``Dict[str, List[Dict]]``
      module_name_lower → [{name, cpp_type, is_parameter, init_value}, ...]
   - ctx.module_use_map: ``Dict[Tuple[str, str], List[str]]``
       (file_id, unit_name_lower) → [var_name_lower, ...]
   - ctx.module_rename_map: ``Dict[Tuple[str, str], Dict[str, str]]``
       (file_id, unit_name_lower) → {local_name: original_name, ...}
"""

from __future__ import annotations
import os
import re
from typing import Dict, List, Tuple, Any, Optional, Set, Iterable

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppNamedType, CppStringType,
    is_void_cpp_type, char_kind_of,
)
from src.cpp_ir.nodes import CppStructDef
from src.diagnostics import DiagnosticCollector
from src.hir.nodes import (
    HirUnitKind, HirDeclaration, HirUseStmt, HirLiteral, HirUnaryOp,
    HirSymbol, HirUnit, HirExpr, HirStructureDef,
)
from src.hir import branch_scope
from src.hir.use_visibility import (
    use_imports_name, use_local_name, use_local_names, var_visibility,
)
from src.hir.bindings import binding_target_names
from src.ast_nodes import FortranType, NodeType
from src.intrinsics import INTRINSIC_MODULE_NAMES
from src.type_mapping import (
    fortran_to_cpp_type, TypeMappingFlags, derived_type_member_to_cpp_member,
)
from src.param_expr import resolve_hir_param_expr, inline_named_constants
from src.pipeline_utils import is_fortran_file, is_free_format

# ── Native-module index bounds ──────────────────────────────────────
# Tier 2 of the search roots a walk at a converted unit's PARENT directory, so
# its radius is a property of where the deck lives, not of the project: an
# ordinary layout puts the project's own tree inside it, and a deck in a
# scratch directory under /tmp puts the whole filesystem there (measured:
# 244,131 Fortran files, no .cpp ever produced — round-20 audit, C-4).  These
# bounds are far above any real project's module-search radius (MYSTRAN's is
# ~2000 files over ~6 levels) while keeping the failure a slow search instead
# of a hang.  Hitting either reports W044.
MAX_NATIVE_INDEX_DEPTH = 8
MAX_NATIVE_INDEX_FILES = 20000

# The textual gate ``_index_native_sources`` applies before it lexes a
# candidate file: a file that defines no MODULE contributes nothing to the
# index, and asking the raw text is ~100x cheaper than lexing+parsing it to
# find that out.  Deliberately over-broad — MODULE PROCEDURE, END MODULE and
# SUBMODULE headers also match — so the gate can only cost an extra parse,
# never hide a module definition.  MULTILINE is required: it anchors at the
# start of every line, not just the file.  Leading whitespace is allowed
# because fixed-form statements begin after the label columns.
_MODULE_HEADER_RE = re.compile(r'^[ \t]*(?:SUB)?MODULE\b',
                               re.IGNORECASE | re.MULTILINE)


class ModuleUsePass(Pass):
    """Analyze module-level variables and USE statement imports."""

    name = "module-use"
    description = "Collect module variables and USE statement imports"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols"}
    produces: Set[str] = {"module_vars", "module_use_map", "module_proc_map",
                          "module_proc_members", "module_proc_imports",
                          "module_rename_map", "module_rename_owner",
                          "module_visibility", "global_symbols",
                          "external_module_use", "external_struct_defs",
                          "external_module_proc_sigs",
                          "mixed_build"}

    # The diagnostic collector, created at construction rather than in
    # ``run`` so a derivation entry point called on its own (the native-module
    # index, and the unit tests that drive it directly) reports the same way
    # the pass does instead of raising AttributeError on its failure path.
    # A usable pre-``run()`` fallback, not ``None``: a derivation entry point
    # (``_build_native_module_index``, driven directly by unit tests) may emit
    # diagnostics before ``run`` installs its own collector, and ``None`` would
    # turn that into an AttributeError.  ``__init__`` shadows this per instance,
    # so no two instances ever share the fallback.
    _dc: DiagnosticCollector = DiagnosticCollector()

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._dc = DiagnosticCollector()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        # ── Session mode ──
        # The conversion session's units are ctx.hir_units; a session that
        # does NOT convert a PROGRAM unit keeps a native Fortran PROGRAM in
        # the executable — the mixed build.  Single authority for the flag:
        # TypeDeclPass mirrors derived-type layout to the Fortran ABI when it
        # is set, and EmitPass derives the F2C_MIXED_BUILD macro from it.
        ctx.mixed_build = not any(
            hu.kind == HirUnitKind.PROGRAM for hu in ctx.hir_units)
        # ── Phase 1: Collect module-level variables from HIR ──
        h_units = ctx.hir_units
        module_vars, module_visibility = self._collect_module_vars(h_units, ctx)
        ctx.module_visibility = module_visibility

        # ── Phase 2: Scan HIR bodies for USE statements ──
        module_use_map: Dict[Tuple[str, str], List[str]] = {}
        module_rename_map: Dict[Tuple[str, str], Dict[str, str]] = {}
        external_module_use: Dict[Tuple[str, str], Dict[str, Dict]] = {}
        # (local_alias, original_name) -> the module the alias was imported
        # from.  A local alias names at most one module (Fortran forbids two
        # imports of the same local name), so this pairing identifies the
        # source module exactly where ``module_proc_map`` (original name ->
        # module) cannot: two modules may each export a procedure of the same
        # name, and a caller that needs both must rename one (F2018 11.2.2 —
        # without the rename the reference is ambiguous and rejected).
        # ``module_rename_map`` records the alias -> original half; this
        # records the half that says WHICH module the alias came from.
        rename_owner: Dict[Tuple[str, str], str] = {}
        # (file_id, unit) → {local proc spelling → set of modules that export
        # it}, accumulated from the unit's OWN USE statements.  Filtered to a
        # single owner after the scan (a name two used modules both export is
        # ambiguous and stays with the flat map), then extended down every
        # host chain like ``module_rename_map``.
        proc_import_sets: Dict[Tuple[str, str], Dict[str, Set[str]]] = {}
        # Names of modules converted in this run — anything a USE references
        # outside this set is an external (native-Fortran) module.
        converted_modules = {hu.name.lower() for hu in h_units
                             if hu.kind == HirUnitKind.MODULE}
        # Module name → file_id, to distinguish a USE that references a module
        # lowered into the SAME translation unit (same file_id → the variable
        # definition and reference share one .cpp) from a cross-file USE (the
        # variable's symbol is provided by another object — native Fortran in a
        # mixed build, or the module's own .cpp in full conversion).
        module_file_map = {hu.name.lower(): hu.file_id for hu in h_units
                           if hu.kind == HirUnitKind.MODULE}
        # Variable types of modules that are referenced via USE but NOT
        # converted (they stay native Fortran): read from their own source.
        external_module_vars, external_structs, external_module_procs, \
            external_module_proc_sigs = \
            self._collect_external_module_vars(ctx, converted_modules)
        # The width set every PARAMETER fold in this pass reads (see
        # ``_hir_param_init_to_cpp``): a MODEL inquiry whose literal argument
        # carries no kind of its own takes its model from the build's default
        # width for the literal's class.  Built once, from the session's own
        # flags, so the converted and native halves of the export index fold
        # at the same widths.
        flags = TypeMappingFlags(int_width=ctx.int_width,
                                 real_width=ctx.real_width,
                                 compiler=ctx.fortran_compiler,
                                 mixed_build=ctx.mixed_build)
        # Transitive public-entity set of each CONVERTED module (own
        # declarations + re-exported USE entities, each tagged with its
        # owning module) — the converted analogue of
        # ``external_module_vars``, resolved the same way.
        converted_exports = self._build_converted_module_exports(
            h_units, module_vars, external_module_vars, module_visibility,
            flags)

        # The MODULE each USE-associated spelling is bound to, per using unit:
        # (file_id, unit) → {local spelling → (module, declared spelling)}.
        # ``module_use_map`` records only the NAMES, so the install step below
        # could not tell two modules' same-named declarations apart and took
        # whichever reached the GLOBAL scope first (gap_dg_function_kinds_4:
        # ``three`` USEs ``m2``, yet its ``i1`` resolved to ``m1``'s constant).
        # The USE statement is what states the association (F2018 11.2.2), so
        # the owner is recorded here, while the statement is in hand.  A
        # spelling two used modules both export is ambiguous (illegal without
        # a rename) and is recorded as ``None``, leaving the flat answer — the
        # same rule ``_finalize_proc_imports`` applies to procedures.
        import_owner: Dict[Tuple[str, str],
                           Dict[str, Optional[Tuple[str, str]]]] = {}
        for hu in h_units:
            self._scan_hir_use(hu, module_use_map, module_rename_map,
                               module_vars, module_visibility,
                               external_module_vars, external_module_use,
                               converted_modules, module_file_map,
                               converted_exports, rename_owner, flags,
                               proc_import_sets=proc_import_sets,
                               external_module_procs=external_module_procs,
                               proc_import_members=self._build_module_proc_members(h_units),
                               import_owner=import_owner)
        self._propagate_host_renames(h_units, module_rename_map,
                                     module_use_map, ctx.global_symbols)
        ctx.module_proc_imports = self._finalize_proc_imports(
            h_units, proc_import_sets, module_rename_map, module_use_map,
            ctx.global_symbols)

        ctx.module_vars = module_vars
        ctx.module_use_map = module_use_map
        ctx.module_rename_map = module_rename_map
        ctx.module_rename_owner = rename_owner
        ctx.external_module_use = external_module_use
        # Derived-type struct definitions the using units need in their own
        # .h — the defining module stays native Fortran and never emits a
        # header, so the struct body must be re-emitted where it is used.
        ctx.external_struct_defs = self._collect_external_struct_defs(
            external_module_use, external_structs, ctx.global_symbols, h_units)
        # Phase 2 (part 3): install imported module-variable symbols into the
        # using units' scopes.  SymbolCollector._annotate_unit_usage runs
        # BEFORE this pass and mints a type-less placeholder symbol for any
        # call-shaped name — a module array element ``EIG_PARAMS(1)`` is
        # modeled in the HIR as a HirFunctionCall (Fortran's ``name(expr)``
        # syntax ambiguity), so a USE-imported array variable gets a
        # placeholder (``is_array=False``, ``cpp_type=None``) in the using
        # unit's scope.  That placeholder shadows the module variable's real
        # global-scope symbol in per-unit lookup, so lowering would emit a
        # procedure call (F2C_ABI_PROC) instead of an array reference.
        # The module's own declaration is the semantic authority for the
        # symbol; installing it here (overwriting only placeholders, never a
        # real unit-local declaration, which per Fortran scoping shadows the
        # import) keeps the scoped symbol table the single source of truth.
        gs = ctx.global_symbols
        for (fid, uname), vnames in module_use_map.items():
            if not uname:
                continue
            gs.set_current_unit(uname, file_id=fid or "")
            _unit_owners = (import_owner or {}).get((fid, uname), {})
            for vn in vnames:
                gsym = gs.lookup_global(vn)
                # A converted module's declaration is looked up in ITS OWN
                # scope, which is the entity this USE binds (F2018 11.2.2) —
                # not the flat global answer, which is whichever module of
                # that name was recorded first.  An alias (``k1 => k``) is
                # bound through ``module_rename_map`` at the reference, so it
                # keeps the flat behaviour that path already handles.
                _own = _unit_owners.get(vn)
                if _own is not None and _own[1] == vn:
                    _mod_sym = gs.lookup_in_unit(
                        _own[0], _own[1],
                        file_id=module_file_map.get(_own[0], "") or "")
                    if _mod_sym is not None:
                        gsym = _mod_sym
                if gsym is None:
                    continue
                # A module variable's declaration is its semantic authority.
                # A same-named global symbol that is NOT the imported entity
                # itself — a pure COMMON member of a DIFFERENT program unit
                # (e.g. a BLOCK DATA's ``INTEGER ME`` vs the module's
                # ``real(8), allocatable :: me(:,:)``), or a global procedure
                # (e.g. another module's CONTAINS ``SUBROUTINE GRID`` vs this
                # module's ``INTEGER, ALLOCATABLE :: grid(:,:)``) — must never
                # be installed into the using unit's scope: the global
                # entity's shape/type/role would pollute every per-unit lookup
                # (gap_common_var_pollutes_module_array /
                # gap_proc_name_shadows_module_array).
                #
                # The collision only blocks the GLOBAL slot (the layout /
                # procedure entity holds it, so ``_record_module_var`` cannot
                # register the module variable there).  The USE-imported
                # entity is the module variable itself, whose declaration
                # lives in the module's own scope — ``external_module_use``
                # (this pass' authoritative USE-import record) carries the
                # owning module, so the module's scope symbol is installed
                # instead.  Without it the using unit's per-unit lookup
                # resolves to the global COMMON/procedure entity and the
                # module array is misclassified (``is_array=False``), passing
                # the descriptor address where the callee expects the data
                # pointer (gap_common_member_module_array_abi /
                # gap_proc_name_shadows_module_array).
                if gsym.is_common and not gsym.is_procedure:
                    ext = (external_module_use or {}).get(
                        (fid, uname), {}).get(vn)
                    if ext is None:
                        continue
                    # ``ext`` is a record whose shape is declared in the
                    # lowering layer (``ExternalModuleVarInfo``); this layer
                    # may not import it (layer guard), so the two keys the
                    # lookup needs are narrowed explicitly.  ``lookup_in_unit``
                    # calls ``.lower()`` on both, so a record missing either
                    # key would crash rather than miss.
                    ext_module = ext.get("module")
                    ext_name = ext.get("name")
                    if not ext_module or not ext_name:
                        continue
                    mod_sym = gs.lookup_in_unit(ext_module, ext_name)
                    if mod_sym is None:
                        continue
                    gsym = mod_sym
                elif gsym.is_procedure:
                    # A USE-imported name that is recorded in
                    # ``external_module_use`` is a module VARIABLE import (the
                    # record only carries module variables, never module
                    # procedures) — the global procedure merely shares its
                    # name, so the module's own scope symbol is the semantic
                    # authority.  A USE-imported module procedure (no record)
                    # keeps the global procedure symbol.
                    ext = (external_module_use or {}).get(
                        (fid, uname), {}).get(vn)
                    if ext is not None:
                        # Same shape/narrowing as the COMMON branch above:
                        # the record type lives in the lowering layer, so the
                        # keys the lookup dereferences are checked here.
                        ext_module = ext.get("module")
                        ext_name = ext.get("name")
                        if ext_module and ext_name:
                            mod_sym = gs.lookup_in_unit(ext_module, ext_name)
                            if mod_sym is not None:
                                gsym = mod_sym
                cur = gs.lookup_current(vn)
                if cur is None or (cur.cpp_type is None
                                   and not cur.fortran_type
                                   and not cur.is_procedure):
                    gs.declare_current(vn, gsym)
        gs.set_current_unit(None)

        # ── Phase 3 (part 1): USE dependency cycle detection ──
        # A module that USEs itself (directly or transitively) is ill-formed
        # Fortran.  Emit a WARNING so the author can break the cycle instead of
        # silently generating broken globals.
        cycles = self._detect_use_cycles(h_units)
        for cyc in cycles:
            self._dc.warning(
                "W040", f"USE dependency cycle detected: {' -> '.join(cyc)}"
            )

        # ── Phase 3 (part 2): Build module_proc_map: procedure → parent module ──
        # Converted modules contribute their CONTAINS procedures (from HIR);
        # external (unconverted) modules contribute theirs from their source
        # files (``_collect_external_module_vars``), so a converted caller can
        # mangle a call to a native-module procedure as F2C_ABI_MODULE(mod,
        # proc) instead of the bare F2C_ABI_PROC spelling — the native
        # Fortran object only defines the module-mangled symbol.
        module_proc_map = self._build_module_proc_map(h_units)
        module_proc_map.update(external_module_procs or {})
        ctx.module_proc_map = module_proc_map
        # The same facts in a SEPARATE, non-flattening shape: module → its own
        # procedure names.  ``module_proc_map`` above keys on the bare name, so
        # it holds exactly ONE owner per name and a caller inside the OTHER
        # module of a same-named pair must not read it.  The companion map is
        # what lets ``module_proc_owner`` ask the calling unit's OWN module
        # whether it declares the name — the fact the flat map cannot represent
        # (016-json-fortran jf_test_44/45 callback).
        ctx.module_proc_members = self._build_module_proc_members(h_units)

        # The native-module half of the CALLEE authority, handed to
        # ``CalleeSignaturePass`` — the pass that OWNS ``callee_signatures``
        # and runs later in Phase 2 (this pass is Phase 1).  Recorded here
        # rather than written into ``callee_signatures`` directly: a pass may
        # not write a field another pass has not produced yet, and duplicating
        # the "fill the authority" step would be a second producer.  Consumers
        # need it because ``callee_signatures`` is where every one of them asks
        # "what does this procedure take and return" — the type-resolution pass
        # (a type-bound reference's result type), the ABI classifier (how to
        # wrap the actuals), the forward-declaration pass (how many slots the
        # extern reserves) — and CalleeSignaturePass fills it from
        # ``hir_units`` alone, so a procedure of a module that is not in the
        # conversion set was simply unknown there and every reference to one
        # stayed untyped (H008).
        ctx.external_module_proc_sigs = dict(external_module_proc_sigs or {})

        return PassResult.success(input_data, diagnostics=self._dc)

    def _collect_module_vars(self, h_units: List[HirUnit],
                             ctx: PassContext
                             ) -> Tuple[Dict[str, List[Dict]], Dict[str, Dict[str, str]]]:
        """Phase 1: collect module-level variables and their visibility."""
        module_vars: Dict[str, List[Dict]] = {}
        module_visibility: Dict[str, Dict[str, str]] = {}
        for hu in h_units:
            # A SUBMODULE opens a module-like scope too: its variables are
            # defined under its own scope name (gfortran: ``__a.a_b_MOD_v``),
            # so they must be collected here or the unit's own body finds no
            # declaration for them.  It is still not a USE target — that
            # question is asked of ``kind == MODULE`` at every USE-facing
            # site.
            if not hu.is_module_scope:
                continue
            mname = hu.name.lower()
            info_list: List[Dict] = []
            visibility: Dict[str, str] = {}
            # Bare `private` makes everything private unless `public :: x`.
            default_private = bool(getattr(hu, 'private_default', False))
            explicit_public = {
                n.lower() for n in getattr(hu, 'public_names', [])}
            explicit_private = {
                n.lower() for n in getattr(hu, 'private_names', [])}
            for stmt in hu.body:
                if not isinstance(stmt, HirDeclaration):
                    continue
                # A declaration in a conditional branch THIS FILE'S BUILD does
                # not compile is not one of the module's variables: it would
                # register a symbol for a program that is not being built, and
                # its ``init_value`` is the branch's, not the build's.
                # ``json_kinds`` declares ``IK`` in every branch of its chain
                # and the first (``int8``) used to win over the build's own
                # (``int32``).  See src/hir/branch_scope.py.
                if not branch_scope.is_compiled(stmt):
                    continue
                for sym in stmt.variables:
                    vname = sym.name.lower()
                    if vname:
                        # The scoped symbol table is the semantic authority for
                        # a declaration's facts, and it can be AHEAD of the
                        # declaration node: ``CHARACTER(LEN=*),PARAMETER`` takes
                        # its length from its own value (F2018 7.4.4.2), which
                        # only the CHARACTER-length pass resolves — the
                        # declaration node's symbol is still untyped here while
                        # the module-scope table symbol is not.  Reading the
                        # declaration alone dropped such a PARAMETER from the
                        # module's export set and from the global scope
                        # altogether, so every using unit resolved it to
                        # nothing (H007) and, worse, a bare ``USE`` missed it in
                        # ``module_use_map`` and the implicit resolver minted a
                        # same-named local that shadowed the constant.
                        #
                        # The table wins whenever it has a TYPE, not only when
                        # the node has none: the node's symbol is the AST
                        # bridge's own and the ATTRIBUTES are stamped onto the
                        # table's by SymbolCollectorPass (``_apply_decl_
                        # attributes``), so a fact like ALLOCATABLE lives only
                        # there.  Reading the node whenever it happened to be
                        # typed made ``class(t), allocatable :: object`` a
                        # module variable with ``is_allocatable`` FALSE in the
                        # global scope — so its scalar-descriptor wrap was
                        # skipped and every member reference through it was
                        # spelled as a value lookup ("'struct decay_t' has no
                        # member named 'obs1_int'", measured:
                        # gap_dg_proc_ptr_comp_45).
                        _tbl = ctx.global_symbols.lookup_in_unit(
                            mname, vname, hu.file_id or "")
                        if _tbl is not None and _tbl.cpp_type is not None:
                            sym = _tbl
                        self._record_module_var(
                            sym, stmt, visibility, info_list, ctx,
                            default_private, explicit_public, explicit_private)
            if visibility:
                module_visibility[mname] = visibility
            if info_list:
                module_vars[mname] = info_list
                # Register the module name so unit names don't collide.
                if mname not in ctx.global_symbols:
                    from src.hir.nodes import HirSymbol
                    ctx.global_symbols[mname] = HirSymbol(
                        name=mname, cpp_name=mname)
        return module_vars, module_visibility

    def _record_module_var(self, sym: HirSymbol, stmt: HirDeclaration,
                           visibility: Dict[str, str], info_list: List[Dict],
                           ctx: PassContext, default_private: bool,
                           explicit_public: Set[str],
                           explicit_private: Set[str]) -> None:
        """Record one module variable's visibility/type/param/init."""
        vname = sym.name.lower()
        # PRIVATE/PUBLIC attr-spec on the DECLARATION (F2018 R802) — read from
        # the raw attributes when the symbol does not carry the flag.  Both
        # halves are needed: the native-module derivation path never runs
        # SymbolCollectorPass (which is what stamps ``is_private`` /
        # ``is_public`` onto a symbol), so a declaration's own attr-spec is the
        # only authority there.  Honouring PRIVATE but not PUBLIC made every
        # ``integer,parameter,public`` declaration of a bare-``private`` module
        # invisible to USE association.
        visibility[vname] = var_visibility(
            vname,
            bool(getattr(sym, 'is_private', False))
            or "PRIVATE" in [a.upper() for a in stmt.attributes],
            bool(getattr(sym, 'is_public', False))
            or "PUBLIC" in [a.upper() for a in stmt.attributes],
            default_private, explicit_public, explicit_private)
        gs = ctx.global_symbols
        gs_sym = gs.lookup_global(vname)
        cpp_type = None
        # The module's own declaration is the semantic authority for a module
        # variable's type.  A same-named symbol in the global scope may be a
        # COMMON member of a *different* program unit (e.g. a BLOCK DATA's
        # ``INTEGER ME`` vs ``real(8), allocatable :: me(:,:)``) — its scalar
        # type must not pollute this module variable (gap_common_var_pollutes_
        # module_array).  Only a non-COMMON global symbol (a previously
        # registered module variable / EXTERNAL / procedure) may contribute.
        if gs_sym and gs_sym.cpp_type and not gs_sym.is_common:
            cpp_type = gs_sym.cpp_type
        elif sym.cpp_type:
            cpp_type = sym.cpp_type
        if cpp_type is None:
            # A module-level PROCEDURE pointer (``procedure(intf), pointer ::
            # p => null()``) has no Fortran VALUE type, but it IS a module
            # entity: it owns storage (a code pointer) and USE association
            # must import it, exactly like any other module variable.  Its
            # storage type is the one the ABI gives a code address
            # (``procedure_designator_cpp_type``), the same authority the
            # procedure-pointer COMPONENT mapping and the semantic typing
            # read.  Dropped here, the name existed only in the module's own
            # scope: every using unit's reference resolved to nothing (H007).
            if not (getattr(sym, 'is_proc_pointer', False)
                    or stmt.var_type.upper() == "PROCEDURE"):
                return
            from src.type_mapping import procedure_designator_cpp_type
            cpp_type = procedure_designator_cpp_type()
            # The declaration's own symbol is what is registered (and copied
            # into every using unit's scope), so the role and the storage type
            # are recorded on it — the same two facts the semantic typing and
            # the ABI read for a code address.
            sym.cpp_type = cpp_type
            sym.is_proc_pointer = True
            # The INTERFACE the declaration names is the only statement of
            # what the stored address's procedure looks like — its dummies
            # and, for a function, its result type/rank.  A call through a
            # module-level procedure pointer reads it from here exactly as a
            # local one does (SymbolCollectorPass records the same field for
            # a local declaration); without it the call had no result type
            # at all and an array-valued interface was called as a scalar
            # (measured: gap_dg_proc_ptr_22's module-level ``pp2``).
            if not getattr(sym, 'proc_interface', ''):
                for _attr in (getattr(stmt, 'attributes', None) or []):
                    _a = str(_attr).strip()
                    if _a.upper().startswith("PROCEDURE(") and _a.endswith(")"):
                        sym.proc_interface = _a[len("PROCEDURE("):-1].strip().lower()
                        break
        # Deferred-shape (``:`` bounds) module variables are ALLOCATABLE/POINTER
        # arrays: the native-Fortran linker symbol is a descriptor, not flat
        # storage.  Mark that shape on the recorded cpp_type — decl_resolution
        # sets it later on global_symbols, but this pass snapshots the type
        # first, and lowering/emitter read it from ``module_vars`` /
        # ``external_module_use`` (gap_common_var_pollutes_module_array).
        # A scalar cpp_type (e.g. a derived type) with deferred-shape
        # dimensions — ``type(t), allocatable :: me(:)`` — is wrapped into
        # the array form here the same way decl_resolution wraps
        # global_symbols later (gap_allocatable_type_member).
        if (any(getattr(d, 'dim_expr', '') == ':' for d in sym.dimensions)
                and (not isinstance(cpp_type, CppArrayType)
                     or not cpp_type.is_assumed_shape)):
            if isinstance(cpp_type, CppArrayType):
                cpp_type = CppArrayType(
                    element_type=cpp_type.element_type,
                    extents=list(cpp_type.extents),
                    lower_bounds=list(cpp_type.lower_bounds),
                    is_c_array=cpp_type.is_c_array,
                    is_assumed_size=cpp_type.is_assumed_size,
                    is_assumed_shape=True,
                    view_base=cpp_type.view_base)
            else:
                cpp_type = CppArrayType(
                    element_type=cpp_type,
                    extents=["0"] * len(sym.dimensions),
                    lower_bounds=["1"] * len(sym.dimensions),
                    is_assumed_shape=True)
        is_param = sym.is_parameter or "PARAMETER" in stmt.attributes
        info_list.append({
            "name": vname,
            "cpp_type": cpp_type,
            "is_parameter": is_param,
            "init_value": sym.init_value,
        })
        # Module variables are cross-unit → global scope.
        if gs_sym is None:
            if is_param:
                sym.is_parameter = True
            gs.declare_global(vname, sym)
        elif is_param and not gs_sym.is_parameter:
            gs_sym.is_parameter = True

    @staticmethod
    def _build_module_proc_map(h_units: List[HirUnit]) -> Dict[str, str]:
        """Build the procedure → declaring module-scope map.

        The owner of a module procedure is the scope that DECLARED it, which
        is not always the unit that contains its body: a SUBMODULE may
        implement a procedure whose interface body sits in an ancestor scope
        (F2018 15.4.3.2 / 15.6.2.5), and the compiler mangles such a procedure
        with the DECLARING scope's name (measured with ``nm``: interface in
        module ``a``, body in ``submodule(a) a_b`` → ``__a_MOD_b``).  The
        parser records that scope on the procedure itself
        (``HirUnit.module_scope``), so this map reads it rather than assuming
        the container.

        SUBMODULE units participate: their CONTAINS children are module
        procedures with linker symbols of their own, exactly as a module's
        are.
        """
        module_proc_map: Dict[str, str] = {}
        for hu in h_units:
            if not hu.is_module_scope:
                continue
            mname = hu.name.lower()
            for child in hu.contains:
                owner = child.module_scope or mname
                for name in ModuleUsePass._module_symbol_names(child):
                    module_proc_map[name] = owner
        return module_proc_map

    @staticmethod
    def _module_symbol_names(child: HirUnit) -> Set[str]:
        """Every name a module's CONTAINS child publishes at a module symbol.

        A procedure of a module is reached at ``F2C_ABI_MODULE(mod, name)``,
        and so is each of its ENTRY points: the definition side emits an ENTRY
        as a function of the SAME module (``entry_hir``), so a reference to
        the entry name must be mangled with that module — otherwise it is
        emitted as the bare ``F2C_ABI_PROC(name)``, a symbol nothing defines
        ('n2' was not declared in this scope).  Both maps below are built from
        this one traversal, so a name cannot be a module member in one and
        missing from the other; ``entry_names_of`` is the shared ENTRY
        authority (AGENTS.md rule 8).
        """
        from src.hir.entries import entry_names_of
        names: Set[str] = set()
        if child.name:
            names.add(child.name.lower())
        names.update(entry_names_of(child))
        return names

    @staticmethod
    def _build_module_proc_members(h_units: List[HirUnit]) -> Dict[str, Set[str]]:
        """Build module → set of its CONTAINS procedure names.

        The non-flattening companion of ``_build_module_proc_map``: two modules
        may each declare a procedure of the same name, and the flat map keeps
        only one of them.  This keeps both, so a caller can be answered about
        its OWN module.  ENTRY points are included for the same reason they
        are in the flat map (``_module_symbol_names``).
        """
        members: Dict[str, Set[str]] = {}
        for hu in h_units:
            if not hu.is_module_scope:
                continue
            names: Set[str] = set()
            for child in hu.contains:
                names |= ModuleUsePass._module_symbol_names(child)
            if names:
                members[hu.name.lower()] = names
        return members

    @staticmethod
    def _finalize_proc_imports(
            h_units: List[HirUnit],
            proc_import_sets: Dict[Tuple[str, str], Dict[str, Set[str]]],
            module_rename_map: Dict[Tuple[str, str], Dict[str, str]],
            module_use_map: Dict[Tuple[str, str], List[str]],
            symbols: Any) -> Dict[Tuple[str, str], Dict[str, str]]:
        """Resolve each unit's USE-associated procedure names to one module.

        A spelling that exactly one used module exports is recorded with that
        module as its owner; a spelling two used modules both export is an
        AMBIGUOUS reference (F2018 11.2.2, illegal without a rename), so it is
        left out and the historical flat map keeps answering for it.

        The result is then extended down every host chain, exactly as
        ``_propagate_host_renames`` extends the alias half: host association
        makes the host's use-associated names visible throughout its CONTAINS
        tree, and a child that binds the spelling itself (its own USE, its own
        rename, or a local declaration) hides the host's binding.
        """
        resolved: Dict[Tuple[str, str], Dict[str, str]] = {}
        for key, names in proc_import_sets.items():
            own: Dict[str, str] = {}
            for spelling, modules in names.items():
                if len(modules) == 1:
                    own[spelling] = next(iter(modules))
            if own:
                resolved[key] = own

        def _binds_itself(key: Tuple[str, str], spelling: str,
                          own_names: Dict[str, Set[str]]) -> bool:
            if spelling in own_names:
                return True                     # the child's own USE
            if spelling in (module_rename_map.get(key) or {}):
                return True                     # the child's own rename
            if spelling in (module_use_map.get(key) or ()):
                return True                     # the child's own plain import
            return symbols.lookup_in_unit(key[1], spelling, key[0]) is not None

        def _inherit(hu: HirUnit, inherited: Dict[str, str]) -> None:
            key = (hu.file_id, (hu.name or "").lower())
            own_names = proc_import_sets.get(key) or {}
            own = resolved.get(key) or {}
            visible = {k: v for k, v in inherited.items()
                       if not _binds_itself(key, k, own_names)}
            if visible:
                merged = dict(visible)
                merged.update(own)
                resolved[key] = merged
            else:
                merged = own
            for child in getattr(hu, 'contains', []):
                _inherit(child, merged)

        for hu in h_units:
            _inherit(hu, {})
        return resolved

    def _scan_hir_use(self, hu: HirUnit,
                       module_use_map: Dict[Tuple[str, str], List[str]],
                       module_rename_map: Dict[Tuple[str, str], Dict[str, str]],
                       module_vars: Dict[str, List[Dict]],
                       module_visibility: Optional[Dict[str, Dict[str, str]]] = None,
                       external_module_vars: Optional[Dict[str, Dict[str, Any]]] = None,
                       external_module_use: Optional[Dict[Tuple[str, str], Dict[str, Dict]]] = None,
                       converted_modules: Optional[Set[str]] = None,
                       module_file_map: Optional[Dict[str, str]] = None,
                       converted_exports: Optional[Dict[str, Dict[str, Dict]]] = None,
                       rename_owner: Optional[Dict[Tuple[str, str], str]] = None,
                       flags: Optional[TypeMappingFlags] = None,
                       proc_import_sets: Optional[Dict[Tuple[str, str],
                                                         Dict[str, Set[str]]]] = None,
                       external_module_procs: Optional[Dict[str, str]] = None,
                       proc_import_members: Optional[Dict[str, Set[str]]] = None,
                       import_owner: Optional[Dict[Tuple[str, str],
                                                   Dict[str, Optional[Tuple[str, str]]]]] = None
                       ) -> None:
        """Recursively scan a HIR unit (and its CONTAINS) for USE statements.

        PRIVATE module variables are never imported (Fortran visibility rules).
        """
        from src.hir.nodes import HirUseStmt
        fid = hu.file_id
        uname = hu.name.lower()
        key = (fid, uname)
        if import_owner is None:
            import_owner = {}

        if module_visibility is None:
            module_visibility = {}
        if external_module_vars is None:
            external_module_vars = {}
        if external_module_use is None:
            external_module_use = {}
        if converted_modules is None:
            converted_modules = set()
        if module_file_map is None:
            module_file_map = {}
        if proc_import_sets is None:
            proc_import_sets = {}
        if external_module_procs is None:
            external_module_procs = {}
        if proc_import_members is None:
            proc_import_members = {}

        for stmt in hu.body:
            if not isinstance(stmt, HirUseStmt):
                continue
            module_name = stmt.module_name
            # Standard intrinsic modules (USE, INTRINSIC :: IEEE_ARITHMETIC,
            # ISO_FORTRAN_ENV, ...) have no Fortran source to scan and no
            # native linker symbol to reference: their entities resolve
            # through the intrinsic tables (src/intrinsics.py) during
            # lowering.  Nothing to record here — in particular they must not
            # fall into the external-module warning path (module source is
            # intentionally absent, not missing).
            if module_name.upper() in INTRINSIC_MODULE_NAMES:
                # ...but its RENAMES are still aliases of this unit's names
                # (F2018 11.2.2 applies to every module, intrinsic or not).
                # ``use iso_c_binding, only: C_string_ptr => C_ptr`` makes
                # ``TYPE(C_string_ptr)`` the same entity as ``TYPE(C_PTR)``,
                # which the type mapping spells ``void*``; without the alias
                # the declaration named a struct nothing defines.  Only the
                # alias half is recorded — the module declares nothing this
                # pass imports.
                _intr_renames = {
                    (loc or "").lower(): (orig or "").lower()
                    for loc, orig in stmt.rename_pairs
                    if (loc or "").lower() != (orig or "").lower()}
                if _intr_renames:
                    key = (fid, uname)
                    module_rename_map.setdefault(key, {}).update(
                        _intr_renames)
                continue
            mod_vars = module_vars.get(module_name, [])
            visibility = module_visibility.get(module_name, {})
            # The USED module's ACCESSIBLE names are the authority for what a
            # USE imports — its own declarations plus everything it re-exports.
            # An ABSENT or EMPTY export set carries no information (the module
            # source was not found, or it exports nothing), so it is handed on
            # as ``None`` and the ONLY-list itself becomes the authority again:
            # ``USE unknown_mod, ONLY: x`` must still import ``x`` so lowering
            # emits an extern declaration instead of a bare reference
            # (test_gap_use_module_var_no_extern).  ``mod_vars`` (own
            # declarations only) is the last fallback.
            _mod_exports = ((converted_exports or {}).get(module_name)
                            or external_module_vars.get(module_name) or None)
            imported, rename_updates = self._use_imported_names(
                stmt, mod_vars, visibility, rename_owner, exports=_mod_exports)
            # The module's PROCEDURES this USE binds, under the spelling the
            # using unit writes.  Fortran resolves a use-associated name to
            # the module it came from; ``module_proc_map`` is flat, so with
            # several modules declaring one name it answered with whichever
            # won (gap_dg_entry_14: every call reached m4).
            if module_name in converted_modules:
                _member_names = (proc_import_members or {}).get(module_name, set())
            else:
                _member_names = {p for p, m in external_module_procs.items()
                                 if m == module_name}
            if _member_names:
                _unit = proc_import_sets.setdefault(key, {})
                for _orig in _member_names:
                    if not use_imports_name(stmt, _orig):
                        continue
                    _local = use_local_name(stmt, _orig).lower()
                    _unit.setdefault(_local, set()).add(module_name)
            if rename_updates:
                if key not in module_rename_map:
                    module_rename_map[key] = {}
                module_rename_map[key].update(rename_updates)

            if imported:
                if key not in module_use_map:
                    module_use_map[key] = []
                for vn in imported:
                    if vn not in module_use_map[key]:
                        module_use_map[key].append(vn)
                # WHICH module each imported spelling denotes, for a converted
                # module (its declaration is lowered in this run, so the
                # install step below can read it from the module's own scope).
                if module_name in converted_modules:
                    _owners = import_owner.setdefault(key, {})
                    for vn in imported:
                        _entry = (_mod_exports or {}).get(vn) or {}
                        _own = (_entry.get("owner") or module_name,
                                _entry.get("declared") or vn)
                        if vn in _owners and _owners[vn] != _own:
                            # Two used modules export this spelling: ambiguous
                            # (F2018 11.2.2 forbids it without a rename), so
                            # no owner is recorded and the flat answer stays.
                            _owners[vn] = None
                        else:
                            _owners.setdefault(vn, _own)

            # USE ... ONLY/rename of an external (unconverted) module: record
            # the imported variable's type + defining module so lowering can
            # emit a typed ``extern`` and mangle the reference.
            if module_name not in converted_modules:
                ext_vars = external_module_vars.get(module_name)
                if ext_vars:
                    self._record_external_module_imports(
                        key, stmt, module_name, ext_vars, external_module_use)
                elif stmt.rename_pairs:
                    # Type resolution failed: the extern declaration cannot be
                    # emitted, so the mangled reference would not link.  Surface
                    # it instead of silently leaving a bare reference behind.
                    self._dc.warning(
                        "W041",
                        f"USE of external module '{module_name}' imports "
                        f"variables whose types could not be resolved "
                        f"(module source not found or unparseable)")
            elif module_file_map.get(module_name) != hu.file_id:
                # USE of a module that IS converted, but lowered into a DIFFERENT
                # translation unit (cross-file).  Its variable's linker symbol is
                # the Fortran-mangled module symbol — provided either by the
                # module's own .cpp (full conversion) or by the native Fortran
                # object (mixed build, where the module's stem stays native).
                # Either way the reference must be mangled + extern-declared,
                # exactly like an external module; a bare identifier would fail
                # to link against the native-Fortran object.
                #
                # A PARAMETER constant is NOT module-mangled storage: Fortran
                # inlines it at every use site and emits no link-time symbol.
                # That holds whether the defining module is converted or stays
                # native — module PARAMETER semantics do not depend on the
                # conversion set.  So a cross-file PARAMETER must be inlined,
                # exactly like an external-module PARAMETER (the historical
                # file-scope-global path leaves the reference unresolved: a
                # pure-data module lowers to an empty .cpp that never defines
                # the symbol, and a native-Fortran module emits no symbol for a
                # PARAMETER).
                #
                # The exported set is the module's OWN declarations PLUS the
                # entities it re-exports via USE — use association is
                # transitive, so ``USE MOD_B, ONLY: METYPE`` resolves METYPE
                # even when MOD_B merely re-exports it from MOD_A.  Each entry
                # carries its owning module (the one that declares it), so the
                # mangled symbol / inlined literal never depends on how many
                # intermediate modules the USE chain passes through.
                ext_var_entries = {}
                for vname, info in (converted_exports or {}).get(
                        module_name, {}).items():
                    cpp_type = info.get("cpp_type")
                    if cpp_type is None or is_void_cpp_type(cpp_type):
                        continue
                    owner = info.get("owner", module_name)
                    if info.get("is_parameter"):
                        init_value = info.get("init_value")
                        # Converted declarations carry the HIR init
                        # expression; re-exports from external modules already
                        # carry the C++ literal string.
                        # ``init_str`` is Optional: the HIR renderer returns
                        # (None, "") for a non-literal initializer, which the
                        # guard below turns into a fall-through to the legacy
                        # path — the string branch can never yield None.
                        init_str: Optional[str]
                        if isinstance(init_value, str):
                            init_str, lit_type = \
                                init_value, info.get("lit_type", "")
                        else:
                            init_str, lit_type = self._hir_param_init_to_cpp(
                                init_value, target_cpp_type=cpp_type,
                                flags=flags)
                        if init_str is None:
                            # The constant fold could not state this record's
                            # value.  The export set already replaced the
                            # initializer with the NAME-FREE expression that
                            # states it (``_build_converted_module_exports`` →
                            # ``inline_named_constants``), so the consumer can
                            # inline that expression in its own scope and get
                            # the DEFINING module's value.  Dropping the record
                            # leaves the consumer's reference a bare undeclared
                            # identifier (gap_module_param_unfoldable_initializer).
                            if isinstance(cpp_type, CppArrayType):
                                continue  # a value LIST is the array path's
                            if not isinstance(init_value, HirExpr):
                                continue  # no expression to inline
                            ext_var_entries[vname] = {
                                "cpp_type": cpp_type,
                                "is_parameter": True,
                                "init_value": init_value,
                                "lit_type": "",
                                "owner": owner,
                                "declared": info.get("declared") or vname,
                            }
                            continue
                        # The inlined literal's kind is the DECLARATION's
                        # storage type (``cpp_type``), not the initializer
                        # literal's own kind.  The declaration is the semantic
                        # authority for the constant's storage; the literal
                        # kind only selects the C++ literal text, and REAL and
                        # DOUBLE render identically (``literal_to_cpp``), so
                        # no storage-kind correction is needed here.
                        ext_var_entries[vname] = {
                            "cpp_type": cpp_type,
                            "is_parameter": True,
                            "init_value": init_str,
                            "lit_type": lit_type,
                            "owner": owner,
                            # The DECLARING spelling — same contract as the
                            # non-PARAMETER entry below.
                            "declared": info.get("declared") or vname,
                        }
                    else:
                        ext_var_entries[vname] = {
                            "cpp_type": cpp_type,
                            "owner": owner,
                            # The DECLARING spelling: the entity's storage is
                            # named by the module that DECLARES it, not by the
                            # module this USE names.  ``vname`` is the export
                            # set's key, i.e. the name the used module makes it
                            # accessible by; when an intermediate module
                            # re-exported it through a renamed USE
                            # (``m2: use m1, only: w => v``) the two diverge
                            # and only ``declared`` names the storage
                            # (``F2C_ABI_MODULE(owner, declared)`` is emitted
                            # from this field — keying it by the accessible
                            # name named a symbol no TU defines).  Both fields
                            # travel in the record because the consumers need
                            # one or the other: ``_use_imported_names`` the
                            # accessible name, reference mangling the declared
                            # one.  ``_build_converted_module_exports`` —
                            # the transitive-export authority — stamps every
                            # entry with it, so this branch and the same-TU
                            # branch below (which always wrote it) agree.
                            "declared": info.get("declared") or vname,
                        }
                if ext_var_entries:
                    self._record_external_module_imports(
                        key, stmt, module_name, ext_var_entries, external_module_use)
            else:
                # USE of a module converted into the SAME translation unit
                # (module and using unit share one .cpp).  The PUBLIC
                # variable's DEFINITION is still the Fortran-mangled symbol
                # (F2C_ABI_MODULE(mod, var) — see LowerToCppIRPass.
                # _lower_module_body: PUBLIC is the module's ABI surface, the
                # converting tool cannot know future native-Fortran consumers,
                # so the visibility itself, not the observed C++ use set, is
                # the authority), so the reference must render the same
                # symbol — a bare identifier would be undeclared in this TU
                # (f90_module1: ``b`` defined as F2C_ABI_MODULE(header_mod,
                # b), referenced bare → compile error).  Record the import in
                # ``external_module_use`` exactly like the cross-file case so
                # every lowering consumer (expression, array, I/O) mangles the
                # reference; the extern-declaration half is skipped by
                # ``_build_external_module_var_globals`` because the
                # definition lives in the same TU.
                #
                # PARAMETER constants are NOT recorded: a same-file module
                # PARAMETER lifts to a file-scope static bare identifier
                # (``_build_param_globals``), so references keep the bare name
                # (addressable for by-reference ABI), unlike the cross-file
                # inline-literal path.
                ext_var_entries = {}
                for vname, info in (converted_exports or {}).get(
                        module_name, {}).items():
                    if info.get("is_parameter"):
                        continue
                    cpp_type = info.get("cpp_type")
                    if cpp_type is None or is_void_cpp_type(cpp_type):
                        continue
                    ext_var_entries[vname] = {
                        "cpp_type": cpp_type,
                        "owner": info.get("owner", module_name),
                        # The DECLARING spelling — the entity's storage is
                        # named by the module that declares it, even when this
                        # USE reaches it through a renamed re-export
                        # (``_record_external_module_imports``).
                        "declared": info.get("declared") or vname,
                    }
                if ext_var_entries:
                    self._record_external_module_imports(
                        key, stmt, module_name, ext_var_entries,
                        external_module_use)

        # Recurse into CONTAINS
        for child in getattr(hu, 'contains', []):
            self._scan_hir_use(child, module_use_map, module_rename_map,
                               module_vars, module_visibility,
                               external_module_vars, external_module_use,
                               converted_modules, module_file_map,
                               converted_exports, flags=flags,
                               proc_import_sets=proc_import_sets,
                               external_module_procs=external_module_procs,
                               proc_import_members=proc_import_members,
                               import_owner=import_owner)

    @staticmethod
    def _propagate_host_renames(h_units: List[HirUnit],
                                module_rename_map: Dict[Tuple[str, str],
                                                        Dict[str, str]],
                                module_use_map: Dict[Tuple[str, str],
                                                     List[str]],
                                symbols: Any) -> None:
        """Extend each unit's USE-rename map to every unit it HOSTS.

        A USE-rename alias binds a name in the scope of the unit whose USE
        statement spells it, and host association makes that unit's names
        visible throughout its CONTAINS tree — at every nesting level, not
        just one down (F2018 11.2.1 binds the name; 19.3.1 / 8.4.2 make it
        visible to the host's internal subprograms, and an internal
        subprogram's own children see it the same way).  The map is keyed by
        the unit that SPELLS the USE, so a contained subprogram's reference to
        the alias resolved nowhere: json-fortran's ``jf_test_2_mod`` carries
        ``use json_module, only: json_ck => json_CK`` while ``test_2``, its
        CONTAINS child, is the unit that references ``json_ck`` — H007 plus
        H008, no .cpp produced.

        This is the alias half of host association.  The name half is already
        modelled: an alias is not a symbol (``resolve_rename``,
        ``ExprTypeResolutionPass._symbol`` and the H007 gate all dereference
        this map before touching the symbol table), so the alias has to travel
        the same way a host's declarations do, or the two halves of one scope
        disagree.

        An inherited alias is visible in a child ONLY for a spelling the child
        does not bind ITSELF — the same shadow rule host association carries
        for ordinary names (F2018 19.3.1: an entity in the child's own scope
        hides a host-associated one of the same name).  "Binds itself" is read
        from the authorities, never guessed: the child's own USE renames, the
        child's own USE imports (``module_use_map`` — a plain ``only:`` entry
        binds the spelling just as a rename does), and the child's own scope in
        the scoped symbol table (a local declaration).  Without this the
        extension is a name-resolution PIN rather than a widening: a child's
        own ``integer :: json_ck`` was rewritten to the host's alias target
        (a ``constexpr`` — 'assignment of read-only variable', no C++ build),
        and a child's own plain ``use other, only: json_ck`` silently read the
        host's constant instead of its own — only the aliased spelling happened
        to be right, because only then did ``own`` overwrite it.

        Derived, not authoritative: every entry written here was already
        recorded by the host's own USE statement — it is re-keyed to a scope
        that legitimately sees it, never invented.  Consumers keep exactly one
        spelling of the lookup (``ctx.module_rename_map``), so no parallel
        alias table exists.
        """
        def _binds_itself(key: Tuple[str, str], spelling: str) -> bool:
            if spelling in (module_rename_map.get(key) or {}):
                return True                     # the child's own USE rename
            if spelling in (module_use_map.get(key) or ()):
                return True                     # the child's own USE import
            # The child's own declaration — the scoped symbol table's per-unit
            # scope, the same authority every lookup uses.
            return symbols.lookup_in_unit(key[1], spelling, key[0]) is not None

        def _inherit(hu: HirUnit, inherited: Dict[str, str]) -> None:
            key = (hu.file_id, (hu.name or "").lower())
            own = module_rename_map.get(key) or {}
            visible = {k: v for k, v in inherited.items()
                       if not _binds_itself(key, k)}
            if visible:
                merged = dict(visible)     # host aliases this scope now sees …
                merged.update(own)         # … the unit's own bindings win
                module_rename_map[key] = merged
            else:
                merged = own               # nothing to add — leave it as is
            for child in getattr(hu, 'contains', []):
                _inherit(child, merged)

        for hu in h_units:
            _inherit(hu, {})

    def _record_external_module_imports(self, key: Tuple[str, str],
                                        stmt: HirUseStmt, module_name: str,
                                        ext_vars: Dict[str, Any],
                                        external_module_use: Dict[Tuple[str, str], Dict[str, Dict]]
                                        ) -> None:
        """Record USE-imported variables whose symbol lives in another TU.

        Applies to (a) external (unconverted) modules and (b) converted modules
        that lower into a different translation unit than the using unit.  The
        ONLY-list / rename-pairs are the authoritative statement of what this
        unit imports; ``ext_vars`` maps original-name → C++ type (from the
        module's own declaration) or, for external modules, an info dict
        ``{cpp_type, is_parameter, init_value, lit_type}``.  Lowering uses this
        to emit ``extern T F2C_ABI_MODULE(...)`` and to reference the
        Fortran-mangled linker symbol; a PARAMETER constant is inlined at its
        use sites instead (no link symbol exists).
        """
        # Walk the module's export set through the SAME import predicate the
        # converted-module path uses (``use_visibility.use_imports_name``): an ONLY: list
        # imports the listed/renamed names, while a bare ``USE`` (no ONLY
        # clause) imports EVERY public entity — use association is transitive
        # (F2018 8.4.1.2), so ``rename_pairs`` alone (empty for a bare USE)
        # would drop every re-exported variable.  The rename mapping only
        # rewrites the local spelling where the USE renames; otherwise the
        # local name equals the original name.
        # ``use a, only: u => z, v => z`` binds TWO local spellings to ONE
        # module entity, so the rename mapping is one-to-MANY.  Reading only
        # the first pair (the loop used to ``break``) recorded ``u`` and
        # dropped ``v``, whose every use then emitted the bare Fortran name
        # with no declaration (measured: gap_dg_module_double_reuse's
        # ``if (v.ne.u)`` → ``if (z != u)``).  The rule lives in
        # ``use_local_names`` so this pass and the generic-interface walk
        # cannot answer it differently.
        for orig, entry in ext_vars.items():
            if entry is None or not use_imports_name(stmt, orig):
                continue
            locals_ = [loc.lower() for loc in use_local_names(stmt, orig)]
            if isinstance(entry, dict):
                cpp_type = entry.get("cpp_type")
                is_param = entry.get("is_parameter", False)
                init_value = entry.get("init_value")
                lit_type = entry.get("lit_type", "")
                # A re-exported variable's mangled linker symbol is keyed by
                # its OWNING module (the one that declares it), not by the
                # module this USE statement names.  ``_collect_external_module_vars``
                # stamps each resolved external variable with its owner.
                owner = entry.get("owner", module_name)
                # ...and by the name that owning module DECLARES it under.
                # ``orig`` is the export-set key, i.e. the accessible name the
                # used module makes it available by; when that module itself
                # reached it through a renamed USE the two differ, and only the
                # declaring spelling has storage (``F2C_ABI_MODULE(owner, name)``
                # is emitted from this field — keying it by the accessible name
                # named a symbol no translation unit defines).
                name = entry.get("declared") or orig
            else:
                cpp_type = entry
                is_param = False
                init_value = None
                lit_type = ""
                owner = module_name
                name = orig
            if cpp_type is None or is_void_cpp_type(cpp_type):
                continue
            for local in locals_:
                external_module_use.setdefault(key, {})[local] = {
                    "module": owner,
                    "name": name,
                    "cpp_type": cpp_type,
                    "is_parameter": is_param,
                    "init_value": init_value,
                    "lit_type": lit_type,
                }

    def _collect_external_module_vars(
            self, ctx: PassContext, converted_modules: Set[str]
    ) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, CppStructDef],
               Dict[str, str], Dict[str, Dict[str, Any]]]:
        """Resolve variables + derived-type structs for modules referenced via
        USE but not converted.

        The defining module stays native Fortran, so its members were never
        collected into ``ctx.module_vars`` / ``ctx.global_symbols``.  Its own
        declaration is the only authority for an imported variable's type, so
        read it from the module's source file.  Sources are located by
        searching, in decreasing order of specificity: (1) each converted
        unit's own directory tree recursively, so a module defined in the same
        directory or a subdirectory of the converted unit is found; and, if a
        referenced module is still unresolved, (2) the parent directory tree of
        each converted unit, so a module defined in a SIBLING directory (same
        parent, different child) is found.  Missing modules degrade to no type
        info (the historical behavior) rather than failing the pass.

        Returns ``(module_vars, structs, module_procs, proc_sigs)`` where
        ``module_vars`` maps module → {var → info}, ``structs`` maps lowercase
        derived-type name → ``CppStructDef`` for every derived type
        transitively visible from an external module (so a using unit can
        re-emit the ``struct`` body its ``extern`` declaration references),
        ``module_procs`` maps each PUBLIC module procedure (own or
        re-exported) → its owning module (so a converted caller can mangle the
        call to the native-Fortran ``F2C_ABI_MODULE(owner, proc)`` linker
        symbol), and ``proc_sigs`` maps the same names → ``{params,
        return_type}`` — the signature half a converted caller needs from the
        callee authority for exactly the same reason.
        """
        converted_paths = {hu.source_file for hu in ctx.hir_units if hu.source_file}
        used_modules: Set[str] = set()

        def _collect(unit: HirUnit) -> None:
            for stmt in getattr(unit, 'body', []):
                if isinstance(stmt, HirUseStmt) and stmt.module_name:
                    used_modules.add(stmt.module_name)
            for child in getattr(unit, 'contains', []):
                _collect(child)

        for hu in ctx.hir_units:
            _collect(hu)

        external_names = {m for m in used_modules if m not in converted_modules}
        if not external_names:
            return {}, {}, {}, {}

        unit_dirs = {os.path.dirname(hu.source_file)
                     for hu in ctx.hir_units if hu.source_file}

        # ── Index every module name → its source file (tier 1 + tier 2) ──
        # Transitive USE resolution must be able to find the OWNING module of
        # a re-exported variable (a_mod does ``use b_mod, only: x`` and a
        # using unit does ``use a_mod, only: x`` → the owner is b_mod).  Walk
        # the same two tiers as the historical search, but record a full
        # module→path map instead of stopping at the first external name hit.
        # ── Two-phase native-module index (tier 1, then tier 2) ──
        # Every native module is derived through Path A in ONE shared context,
        # so a selector whose value is declared in another file still resolves
        # (see _build_native_module_index).  This replaces a per-file scan that
        # could not see across files — the D1 divergence.
        #
        # Phase 1 runs per TIER, sharing one parse cache and one name→file map
        # (the historical search order, first-wins: the converted units' own
        # trees, then their parents for a module in a SIBLING directory).
        # Phase 2 runs ONCE over the union — deriving per tier would build the
        # same shared context twice.  It lowers only the closure of the
        # referenced modules, never every indexed file: the index spans
        # sibling directories, and lowering unrelated modules into one shared
        # context lets their like-named variables collide in Path A's global
        # scope (see _closure_sources).
        parsed: Dict[str, list] = {}
        module_sources: Dict[str, str] = {}
        for _roots in (unit_dirs, {os.path.dirname(d) for d in unit_dirs}):
            self._index_native_sources(_roots, converted_paths, parsed,
                                       module_sources)
        native: Dict[str, Dict[str, Any]] = self._build_indexed(
            ctx, parsed, module_sources, external_names)

        def _scan_cached(path: str, _ctx: PassContext,
                         warn: bool = False) -> Dict[str, Dict[str, Any]]:
            # The closure is lowered up front; anything outside it is resolved
            # on demand, one file at a time (a USE may name a module the
            # closure walk did not reach).  That path cannot see another
            # file's selectors, which is why the closure exists — but it is
            # also the ONLY correct way to derive a file that shares no
            # symbols with the converted units' closure.
            if path not in native:
                native[path] = self._scan_module_file(path, _ctx, warn)
            return native[path]

        # ── Recursively resolve each external module's exports ──
        # A module's exported-variable set is its OWN declarations PLUS every
        # variable it re-exports via USE.  Each resolved variable carries its
        # ``owner`` (the module that actually DECLARES it), so the mangled
        # linker symbol is always ``F2C_ABI_MODULE(owner, name)`` regardless of
        # how many intermediate modules the USE chain passes through.  The
        # struct set follows the same transitive rule (a module re-exports the
        # derived types its USE'd modules define) so a using unit can obtain a
        # struct body defined in an arbitrary transitively-USEd module.
        result: Dict[str, Dict[str, Any]] = {}
        all_structs: Dict[str, CppStructDef] = {}
        all_procs: Dict[str, str] = {}
        all_proc_sigs: Dict[str, Dict[str, Any]] = {}
        memo: Dict[str, tuple] = {}

        def _resolve(mname: str, stack: frozenset) -> tuple:
            if mname in memo:
                return memo[mname]
            if mname in stack:
                memo[mname] = ({}, {}, {}, {})
                return ({}, {}, {}, {})
            path = module_sources.get(mname)
            if not path:
                memo[mname] = ({}, {}, {}, {})
                return ({}, {}, {}, {})
            mod_info = _scan_cached(path, ctx, warn=True).get(mname, {})
            # An external module's struct body is only ever used to reference
            # a type the NATIVE Fortran compiler defines, so its layout must
            # mirror the Fortran ABI regardless of session mode — mixed_build
            # is the layout rule, not the conversion mode.
            flags = TypeMappingFlags(int_width=ctx.int_width,
                                     real_width=ctx.real_width,
                                     compiler=ctx.fortran_compiler,
                                     mixed_build=True)
            exports: Dict[str, Any] = {}
            structs: Dict[str, CppStructDef] = {}
            procs: Dict[str, str] = {}
            proc_sigs: Dict[str, Dict[str, Any]] = {}
            for sname, sdef in (mod_info.get("structs") or {}).items():
                structs[sname] = sdef
            # Own declarations first, then re-exports, THEN the PRIVATE
            # filter: a PUBLIC variable's CHARACTER length may reference a
            # PRIVATE named constant, and ``_resolve_char_lengths`` needs
            # the full set to resolve it.
            for var, info in (mod_info.get("vars") or {}).items():
                info = dict(info)
                info["owner"] = mname
                exports[var] = info
            # Own module procedures first (already PRIVATE-filtered by the
            # single-file scanner); re-exported procedures from USE'd modules
            # carry their OWNING module, never the intermediate one.
            for pname in mod_info.get("procs") or []:
                procs.setdefault(pname, mname)
                _sig = (mod_info.get("proc_sigs") or {}).get(pname)
                if _sig is not None:
                    proc_sigs.setdefault(pname, _sig)
            stack = stack | {mname}
            for use in mod_info.get("uses") or []:
                target = (getattr(use, 'module_name', '') or '').lower()
                if not target:
                    continue
                t_exports, t_structs, t_procs, t_sigs = _resolve(target, stack)
                # A derived type travels through USE association with the
                # procedures it BINDS: ``use facade, only: t`` makes ``o%b``
                # legal even though the procedure ``b`` is never named in any
                # only-list, because the binding is the type's own access path
                # (F2018 12.5.1 — the same rule the module-level visibility
                # filter below honors for the mangling table).  So a struct's
                # body is propagated unconditionally here, and the procedures
                # its bindings reach must travel WITH it: a facade that
                # re-exports only the type name (json-fortran's
                # ``use json_value_module`` in json_module.F90) otherwise
                # reaches the type-resolution pass with the body but without
                # the callee signatures — ``select_generic_target`` cannot
                # place the reference and ``_binding_result_type`` cannot type
                # it, leaving ``cpp_type=None`` -> H008.
                #
                # The walk is gated on the USE actually importing the TYPE
                # (``use_visibility.use_imports_name``), not on the target module's whole
                # procedure set: the names to travel are the bindings of the
                # types this USE brings in — ``binding_target_names`` is that
                # authority — never every procedure of the module the facade
                # happens to sit over.  Each name is still read only as far as
                # the target's own export set carries it, so a binding whose
                # procedure the target did not export is not propagated.
                for sname, sdef in t_structs.items():
                    structs.setdefault(sname, sdef)
                    if not use_imports_name(use, sname):
                        continue
                    for bn in binding_target_names(sdef):
                        if bn in t_procs:
                            procs.setdefault(bn, t_procs[bn])
                        if bn in t_sigs:
                            proc_sigs.setdefault(bn, t_sigs[bn])
                for var, info in t_exports.items():
                    if use_imports_name(use, var):
                        # ``info`` already carries the owner resolved at the
                        # target — never overwrite it with this intermediate
                        # module's name.
                        exports.setdefault(var, info)
                for pname, owner in t_procs.items():
                    if use_imports_name(use, pname):
                        procs.setdefault(pname, owner)
                for pname, _sig in t_sigs.items():
                    if use_imports_name(use, pname):
                        proc_sigs.setdefault(pname, _sig)
            self._resolve_char_lengths(exports)
            # A MODULE-SCOPE declaration may carry a USE-imported kind
            # selector (REAL(dp)); resolve it against the assembled export
            # set exactly as the members below are.  Ordering matters: the
            # selector's own value must be resolvable first, and
            # ``_resolve_char_lengths`` above may have just supplied it.
            self._resolve_module_var_kinds(exports, flags)
            # NOTE: a derived-type member whose kind selector or CHARACTER
            # length is imported via USE is resolved by the SHARED-CONTEXT
            # derivation now, not here.  `71a3d110` ("one derivation for
            # native modules — drop the second scanner") removed the
            # hand-written AST scanner that fed the
            # ``struct_kinds``/``struct_char_lens`` tables, because the
            # shared context resolves those facts itself (its commit message
            # names exactly the three cross-file cases it adds: the D1 kind
            # selector, a LEN() inquiry against another module's CHARACTER,
            # and INTEGER(LONG)).  The two consumers were left behind and are
            # removed here — their inputs had no producer, so their bodies
            # never executed.
            # Only PUBLIC entities belong to the module's export set — a
            # PRIVATE variable is inaccessible to USE association (F2018
            # 8.4.1.2), so it must never be imported by a bare ``USE`` and
            # shadow a same-named local in the using unit
            # (gap_bare_use_imports_private_var).
            visibility = mod_info.get("visibility") or {}
            exports = {var: info for var, info in exports.items()
                       if visibility.get(var, "public") != "private"}
            memo[mname] = (exports, structs, procs, proc_sigs)
            return (exports, structs, procs, proc_sigs)

        for mname in external_names:
            exports, structs, procs, proc_sigs = _resolve(mname, frozenset())
            result[mname] = exports
            for sname, sdef in structs.items():
                all_structs.setdefault(sname, sdef)
            all_procs.update(procs)
            all_proc_sigs.update(proc_sigs)
        return result, all_structs, all_procs, all_proc_sigs

    @staticmethod
    def _resolve_char_lengths(exports: Dict[str, Any]) -> None:
        """Rewrite ``cpp_type`` of variables whose CHARACTER length is a symbol.

        A native module may declare ``CHARACTER(LEN(x)) :: s`` where ``x`` is
        another variable of the transitive export set (often imported via USE
        from another external module).  The single-file scanner
        (``_scan_module_file``) maps such a declaration to a default
        ``CppStringType`` because it cannot see ``x``; here the full export
        set is assembled, so the length symbol resolves the same way
        ``CharLenResolutionPass`` resolves converted-module declarations:
        a ``LEN(sym)`` inquiry yields *sym*'s CHARACTER length, a bare *sym*
        yields *sym*'s value (an integer named constant), and a specification
        expression (e.g. ``CHARACTER(7*BYTE)``) is folded over those values.
        The resolved declaration may be a CHARACTER array
        (``CHARACTER(LEN(x)) :: a(n,m)``) — its element type carries the
        length and the array shape is preserved (mirrors
        ``CharLenResolutionPass._retype_symbol``).  Iterate because length
        symbols may themselves depend on unresolved lengths.
        """
        changed = True
        while changed:
            changed = False
            for info in exports.values():
                cur_len = ModuleUsePass._char_len(info.get("cpp_type"))
                if cur_len is None:
                    continue  # not a CHARACTER declaration (scalar or array)
                if info.get("length_expr") is not None:
                    new_len = ModuleUsePass._eval_export_len_expr(
                        info["length_expr"], exports)
                    if not new_len or new_len < 1:
                        continue
                    if new_len == cur_len:
                        # Length agrees — clear the marker to stop re-checking.
                        info["length_expr"] = None
                        continue
                    info["cpp_type"] = ModuleUsePass._with_char_len(
                        info["cpp_type"], new_len)
                    info["length_expr"] = None  # resolved — clear the marker
                    changed = True
                    continue
                ln = (info.get("length_name") or "")
                if not ln:
                    continue
                target = exports.get(ln)
                if target is None:
                    continue
                new_len = None
                if info.get("length_inquiry"):
                    new_len = ModuleUsePass._char_len(target.get("cpp_type"))
                else:
                    init = target.get("init_value")
                    try:
                        new_len = int(init) if init is not None else None
                    except (ValueError, TypeError):
                        new_len = None
                if not new_len or new_len < 1:
                    continue
                if new_len == cur_len:
                    # Length agrees — clear the marker to stop re-checking.
                    info["length_name"] = ""
                    continue
                info["cpp_type"] = ModuleUsePass._with_char_len(
                    info["cpp_type"], new_len)
                info["length_name"] = ""  # resolved — clear the marker
                changed = True

    @staticmethod
    def _wrap_ast_dims(element_type: CppType, dims: List[Any]) -> "CppArrayType":
        """Wrap a scalar element type in a CppArrayType from raw AST dims.

        The AST spells each dimension as a one-element list: ``[[3]]`` for
        ``a(3)``, ``[[':']]`` for ``a(:)``, ``[[2], [3]]`` for ``a(2,3)``.
        A symbolic or deferred extent is carried through as an expression
        string, matching the shape ``CppArrayType`` already uses elsewhere —
        this adapter only lifts the AST spelling into that form, it does not
        invent layout rules.
        """
        from src.cpp_ir.cpp_types import CppArrayType

        extents: List[str] = []
        lower_bounds: List[str] = []
        is_assumed_size = False
        for d in dims:
            inner = d[0] if isinstance(d, (list, tuple)) and len(d) == 1 else d
            if isinstance(inner, (list, tuple)):
                # Explicit bounds ``lo:hi`` (or ``lo:`` when hi is absent).
                lo = str(inner[0]) if inner and inner[0] is not None else "1"
                hi = str(inner[1]) if len(inner) > 1 and inner[1] is not None \
                    else ""
                lower_bounds.append(lo)
                if not hi:
                    is_assumed_size = True
                    extents.append("0")
                else:
                    extents.append(hi)
                continue
            text = str(inner).strip()
            lower_bounds.append("1")
            if text in (":", "*"):
                is_assumed_size = True
                extents.append("0")
            else:
                extents.append(text)
        return CppArrayType(element_type=element_type, extents=extents,
                            lower_bounds=lower_bounds,
                            is_assumed_size=is_assumed_size)

    def _resolve_module_var_kinds(self, exports: Dict[str, Any],
                                  flags: TypeMappingFlags) -> None:
        """Rewrite ``cpp_type`` of MODULE-SCOPE variables whose kind selector
        is a symbol.

        A native module may declare ``REAL(dp) :: x`` where ``dp`` is a
        PARAMETER imported via USE from another module.  The single-file
        scanner (``_scan_module_file``) cannot see ``dp``, so it maps the
        declaration with the default width; here the full export set is
        assembled, so the selector resolves to the target PARAMETER's
        ``init_value`` — the same shape as ``_resolve_char_lengths`` for
        CHARACTER lengths (the native-module analogue of
        ``KindResolutionPass``).

        A derived-type MEMBER with such a selector is NOT resolved here: the
        shared-context derivation owns that (see the note at the call site in
        ``_collect_external_module_vars``).

        Without this, a module-scope declaration kept the default width while
        a member was resolved correctly — the divergence
        ``gap_native_module_scope_kind`` pins, which is invisible in exactly
        the configurations where the default happens to match the selector.
        """
        # Iterate: a selector may itself be defined in terms of another.
        changed = True
        while changed:
            changed = False
            for info in exports.values():
                kname = info.get("kind_name") or ""
                if not kname:
                    continue
                target = exports.get(kname)
                if target is None:
                    continue          # not visible here — leave unresolved
                init = target.get("init_value")
                try:
                    kind = int(init) if init is not None else None
                except (ValueError, TypeError):
                    kind = None
                if not kind:
                    continue
                var_type = info.get("_var_type") or ""
                if not var_type:
                    continue
                try:
                    new_type = fortran_to_cpp_type(
                        FortranType.from_decl(
                            var_type, kind, info.get("_length", 0),
                            info.get("_dims") or [],
                            deferred=bool(info.get("_deferred", False))),
                        flags)
                except Exception as e:
                    # The declaration keeps its default width.  Report it: a
                    # silently-skipped kind selector is the "wrong width, no
                    # diagnostic" class this pass family has been fixing, and
                    # the surrounding loop cannot tell "nothing to resolve"
                    # from "resolution failed" (audit 19-6; bandit B112).
                    self._dc.warning(
                        "W050",
                        f"could not resolve the kind selector of module "
                        f"variable '{info.get('_var_type', '')}' — it keeps "
                        f"the default width ({e})")
                    continue
                if new_type is None:
                    continue
                info["cpp_type"] = new_type
                info["kind_name"] = ""   # resolved — clear the marker
                changed = True

    @staticmethod
    def _char_len(cpp_type: Optional[CppType]) -> Optional[int]:
        """CHARACTER length of a scalar or array Cpp type; None if not CHARACTER.

        An array of CHARACTER carries its element length on the element type —
        the same authority ``CharLenResolutionPass._length_from_info`` reads
        for a ``LEN()`` inquiry, so a character array and a character scalar
        resolve identically.
        """
        if isinstance(cpp_type, CppStringType):
            return cpp_type.length
        if isinstance(cpp_type, CppArrayType) \
                and isinstance(cpp_type.element_type, CppStringType):
            return cpp_type.element_type.length
        return None

    @staticmethod
    def _with_char_len(cpp_type: Optional[CppType], new_len: int) -> CppType:
        """Rewrite a CHARACTER scalar/array type to the given element length.

        Preserves the array shape, replacing only the element type — mirrors
        ``CharLenResolutionPass._retype_symbol`` so the native-module export
        set and converted declarations lower byte-identically.
        """
        # The CHARACTER KIND type parameter is not what this rewrite is
        # about, so it is carried over — see CharLenResolutionPass's mirror.
        new_scalar = CppStringType(
            length=new_len, char_kind=char_kind_of(cpp_type))
        if isinstance(cpp_type, CppArrayType):
            return CppArrayType(
                element_type=new_scalar,
                extents=list(cpp_type.extents),
                lower_bounds=list(cpp_type.lower_bounds),
                is_c_array=cpp_type.is_c_array,
                is_assumed_size=cpp_type.is_assumed_size,
                is_assumed_shape=cpp_type.is_assumed_shape,
                is_assumed_rank=cpp_type.is_assumed_rank,
                view_base=cpp_type.view_base,
            )
        return new_scalar

    @staticmethod
    def _eval_export_len_expr(expr: Any, exports: Dict[str, Any]) -> Optional[int]:
        """Evaluate a native-module length specification expression.

        Mirrors ``CharLenResolutionPass`` for the native-module export set:
        the expression is a parser AST tree over literal constants and named
        constants; each name resolves to the export set's ``init_value`` (an
        integer PARAMETER) — the same authority the single-symbol
        ``length_name`` path reads.  Returns ``None`` when any name is not a
        resolvable constant.
        """
        from src.ast_nodes import Literal, Identifier, UnaryOp, BinaryOp
        if isinstance(expr, Literal):
            if expr.lit_type == "INTEGER":
                try:
                    return int(expr.value)
                except (ValueError, TypeError):
                    return None
            return None
        if isinstance(expr, Identifier):
            target = exports.get(expr.name.lower())
            if target is None:
                return None
            init = target.get("init_value")
            try:
                return int(init) if init is not None else None
            except (ValueError, TypeError):
                return None
        if isinstance(expr, UnaryOp):
            operand = ModuleUsePass._eval_export_len_expr(
                expr.operand, exports)
            if operand is not None and expr.op == "-":
                return -operand
            return None
        if isinstance(expr, BinaryOp):
            left = ModuleUsePass._eval_export_len_expr(expr.left, exports)
            right = ModuleUsePass._eval_export_len_expr(expr.right, exports)
            if left is None or right is None:
                return None
            if expr.op == "+":
                return left + right
            if expr.op == "-":
                return left - right
            if expr.op == "*":
                return left * right
            if expr.op == "/":
                return left // right if right != 0 else None
            return None
        return None

    @staticmethod
    def _collect_external_struct_defs(
            external_module_use: Dict[Tuple[str, str], Dict[str, Dict]],
            all_structs: Dict[str, CppStructDef],
            symbols: Optional[Any] = None,
            h_units: Optional[List[HirUnit]] = None) -> Dict[str, list]:
        """Collect the derived-type struct bodies each using unit must re-emit.

        A derived type declared by a native (unconverted) module has no header
        to include, so the body must be re-emitted wherever the type is
        *declared*.  ``ctx.global_symbols`` is the authority for that: every
        scope's symbol whose ``cpp_type`` names the type is a declaration, and
        the scope's file is where the emission belongs.  Two shapes reach it:

        * ``external_module_use`` — a USE-imported module VARIABLE, whose
          ``.h`` carries ``extern <type> F2C_ABI_MODULE(...)`` and therefore
          needs the struct body (gap_module_use_derived_type);
        * a declaration of the type ITSELF in the converted unit — a local
          ``TYPE(cell_t) :: c``, a dummy argument, a function result.  The
          declaring module may not be in the conversion set at all (the EDD
          layering converts a consumer while its module stays Fortran), and
          nothing about the unit's own source names that module, so the symbol
          table is the only authority that answers "this unit needs this
          body" (gap_absent_module_derived_type_member).

        Nested derived-type members are pulled in transitively: C++ requires a
        member's struct to be complete before the containing struct names it.
        """
        per_file: Dict[str, Dict[str, CppStructDef]] = {}

        def _collect_member_structs(member_type: Optional[CppType],
                                    into: Dict[str, CppStructDef],
                                    visiting: Set[str]) -> None:
            if isinstance(member_type, CppNamedType):
                _collect(member_type.name, into, visiting)
            elif isinstance(member_type, CppArrayType):
                _collect_member_structs(member_type.element_type, into, visiting)

        def _collect(struct_name: str, into: Dict[str, CppStructDef],
                     visiting: Set[str]) -> None:
            struct_name = struct_name.lower()
            if struct_name in into or struct_name in visiting:
                return
            sdef = all_structs.get(struct_name)
            if sdef is None:
                return
            # Emit nested derived-type members FIRST: C++ requires a member's
            # struct to be complete before the containing struct references it.
            visiting.add(struct_name)
            for member in sdef.members:
                _collect_member_structs(member.type, into, visiting)
            visiting.discard(struct_name)
            into[struct_name] = sdef

        for (file_id, _uname), vars_map in external_module_use.items():
            into = per_file.setdefault(file_id, {})
            visiting: Set[str] = set()
            for info in vars_map.values():
                # Recurse through the SAME helper used for members: a variable
                # whose type is an ARRAY of a derived type (e.g. an
                # allocatable ``type(pt) :: arr(:)``) needs the struct body
                # emitted just as a scalar one does.  Testing only for a bare
                # CppNamedType here silently skipped arrays, because the
                # element type is one level down.
                _collect_member_structs(info.get("cpp_type"), into, visiting)

        if symbols is not None and all_structs:
            # A struct name this conversion already OWNS is not the native
            # module's to re-emit: two modules may each declare a type of the
            # same name, and the name is all the downstream tables key on
            # (``_build_struct_member_types`` folds by name, and a header that
            # re-emits a body beside the converted one is a C++ redefinition).
            # The converted unit's own declaration is authoritative for the
            # name in this run, exactly as it was before this scan existed.
            converted_structs = {
                (st.name or "").lower()
                for hu in (h_units or [])
                for st in getattr(hu, 'body', [])
                if isinstance(st, HirStructureDef) and st.name}
            # A scope's file is the file that must carry the body: the type is
            # declared in it (round 1's per-file keying, unchanged).
            for key, _name, sym in symbols.items_each_scope_keyed():
                file_id = key[0]
                if not file_id:
                    continue
                _t = getattr(sym, 'cpp_type', None)
                if isinstance(_t, CppNamedType) \
                        and _t.name.lower() in converted_structs:
                    continue
                _collect_member_structs(
                    _t, per_file.setdefault(file_id, {}), set())

        return {fid: list(structs.values()) for fid, structs in per_file.items()}

    def _index_native_sources(self, roots: Iterable[str], converted_paths: Set[str],
                              parsed: Dict[str, list],
                              module_sources: Dict[str, str],
                              max_files: int = MAX_NATIVE_INDEX_FILES,
                              max_depth: int = MAX_NATIVE_INDEX_DEPTH) -> None:
        """Phase 1 of the native-module index: parse, and record who owns what.

        Records into the two accumulators the caller owns, so several search
        TIERS (the converted units' own trees, then their parents — a module
        defined in a SIBLING directory) can share one parse cache and one
        name→file map instead of re-parsing each other's files.

        ``module_sources`` keeps the FIRST file that defines a name, so a
        duplicate module definition resolves exactly where the historical
        search would have found it.  Only the winning files are lowered in
        phase 2, so a duplicate cannot enter the shared context and shadow the
        winner.

        The walk is BOUNDED (``MAX_NATIVE_INDEX_DEPTH`` / ``_FILES``) and
        reports ``W044`` when a bound stops it.  Tier 2 roots a walk at a
        converted unit's PARENT, so an ordinary project layout puts a whole
        source tree — or, for a deck in a scratch directory, the entire
        filesystem under ``/tmp`` — inside the search radius.  Unbounded, that
        is a silent hang: measured 244,131 Fortran files read and lexed with no
        ``.cpp`` ever produced (round-20 audit, group C finding 4).  Reporting
        is part of the fix, not a courtesy: a silently truncated walk is the
        same defect with a smaller radius, because the pass would stop finding
        modules and the resulting "no type info" would be blamed on a missing
        module.
        """
        from src.lexer.lexer import FortranLexer
        from src.parser.parser import FortranParser

        n_indexed = 0
        capped_files = False
        capped_depth = False

        for d in sorted(roots):
            if not d or not os.path.isdir(d):
                continue
            base_depth = d.rstrip(os.sep).count(os.sep)
            for root, dirs, filenames in os.walk(d):
                if capped_files:
                    break
                if root.rstrip(os.sep).count(os.sep) - base_depth \
                        >= max_depth:
                    # Do not descend further, but keep scanning this level:
                    # the cap should truncate the SEARCH SPACE, not starve the
                    # level that happens to sit at the boundary.
                    dirs[:] = []
                    capped_depth = True
                dirs.sort()
                for fn in sorted(filenames):
                    if n_indexed >= max_files:
                        capped_files = True
                        break
                    path = os.path.join(root, fn)
                    if not is_fortran_file(path) or path in converted_paths:
                        continue
                    if path in parsed:
                        continue
                    try:
                        text = open(path, 'r', errors='replace').read()
                        # A cheap textual gate before the lexer.  This walk
                        # exists to find files that DEFINE a module, and a
                        # file can only do that if it contains a MODULE
                        # header.  Lexing and parsing every candidate to
                        # discover that is ~100x the cost of asking the text:
                        # on LAPACK, 3599 files are walked and exactly ONE
                        # defines a MODULE, so the index spent ~42 s
                        # lex+parsing 3598 files whose answer was "no".  The
                        # gate is conservative (it also matches MODULE
                        # PROCEDURE / END MODULE / SUBMODULE), so it can only
                        # cause EXTRA parses, never a missed module
                        # definition — the first-wins walk order below is
                        # unchanged because a skipped file contributes no
                        # MODULE unit anyway.
                        if not _MODULE_HEADER_RE.search(text):
                            continue
                        lexer = FortranLexer(text, path,
                                             free_format=is_free_format(path))
                        units = FortranParser(lexer.tokenize(), path).parse()
                    except Exception as e:
                        # The candidate never enters ``module_sources``, so
                        # every USE of it degrades to "no type info".  Report
                        # it, like the sibling ``_scan_external_module`` does
                        # for the single-file path (W043) — a silent skip here
                        # hides a module behind an unrelated parse failure.
                        self._dc.warning(
                            "W043", f"could not parse module source "
                                    f"'{path}' — its exports degrade to no "
                                    f"type info ({e})")
                        continue
                    parsed[path] = units
                    n_indexed += 1
                    # MODULE units ONLY: a SUBROUTINE/FUNCTION/PROGRAM unit
                    # also has a ``name``, and recording it here would put a
                    # procedure name in the module table — where a file walked
                    # earlier could claim a name that a real MODULE elsewhere
                    # owns, silently hiding that module's exports.
                    for u in units:
                        if getattr(u, 'node_type', None) is not NodeType.MODULE:
                            continue
                        mname = (getattr(u, 'name', '') or '').lower()
                        if mname and mname not in module_sources:
                            module_sources[mname] = path

        if capped_files or capped_depth:
            # Say what was NOT searched, and why.  A caller reading "module not
            # found, no type info" needs to know the search was truncated
            # rather than complete — otherwise a cap silently becomes a
            # correctness bug.  The roots are named because the cap is a
            # property of the SEARCH (tier 2 roots at a parent directory), not
            # of the project.
            _limits = []
            if capped_depth:
                _limits.append(f"depth {max_depth}")
            if capped_files:
                _limits.append(f"{max_files} files")
            self._dc.warning(
                "W044",
                f"native-module index stopped at the {' and '.join(_limits)} "
                f"limit after {n_indexed} file(s) — modules defined beyond "
                f"that bound are not indexed and their exports degrade to no "
                f"type info (searched from: "
                f"{', '.join(sorted(r for r in roots if r))})")
    @staticmethod
    def _closure_sources(parsed: Dict[str, list], module_sources: Dict[str, str],
                         seeds: Iterable[str]) -> Set[str]:
        """Files defining a module REACHABLE from *seeds* through USE.

        Phase 2 lowers the closure rather than every indexed file, and that is
        a CORRECTNESS requirement, not an optimization.  The index spans
        sibling directories (a module may live beside the converted unit, not
        under it), so "every indexed file" can be thousands of unrelated
        modules; lowering them into one shared context makes them collide
        through Path A's GLOBAL module-variable scope — first declaration wins,
        so an unrelated module's like-named variable supplies the type for
        this one's.  Observed: a scalar ``integer :: x`` derived as an
        ``f2c_r8`` array of extent ``(0)-(0)+1`` because some other test tree
        declares an array ``x``.

        The closure is exactly the set whose symbols must be mutually visible
        (a selector's value may live in a module the used module itself USEs),
        and nothing else can influence the result.
        """
        from src.ast_nodes import NodeType as _NT

        uses_of: Dict[str, list] = {}
        for path, units in parsed.items():
            for u in units:
                if getattr(u, 'node_type', None) is not _NT.MODULE:
                    continue
                mname = (getattr(u, 'name', '') or '').lower()
                if not mname:
                    continue
                targets = []
                for st in getattr(u, 'body', []):
                    if getattr(st, 'node_type', None) is not _NT.USE:
                        continue
                    t = (getattr(st, 'module_name', '') or '').lower()
                    if t:
                        targets.append(t)
                uses_of.setdefault(mname, targets)

        seen: Set[str] = set()
        stack = [s for s in seeds if s in module_sources]
        while stack:
            m = stack.pop()
            if m in seen:
                continue
            seen.add(m)
            for t in uses_of.get(m, []):
                if t in module_sources and t not in seen:
                    stack.append(t)
        return {module_sources[m] for m in seen}

    def _build_indexed(self, ctx: PassContext, parsed: Dict[str, list],
                       module_sources: Dict[str, str],
                       seeds: Iterable[str]) -> Dict[str, Dict[str, Any]]:
        """Derive the closure of *seeds* out of an already-indexed tree."""
        wanted = self._closure_sources(parsed, module_sources, seeds)
        return self._derive_native_modules(
            {p: u for p, u in parsed.items() if p in wanted}, ctx)

    def _build_native_module_index(self, ctx: PassContext, roots: Iterable[str],
                                   converted_paths: Set[str],
                                   seeds: Optional[Iterable[str]] = None
                                   ) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
        """Both phases of the native-module index over one set of roots.

        A native module's facts are not independent of its neighbours, so the
        index has two phases:

          Phase 1  parse every native source, recording which module each file
                   defines (``_index_native_sources``);
          Phase 2  lower the sources REACHABLE from *seeds* into ONE HIR
                   context and run Path A's derivation chain over it
                   (``_derive_native_modules``).

        One shared context is the point.  A selector's VALUE may live in
        another file (``mod_b`` says ``REAL(dp)`` and ``dp`` is declared in
        ``mod_kinds``), so a per-file derivation cannot resolve it — that was
        the D1 divergence, and the reason a bare ``ast_to_hir`` swap regressed
        it.  Restricting that context to the closure is equally essential; see
        ``_closure_sources``.

        ``seeds`` are the module names to derive; ``None`` derives every
        indexed module (correct only when the roots are already narrow).

        Callers searching several tiers should call ``_index_native_sources``
        per tier and ``_derive_native_modules`` once on the union, rather than
        calling this per tier (which would derive the same context twice).

        Returns ``(by_path, module_sources)``: ``by_path`` maps a native source
        path to ``{module -> module_info}`` in the historical schema (so
        consumers are unchanged), and ``module_sources`` maps module name to
        the file that defines it.
        """
        parsed: Dict[str, list] = {}
        module_sources: Dict[str, str] = {}
        self._index_native_sources(roots, converted_paths, parsed,
                                   module_sources)
        if seeds is None:
            wanted = set(module_sources.values())
        else:
            wanted = self._closure_sources(parsed, module_sources, seeds)
        return self._derive_native_modules(
            {p: u for p, u in parsed.items() if p in wanted},
            ctx), module_sources

    def _derive_native_modules(self, parsed: Dict[str, list],
                               ctx: PassContext) -> Dict[str, Dict[str, Any]]:
        """Lower every native source into ONE context and derive all modules."""
        from src.passes.ast_to_hir import FortranASTToHIRPass
        from src.passes.kind_resolution import KindResolutionPass
        from src.passes.char_len_resolution import CharLenResolutionPass
        from src.passes.type_decl_pass import TypeDeclPass
        import dataclasses as _dc

        def _to_dict(o: Any) -> Any:
            if _dc.is_dataclass(o):
                d = {'__type__': type(o).__name__}
                for f in _dc.fields(o):
                    d[f.name] = _to_dict(getattr(o, f.name))
                return d
            if isinstance(o, (list, tuple)):
                return [_to_dict(x) for x in o]
            return o

        sub = ctx.__class__()
        # This context must see the SAME compilation configuration as the
        # session, or every implied width comes out wrong: a bare
        # ``PassContext()`` defaults to int_width 4 / real_width 8, so under
        # -i8 a module's ``INTEGER`` would be derived as 4 bytes and under -r4
        # its ``REAL`` as 8 — a silent ABI mismatch against the native Fortran
        # that actually defines the storage.  The historical single-file
        # scanner read these from the session ctx; the shared context is
        # configured from it for the same reason.
        sub.int_width = ctx.int_width
        sub.real_width = ctx.real_width
        sub.fortran_compiler = ctx.fortran_compiler
        sub.name_suffix = ctx.name_suffix
        sub.fno_automatic = ctx.fno_automatic
        # A native module's declarations carry the NATIVE ABI layout: a struct
        # a module variable is typed by is cross-unit shared, so its field
        # offsets must mirror the Fortran compiler regardless of session mode.
        sub.mixed_build = True
        # This derivation's width set, threaded to every PARAMETER fold below
        # (``_hir_param_init_to_cpp``): a MODEL inquiry's literal argument
        # carries no kind of its own when the parser folded a named suffix
        # into the default-kind sentinel, and the build's default width for
        # the literal's class is then the remaining authority.  Built here for
        # the same reason the context is configured here — a native module's
        # constants must fold at the widths the native Fortran defines them.
        flags = TypeMappingFlags(int_width=sub.int_width,
                                 real_width=sub.real_width,
                                 compiler=sub.fortran_compiler,
                                 mixed_build=True)
        files = [{'status': 'ok', 'source_path': path, 'id': path,
                  'units': [_to_dict(u) for u in units]}
                 for path, units in parsed.items()]
        if not files:
            return {}
        FortranASTToHIRPass().run(sub, {'files': files})
        if not sub.hir_units:
            return {}

        module_vars, module_visibility = self._collect_module_vars(
            sub.hir_units, sub)
        sub.module_vars = module_vars
        # Path A's remaining chain, in the real pipeline's order.  The kind and
        # length resolvers read the SHARED symbol table, which is exactly why
        # this must be one context: their inputs may be declared in another
        # file.
        #
        # A failure here is NOT swallowed: these passes are a degradation
        # path, not an optional extra.  Skipping one leaves every selector it
        # resolves at its DEFAULT — a silent wrong-width module that would
        # then be consumed as fact.  It is reported and the derivation
        # abandons the whole context, which is the same "degrade to no type
        # info" contract the callers already handle (the module's exports
        # become empty rather than wrong).
        #
        # The chain is the dependency-ordered PREFIX of the real pipeline that
        # this derivation needs — not an arbitrary subset — and it is kept in
        # that order because each member's ``produces`` is the next member's
        # ``requires``:
        #
        #   SymbolCollectorPass -> global_symbols        (scope table)
        #   KindResolutionPass  -> resolved kinds        (reads global_symbols)
        #   CharLenResolutionPass -> resolved lengths     (reads global_symbols)
        #   TypeDeclPass        -> struct_defs / decl types
        #   ParamTypeResolutionPass -> HirParam.cpp_type
        #
        # ParamTypeResolutionPass is what makes a native procedure's DUMMIES
        # part of what this derivation exports: its ``proc_sigs`` are handed
        # to the session's callee authority (``external_module_proc_sigs`` ->
        # ``callee_signatures``), where a type-bound GENERIC binding is
        # dispatched on them (F2018 15.5.2.4: the specific is the one whose
        # dummies have the ACTUALS' types) and where the ABI classifier reads
        # a dummy's CHARACTER length.
        #
        # Its ``requires`` are {hir_units, global_symbols, implicit_types}, and
        # SymbolCollectorPass is what supplies ``global_symbols`` — the table
        # ``_resolve_one_param`` reads a dummy declaration from.  Without it
        # every dummy fell through to the last-resort IMPLICIT-typing rule, so
        # a declared dummy (an array, a derived type, a CHARACTER) was typed
        # as a scalar of its first letter: no generic specific matched its
        # actual, the reference stayed untyped and the H008 gate rejected the
        # unit (gap_generic_binding_absent_module_type) — and where a specific
        # DID match by coincidence the reference dispatched to the wrong one
        # (an F77 ``dimension a(4)`` dummy with a separately declared type).
        # ``implicit_types`` is legitimately empty here: the sub-context has no
        # ImplicitResolverPass, and an undeclared dummy name follows the same
        # letter rule either way, so step 6 of the chain is never the
        # authority for a well-formed module.
        from src.passes.symbol_collector import SymbolCollectorPass
        from src.passes.param_resolution import ParamTypeResolutionPass
        # ``TypeDeclPass`` asks ``hir.proc_owner.module_proc_owner`` which
        # module owns each type-bound binding's TARGET, and that lookup's two
        # per-module tables are built by THIS pass — which the chain above
        # never runs.  They were therefore empty, and every binding of a type
        # declared in a native module resolved to "no module", so the emitted
        # ``poly_bindings<T>`` table took the bare ``F2C_ABI_PROC`` spelling
        # of a name that only exists at its module's mangled symbol
        # ('put_real_' / 'add_amount_' / 'take_arr_' was not declared in this
        # scope — measured: gap_absent_module_derived_type_member,
        # gap_generic_binding_absent_module_type and its splitdim variant).
        #
        # They are filled from the SAME two builders the pass itself uses, on
        # the derived HIR — not re-derived here — because a module's CONTAINS
        # list is exactly what they read, and this context holds those units.
        # Set BEFORE ``TypeDeclPass`` runs: that is the consumer.
        sub.module_proc_members = self._build_module_proc_members(
            sub.hir_units)
        sub.module_proc_map = self._build_module_proc_map(sub.hir_units)
        for _p in (SymbolCollectorPass(), KindResolutionPass(),
                   CharLenResolutionPass(), TypeDeclPass(),
                   ParamTypeResolutionPass()):
            try:
                _p.run(sub, {})
            except Exception as _e:
                self._dc.warning(
                    "W048",
                    f"native-module derivation: {type(_p).__name__} failed "
                    f"({_e}) — module type info is unavailable for "
                    f"{len(sub.hir_units)} native unit(s) rather than "
                    f"silently defaulted")
                return {}
        # Re-read after resolution: the resolvers rewrite the HIR types in
        # place, so the pre-resolution snapshot above is stale.
        module_vars, module_visibility = self._collect_module_vars(
            sub.hir_units, sub)
        struct_defs = getattr(sub, 'struct_defs', None) or {}

        by_path: Dict[str, Dict[str, Any]] = {}
        by_file: Dict[str, list] = {}
        for hu in sub.hir_units:
            if hu.kind != HirUnitKind.MODULE:
                continue
            mname = (hu.name or '').lower()
            if not mname:
                continue
            # A struct a module variable is typed by is produced per FILE
            # (``TypeDeclPass`` keys ``struct_defs`` by file id).  Only THIS
            # file's structs may enter this module's export set — handing it
            # every struct in the session would leak an unrelated module's
            # type into the USE chain and let a name collision pick the wrong
            # body.
            structs_by_name = {
                sd.name.lower(): sd
                for sd in struct_defs.get(hu.file_id, [])
            }
            vars_: Dict[str, Dict[str, Any]] = {}
            # A module's own PARAMETERs, already rendered, in DECLARATION
            # ORDER — the folding table for a chained definition
            # (``total = base * 21``).  Without it the constant has no value,
            # the consumer treats it as an ordinary module variable, and the
            # generated reference to ``F2C_ABI_MODULE(mod, name)`` does not
            # link (no symbol exists for a named constant).  This is the
            # native-module counterpart of the same table
            # ``_build_converted_module_exports`` seeds for a converted
            # module — the constants are rendered here rather than there only
            # because a native module's facts are derived in this context.
            param_values: Dict[str, str] = {}
            for info in module_vars.get(mname, []):
                vname = info.get('name') or ''
                if not vname:
                    continue
                cpp_type = info.get('cpp_type')
                # A PARAMETER is a named constant Fortran inlines (no link
                # symbol), so its value must reach the consumer as a RENDERED
                # C++ LITERAL — never the HIR expression this derivation
                # carries.  ``init_value`` is the same authority the converted
                # path uses (``_hir_param_init_to_cpp``).
                is_param = bool(info.get('is_parameter'))
                init_str, lit_type = None, ""
                if is_param:
                    init_str, lit_type = self._hir_param_init_to_cpp(
                        info.get('init_value'), param_values,
                        target_cpp_type=cpp_type, flags=flags)
                    # A SCALAR constant seeds the folding table for the
                    # module's later constants.  A PARAMETER ARRAY does not:
                    # its ``{...}`` initializer is not a scalar value, and
                    # folding a reference to it would corrupt the expression.
                    if init_str is not None \
                            and not isinstance(cpp_type, CppArrayType):
                        param_values[vname] = init_str
                vars_[vname] = {
                    'cpp_type': cpp_type,
                    'is_parameter': is_param,
                    'init_value': init_str,
                    'lit_type': lit_type,
                    'kind_name': '',
                    'length_name': '',
                    'length_expr': None,
                    'length_inquiry': False,
                }
            uses = [st for st in getattr(hu, 'body', [])
                    if isinstance(st, HirUseStmt)]
            # A PRIVATE module procedure is inaccessible to USE association
            # (F2018 8.4.1.2), so it never enters the export set — the same
            # visibility rule the variables get, through the same authority.
            explicit_public = {n.lower() for n in hu.public_names}
            explicit_private = {n.lower() for n in hu.private_names}
            procs = []
            # Each exported procedure's SIGNATURE (its dummies and result
            # type), from the same HIR the name list is read from.  A converted
            # caller needs it exactly as it needs a converted callee's: the
            # type-resolution pass reads a type-bound reference's result type
            # through it, the ABI classifier wraps the actuals by it, and the
            # forward-declaration pass sizes the extern declaration from it.
            # Without it a native module procedure reached the callee authority
            # as an unknown name and the reference stayed untyped (H008) —
            # ``ctx.callee_signatures`` (CalleeSignaturePass) is the ONE
            # authority for "what does this procedure take and return", and a
            # native module's procedures are the half it could not see.
            proc_sigs: Dict[str, Dict[str, Any]] = {}
            for c in getattr(hu, 'contains', []):
                pname = (getattr(c, 'name', '') or '').lower()
                if not pname:
                    continue
                if var_visibility(
                        pname, False, False, hu.private_default,
                        explicit_public, explicit_private) == "private":
                    continue
                procs.append(pname)
                proc_sigs[pname] = self._proc_signature(c)
            # A type-bound procedure is reachable through its type, not
            # through the module's name list: ``private`` + ``public ::
            # cell_t`` leaves ``add_amount`` callable as ``c%add_amount``
            # (F2018 12.5.1 — the binding is the type's access path), so the
            # module's own visibility filter must not hide it from the
            # mangling table.  The binding table on the type definition is the
            # authority for which procedures a type exposes, and this is the
            # same declaration the struct body is re-emitted from — adding the
            # targets here keeps the procedure's owner equal to its type's.
            _by_name = {pname: c for c in getattr(hu, 'contains', [])
                        for pname in [(getattr(c, 'name', '') or '').lower()]}
            for _sname, _sdef in structs_by_name.items():
                for _t in binding_target_names(_sdef):
                    if _t not in procs:
                        procs.append(_t)
                    if _t not in proc_sigs and _t in _by_name:
                        proc_sigs[_t] = self._proc_signature(_by_name[_t])
            by_file.setdefault(hu.file_id, []).append({
                'name': mname,
                'vars': vars_,
                'uses': uses,
                'structs': structs_by_name,
                'visibility': {k.lower(): v for k, v in
                               (module_visibility.get(mname) or {}).items()},
                'procs': procs,
                'proc_sigs': proc_sigs,
            })
        for path, infos in by_file.items():
            by_path[path] = {i['name']: i for i in infos}
        return by_path

    @staticmethod
    def _proc_signature(child: Any) -> Dict[str, Any]:
        """One native module procedure's ``{params, return_type}``.

        The params are COPIES of the shared derivation context's ``HirParam``
        nodes: the copies travel into the session's callee authority, where
        consumers may record per-call facts on them, and the originals stay the
        derivation context's own (two contexts must not share mutable nodes).
        ``is_alternate_return`` placeholders are dropped for the same reason
        ``CalleeSignaturePass._visible_params`` drops them — they occupy a
        declaration position but never a call-site slot.

        A SUBROUTINE's result is VOID, and that is stated here rather than left
        as ``None``: ``None`` is how a consumer spells "the result is not
        known", and a fallback declaration carrying no result falls back to
        IMPLICIT TYPING — a native module's ``SUBROUTINE cell_init(...)`` was
        declared ``f2c_r4`` (the ``c`` implicit rule) against the void symbol
        the native object defines.  ``is_void_cpp_type`` is the same marker
        ``CalleeSignaturePass`` reads, so both halves of the authority agree.
        """
        import copy
        from src.cpp_ir.cpp_types import CppFundamentalType as _Fund
        params = [copy.deepcopy(p) for p in getattr(child, 'params', [])
                  if not getattr(p, 'is_alternate_return', False)]
        if getattr(child, 'kind', None) == HirUnitKind.SUBROUTINE:
            ret: Any = _Fund("void", 0)
        else:
            ret = getattr(child, 'return_type', None)
        return {"params": params, "return_type": ret}

    def _scan_module_file(self, path: str, ctx: PassContext,
                          warn: bool = False) -> Dict[str, Dict[str, Any]]:
        """Derive ONE native module file's facts through Path A.

        The single-file entry point, used for a source the two-phase index did
        not reach (it walks the converted units' trees; a module outside them
        is still resolvable when a USE names it).  It is the same derivation as
        the index — ``lex + parse -> ast_to_hir -> _collect_module_vars`` then
        the dependency-ordered chain ``SymbolCollectorPass +
        KindResolutionPass + CharLenResolutionPass + TypeDeclPass +
        ParamTypeResolutionPass`` (see ``_derive_native_modules``) — just over
        one file, so a file reached this way cannot yield different facts than
        the same file reached through the index.

        Limitation: a single file cannot resolve a selector declared in
        ANOTHER file (see ``_derive_native_modules``); a selector that stays
        unresolved keeps its default width here.  A file whose selectors are
        cross-file must be reached through the index.

        Returns ``{module -> module_info}`` in the shared 7-key schema.
        """
        from src.lexer.lexer import FortranLexer
        from src.parser.parser import FortranParser

        try:
            text = open(path, 'r', errors='replace').read()
        except OSError:
            if warn:
                self._dc.warning(
                    "W042", f"could not read external module source "
                            f"'{path}' — its exports degrade to no type info")
            return {}
        try:
            lexer = FortranLexer(text, path, free_format=is_free_format(path))
            units = FortranParser(lexer.tokenize(), path).parse()
        except Exception:
            if warn:
                self._dc.warning(
                    "W043", f"could not parse external module source "
                            f"'{path}' — its exports degrade to no type info")
            return {}
        return self._derive_native_modules({path: units}, ctx).get(path, {})

    def _build_converted_module_exports(self, h_units: List[HirUnit],
                                        module_vars: Dict[str, List[Dict]],
                                        external_module_vars: Dict[str, Dict[str, Any]],
                                        module_visibility: Dict[str, Dict[str, str]],
                                        flags: Optional[TypeMappingFlags] = None
                                        ) -> Dict[str, Dict[str, dict]]:
        """Transitive public-entity set of each CONVERTED module.

        A module's public entities are its own declarations PLUS every
        entity it re-exports via USE — use association is transitive
        (F2018 8.4.1.2): ``USE MOD_B, ONLY: METYPE`` imports METYPE even
        when MOD_B merely re-exports it from MOD_A.  This is the
        converted-module analogue of ``_collect_external_module_vars``;
        each exported entity carries its OWNING module (the one that
        declares it), so the mangled linker symbol / inlined literal never
        depends on how many intermediate modules the USE chain passes
        through.  ``module_vars`` itself is NOT extended — a module's own
        .cpp must only define its own declarations, never re-exported ones
        (the defining module emits that symbol under its own mangled name).
        """
        mod_units = {hu.name.lower(): hu for hu in h_units
                     if hu.kind == HirUnitKind.MODULE}
        exports: Dict[str, Dict[str, dict]] = {}
        visiting: Set[str] = set()

        def _resolve(mname: str) -> Dict[str, dict]:
            if mname in exports:
                return exports[mname]
            hu = mod_units.get(mname)
            if hu is None or mname in visiting:
                return {}  # unknown / USE cycle → degrade to no exports
            visiting.add(mname)

            # The declaring module's OWN named constants, by name → its
            # initializer HIR — the table an un-foldable constant's operands
            # are resolved against (``inline_named_constants``).  The
            # constants that make up another constant's value are the
            # DECLARING scope's, PRIVATE ones included: they are operands of an
            # exported constant, not exports themselves, so the visibility
            # filter that guards the export set below must not apply here.
            param_decls: Dict[str, Any] = {
                (info.get('name') or ''): info.get('init_value')
                for info in module_vars.get(mname, [])
                if info.get('is_parameter') and info.get('init_value') is not None
            }

            # Entities re-exported via USE → keep the owner resolved
            # upstream (never overwrite it with this intermediate module).
            # Collected BEFORE the own-declaration pass so a module's own
            # PARAMETER initializer can reference a USE-imported constant
            # (use association makes it visible, F2018 8.4.1.2) — the
            # cross-module analogue of the same-module chaining below.
            reexports: Dict[str, dict] = {}
            # THIS module body's USE-rename aliases (``local -> declared``),
            # read off the same USE statements / same export sets as the
            # re-export set above.  The module's own PARAMETER initializers
            # are folded HERE, and an alias is never a symbol, so without the
            # dereference a constant spelled with one (json-fortran's
            # ``json_ck``) folds to nothing and the constant loses its value.
            # The map is the per-unit half of ``ctx.module_rename_map``,
            # derived in this loop rather than re-scanned for the reason the
            # re-export set is: both are facts of the SAME statement.
            own_renames: Dict[str, str] = {}
            for stmt in hu.body:
                if not isinstance(stmt, HirUseStmt):
                    continue
                target = (stmt.module_name or "").lower()
                if not target:
                    continue
                if target in mod_units:
                    t_exports = _resolve(target)
                else:
                    t_exports = (external_module_vars or {}).get(target, {})
                for accessible, info in t_exports.items():
                    if info is None or not use_imports_name(stmt, accessible):
                        continue
                    # Use association is defined over the TARGET's accessible
                    # names, and it FLATTENS: this module makes the entity
                    # accessible under the name the target made it accessible
                    # by — ``use gap_kinds, only: json_ck => ck`` re-exports
                    # the constant as ``json_ck``, and the name any consumer of
                    # THIS module must write is ``json_ck``, not ``ck``.
                    # (F2018 8.4.1.2: every entity accessible in the used
                    # module is potentially accessible here, under that name.)
                    # The entity is still DECLARED under ``declared`` — the
                    # name of the module at the end of the USE chain — which
                    # is what the symbol table and the inlined literal are
                    # keyed by.  Both halves travel in the entry because the
                    # consumers need one or the other:
                    # ``_use_imported_names`` the accessible name, the
                    # reference mangling the declared one.
                    local = use_local_name(stmt, accessible)
                    if local in reexports:
                        continue
                    entry = dict(info)
                    entry["declared"] = (entry.get("declared")
                                         or entry.get("name") or accessible)
                    reexports[local] = entry
                    if entry["declared"] != local:
                        own_renames[local] = entry["declared"]

            result: Dict[str, dict] = {}
            # Own declarations → owner is this module itself.  PRIVATE
            # entities are not part of the module's export set (F2018
            # 8.4.1.2) — same visibility rule as the external-module
            # resolution in ``_collect_external_module_vars``, so a bare
            # cross-file ``USE`` cannot import a PRIVATE member
            # (gap_bare_use_imports_private_var).
            vis = module_visibility.get(mname, {})
            # Already-resolved named constants visible to this module's own
            # PARAMETER initializers: USE-imported ones (from the re-export
            # set above) plus this module's own declarations folded below, in
            # declaration order.  ``resolve_hir_param_expr`` folds a chained
            # definition like ``HALF = 1.0D0/TWO`` or
            # ``CONV_RAD_DEG = ONE80/PI`` against these values, so a
            # cross-file USE imports the inlined literal instead of lowering
            # the name to a zero-initialized local static
            # (gap_module_param_value_zero_static).  PARAMETER ARRAYs are
            # excluded: their ``{...}`` initializer is not a scalar constant,
            # and folding a whole-array reference to that string would corrupt
            # a chained scalar definition.
            param_values: Dict[str, str] = {
                var: info["init_value"] for var, info in reexports.items()
                if info.get("is_parameter")
                and not isinstance(info.get("cpp_type"), CppArrayType)
                and isinstance(info.get("init_value"), str)
            }
            for mv in module_vars.get(mname, []):
                vname = mv.get("name")
                if not vname or mv.get("cpp_type") is None:
                    continue
                if vis.get(vname, "public") == "private":
                    continue
                info = dict(mv)
                info["owner"] = mname
                # This module DECLARES the entity under ``vname``; a consumer
                # that reaches it through a re-export chain still needs the
                # declaring spelling for the symbol table / linker symbol
                # (see the re-export loop above).
                info["declared"] = vname
                if info.get("is_parameter"):
                    init_str, lit_type = self._hir_param_init_to_cpp(
                        info.get("init_value"), param_values,
                        target_cpp_type=info.get("cpp_type"),
                        renames=own_renames, flags=flags)
                    if init_str is None:
                        # The fold could not state this constant's VALUE: its
                        # initializer survives as a constant EXPRESSION whose
                        # residual is a runtime call
                        # (``floor(1.0 + log10(real(...)))``).  Fortran still
                        # inlines the constant at every use site, so the record
                        # carries that expression — with its named-constant
                        # OPERANDS replaced by their own initializers
                        # (``inline_named_constants``), because a constant's
                        # value is stated in the DECLARING scope: shipping the
                        # names would re-resolve them in the consumer's (a
                        # local declaration, or a USE-ONLY list importing
                        # nothing but the outer name, then silently picks
                        # another value or none).  Dropping the record instead
                        # leaves the consumer's reference a bare undeclared
                        # identifier (gap_module_param_unfoldable_initializer).
                        #
                        # ``init_value`` is therefore ``str`` (a folded
                        # literal) or ``HirExpr`` (the name-free expression the
                        # consumer lowers itself); both shapes are read through
                        # that one field, exactly as the folded path reads it.
                        if not isinstance(info.get("cpp_type"), CppArrayType):
                            inlined = inline_named_constants(
                                info.get("init_value"), param_decls)
                            if inlined is not None:
                                info["init_value"] = inlined
                    else:
                        info["init_value"] = init_str
                        info["lit_type"] = lit_type
                        # Scalar constants seed the folding table; a PARAMETER
                        # ARRAY's ``{...}`` initializer is not a scalar value
                        # and must not be foldable as one.
                        if not isinstance(info.get("cpp_type"), CppArrayType):
                            param_values[vname] = init_str
                result[vname] = info
            for var, info in reexports.items():
                result.setdefault(var, info)
            visiting.discard(mname)
            exports[mname] = result
            return result

        for mname in mod_units:
            _resolve(mname)
        return exports

    def _hir_param_init_to_cpp(self, init_expr: Optional[HirExpr],
                               param_values: Optional[Dict[str, str]] = None,
                               target_cpp_type: Optional[Any] = None,
                               renames: Optional[Dict[str, str]] = None,
                               flags: Optional[TypeMappingFlags] = None
                               ) -> Tuple[Optional[str], str]:
        """Render a PARAMETER initializer (HIR) to ``(C++ literal, lit_type)``.

        HIR mirror of ``_ast_param_init_to_cpp`` for converted modules, whose
        PARAMETER initializers are already typed HIR expressions (rather than
        the raw AST a re-parsed external module yields).  Rendering is
        delegated to the shared ``src/param_expr`` authority (the
        same renderer ParamCollectPass uses for file-scope PARAMETERs), so a
        converted module PARAMETER whose initializer is an intrinsic call
        (e.g. ``CHAR(13)``) inlines at consumer use sites exactly like a
        scalar-literal one.  Anything not renderable returns ``(None, "")``
        so the caller keeps the historical path (a loud failure) instead of
        emitting a wrong constant.  ``param_values`` carries the module's
        already-resolved sibling named constants (name → rendered literal),
        mirroring ParamCollectPass' internal constant table, so a chained
        definition (``HALF = 1.0D0/TWO``) folds against them.  *renames* is
        this module's USE-rename alias map (``{local: declared}``) — an alias
        is never a symbol, so a constant spelled with one (``integer,
        parameter :: body_value = json_ck`` where the ``USE`` bound ``json_ck
        => ck``) folds to nothing without it.  *flags* is the build's width
        set, threaded to the renderer's MODEL-inquiry fold (a literal argument
        carrying no kind of its own takes its width from the declaration, and
        failing that from the build).
        """
        if init_expr is None:
            return None, ""
        init_str = resolve_hir_param_expr(
            init_expr, param_values=param_values,
            target_cpp_type=target_cpp_type, renames=renames, flags=flags)
        if init_str is None:
            return None, ""
        return init_str, self._infer_hir_param_lit_type(init_expr)

    @staticmethod
    def _infer_hir_param_lit_type(expr: Optional[HirExpr]) -> str:
        """Classify the initializer's own Fortran kind.

        The declaration's storage type is the semantic authority for a named
        constant; this only labels the initializer so ``literal_to_cpp`` can
        render its value (a ``REAL`` and a ``DOUBLE`` literal render the same).
        """
        if isinstance(expr, HirLiteral):
            return (expr.lit_type or "").upper()
        if isinstance(expr, HirUnaryOp):
            return ModuleUsePass._infer_hir_param_lit_type(expr.operand)
        return ""

    @staticmethod
    def _param_init_literal_to_cpp(lit_type: str, value: Any
                                   ) -> Tuple[Optional[str], str]:
        """Render one PARAMETER literal ``(value, lit_type)`` to a C++ literal.

        Delegates to the shared ``src/param_expr.literal_to_cpp`` — the
        single authority for scalar-literal rendering shared with the HIR
        renderer (``_hir_param_init_to_cpp``) — so the AST and HIR paths can
        never diverge on how a literal renders.
        """
        from src.param_expr import literal_to_cpp
        rendered = literal_to_cpp(lit_type, value)
        if rendered is None:
            return None, ""
        return rendered, (lit_type or "").upper()

    def _use_imported_names(self, stmt: HirUseStmt, mod_vars: List[Dict],
                            visibility: Dict[str, str],
                            rename_owner: Optional[Dict[Tuple[str, str], str]] = None,
                            exports: Optional[Dict[str, Dict]] = None
                            ) -> Tuple[List[str], Dict[str, str]]:
        """Compute imported names and rename updates for one USE statement.

        When *rename_owner* is given, every ``local => original`` pair is
        recorded against this USE's module, so lowering can tell WHICH module
        an alias denotes — the question ``module_proc_map`` (original name →
        module) cannot answer when two modules export the same original name.

        *exports* is the USED module's accessible-name → entry map (see
        ``_build_converted_module_exports`` / ``_collect_external_module_vars``),
        preferred over *mod_vars* whenever it is available.  ``mod_vars``
        carries only a module's OWN declarations, so a name the module merely
        re-exports through a USE — which use association makes accessible in
        it just the same (F2018 8.4.1.2) — is missing from it: ``use
        gap_facade`` (a re-export-only facade) imported nothing at all, and a
        reference to the re-exported name then resolved nowhere (H007).  The
        export set is the authority because it is the only structure that
        states a module's accessible names rather than its declared ones.
        """
        rename_pairs = stmt.rename_pairs
        if rename_owner is not None and stmt.module_name:
            _owner = stmt.module_name.lower()
            for _l, _o in rename_pairs:
                # An ``ONLY:`` list is parsed into identity pairs
                # (``only: tset`` -> ('tset', 'tset')), which are not
                # renames: the name is imported under its own spelling and
                # every consumer already resolves it the ordinary way.
                # Recording them here made the alias path claim ordinary
                # imports and emit a second declaration for a name that
                # already had one (round-20 C-3 follow-up: 8 remaining
                # CPP_BUILD_FAIL, all plain ``only:`` lists).
                if _l.lower() == _o.lower():
                    continue
                rename_owner[(_l.lower(), _o.lower())] = _owner

        def _is_public(mv_name: str) -> bool:
            return visibility.get(mv_name, "public") != "private"

        def _flatten_alias(acc: str, entry: Optional[Dict]) -> None:
            """Record the alias an accessible name carries out of the used module.

            A name the used module itself obtained by USE association denotes
            the entity declared by the module at the END of the chain, and
            that DECLARING spelling is what the symbol table and every
            reference key on.  The import is spelled ``acc`` (the accessible
            name), so the alias ``acc => declared`` has to travel with it —
            exactly as it does one level down, where ModuleUsePass records the
            facade's own ``use gap_kinds, only: json_ck => ck``.  Without this
            the consumer imports the right NAME but resolves it to nothing
            (H007), which is the whole failure mode: the chain stops being
            transitive at the second link.
            """
            _decl = (entry or {}).get("declared")
            if _decl and _decl != acc:
                rename_updates[acc] = _decl

        imported: List[str] = []
        rename_updates: Dict[str, str] = {}
        public_accessible = ([n for n in exports if _is_public(n)]
                             if exports is not None
                             else [mv["name"] for mv in mod_vars
                                   if _is_public(mv["name"])])

        if stmt.only_flag:
            # The ONLY-list is authoritative for WHICH names are imported
            # (F2018 11.2.2): the use-name is the accessible spelling and the
            # local-name is what the import binds to here.
            for local_n, use_n in rename_pairs:
                local_n = local_n.lower()
                use_n = use_n.lower()
                if local_n == use_n:
                    # Plain ``only:`` entry — imported under its own spelling.
                    if exports is None:
                        # An external (unconverted) module's export set is not
                        # available, so the ONLY-list itself is the authority:
                        # record every local name so lowering can emit an
                        # extern declaration instead of a bare reference.
                        imported.append(local_n)
                    else:
                        for acc, entry in exports.items():
                            if acc == local_n and _is_public(acc):
                                imported.append(acc)
                                _flatten_alias(acc, entry)
                                break
                else:
                    # A rename makes the entity accessible here under a name
                    # of this unit's choosing.  The use-name is the used
                    # module's ACCESSIBLE spelling, which — when that module
                    # reached the entity through its own renamed USE — is not
                    # the spelling the entity is declared under; the alias must
                    # still bottom out at the DECLARING name, or the reference
                    # resolves to nothing at the next hop.
                    _entry = (exports or {}).get(use_n)
                    rename_updates[local_n] = (_entry or {}).get("declared") or use_n
                    if local_n not in imported:
                        imported.append(local_n)
        elif rename_pairs:
            # A bare USE (no ONLY) imports every public accessible name; the
            # rename pairs then rebind the ones they name.
            imported.extend(public_accessible)
            for acc in public_accessible:
                _flatten_alias(acc, exports.get(acc) if exports else None)
            for lname, oname in rename_pairs:
                # Both spellings are SYMBOL-TABLE keys, which are lowercased
                # everywhere they are written and every consumer lowercases
                # the name it looks up.  Keeping the source's case here made
                # the alias invisible to those lookups (measured:
                # gap_dg_allocate_with_mold_1's
                # ``use M, UnstructuredGridImageForm => UnstructuredGridImageSiloForm``
                # left ``type(UnstructuredGridImageForm)`` naming a struct no
                # header defines).
                lname = (lname or "").lower()
                oname = (oname or "").lower()
                if lname not in imported:
                    imported.append(lname)
                _entry = (exports or {}).get(oname)
                rename_updates[lname] = (_entry or {}).get("declared") or oname
        else:
            imported = list(public_accessible)
            for acc in public_accessible:
                _flatten_alias(acc, exports.get(acc) if exports else None)
        return imported, rename_updates

    def _detect_use_cycles(self, h_units: List[HirUnit]) -> List[List[str]]:
        """Detect USE dependency cycles between MODULE units.

        Builds a directed graph module → {modules it USEs}, then runs DFS
        with an active-stack to find back edges.  Returns each cycle as a
        name path starting from the first module in the cycle.
        """
        use_graph: Dict[str, List[str]] = {}
        for hu in h_units:
            if hu.kind != HirUnitKind.MODULE:
                continue
            mname = hu.name.lower()
            deps: List[str] = []
            for stmt in hu.body:
                if isinstance(stmt, HirUseStmt) and stmt.module_name:
                    deps.append(stmt.module_name.lower())
            use_graph[mname] = deps

        if not use_graph:
            return []

        state: Dict[str, int] = {}  # 0=unvisited, 1=in-progress, 2=done
        cycles: List[List[str]] = []
        path: List[str] = []

        def _dfs(node: str) -> None:
            state[node] = 1
            path.append(node)
            for dep in use_graph.get(node, []):
                if dep not in use_graph:
                    continue  # USE of a non-module (e.g. missing) — ignore
                s = state.get(dep, 0)
                if s == 0:
                    _dfs(dep)
                elif s == 1:
                    # Back edge: dep is already on the active path → cycle.
                    try:
                        idx = path.index(dep)
                    except ValueError:
                        idx = len(path) - 1
                    cyc = list(path[idx:]) + [dep]
                    cycles.append(cyc)
            path.pop()
            state[node] = 2

        for m in sorted(use_graph):
            if state.get(m, 0) == 0:
                _dfs(m)
        return cycles
