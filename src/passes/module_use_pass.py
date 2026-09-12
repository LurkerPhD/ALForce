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
from typing import Dict, List, Tuple, Any, Optional, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppNamedType, CppStringType,
    is_void_cpp_type,
)
from src.cpp_ir.nodes import CppStructDef
from src.diagnostics import DiagnosticCollector
from src.hir.nodes import (
    HirUnitKind, HirDeclaration, HirUseStmt, HirLiteral, HirUnaryOp,
)
from src.ast_nodes import FortranType
from src.intrinsics import INTRINSIC_MODULE_NAMES
from src.type_mapping import (
    fortran_to_cpp_type, TypeMappingFlags, derived_type_member_to_cpp_member,
    REAL8_CPP_TYPE, DOUBLE_CPP_TYPE,
)
from src.param_expr import resolve_hir_param_expr
from src.pipeline_utils import is_fortran_file, is_free_format


class ModuleUsePass(Pass):
    """Analyze module-level variables and USE statement imports."""

    name = "module-use"
    description = "Collect module variables and USE statement imports"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols"}
    produces: Set[str] = {"module_vars", "module_use_map", "module_proc_map",
                          "module_rename_map", "module_visibility", "global_symbols",
                          "external_module_use", "external_struct_defs",
                          "mixed_build"}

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
        external_module_vars, external_structs, external_module_procs = \
            self._collect_external_module_vars(ctx, converted_modules)
        # Transitive public-entity set of each CONVERTED module (own
        # declarations + re-exported USE entities, each tagged with its
        # owning module) — the converted analogue of
        # ``external_module_vars``, resolved the same way.
        converted_exports = self._build_converted_module_exports(
            h_units, module_vars, external_module_vars, module_visibility)

        for hu in h_units:
            self._scan_hir_use(hu, module_use_map, module_rename_map,
                               module_vars, module_visibility,
                               external_module_vars, external_module_use,
                               converted_modules, module_file_map,
                               converted_exports)

        ctx.module_vars = module_vars
        ctx.module_use_map = module_use_map
        ctx.module_rename_map = module_rename_map
        ctx.external_module_use = external_module_use
        # Derived-type struct definitions the using units need in their own
        # .h — the defining module stays native Fortran and never emits a
        # header, so the struct body must be re-emitted where it is used.
        ctx.external_struct_defs = self._collect_external_struct_defs(
            external_module_use, external_structs)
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
            gs.set_current_unit(uname)
            for vn in vnames:
                gsym = gs.lookup_global(vn)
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
                    mod_sym = gs.lookup_in_unit(
                        ext.get("module"), ext.get("name"))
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
                        mod_sym = gs.lookup_in_unit(
                            ext.get("module"), ext.get("name"))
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

        return PassResult.success(input_data, diagnostics=self._dc)

    def _collect_module_vars(self, h_units, ctx) -> tuple:
        """Phase 1: collect module-level variables and their visibility."""
        module_vars: Dict[str, List[Dict]] = {}
        module_visibility: Dict[str, Dict[str, str]] = {}
        for hu in h_units:
            if hu.kind != HirUnitKind.MODULE:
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
                for sym in stmt.variables:
                    vname = sym.name.lower()
                    if vname:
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

    @staticmethod
    def _var_visibility(vname: str, is_private: bool, is_public: bool,
                        default_private: bool, explicit_public: Set[str],
                        explicit_private: Set[str]) -> str:
        """Resolve one module variable's PRIVATE/PUBLIC visibility.

        Single semantic authority for module visibility (shared by the
        converted-module HIR path and the external-module AST path):
        a PRIVATE/PUBLIC attribute on the declaration wins, then an explicit
        ``private ::`` / ``public ::`` name list, then the module default
        (bare ``private``/``public`` statement).
        """
        if is_private:
            return "private"
        if is_public:
            return "public"
        if vname in explicit_private:
            return "private"
        if vname in explicit_public:
            return "public"
        return "private" if default_private else "public"

    def _record_module_var(self, sym, stmt, visibility, info_list, ctx,
                           default_private, explicit_public,
                           explicit_private) -> None:
        """Record one module variable's visibility/type/param/init."""
        vname = sym.name.lower()
        # PRIVATE attribute on the declaration (captured onto the symbol by
        # SymbolCollectorPass, or still in the raw attributes at unit-test
        # level); a PUBLIC attribute wins over the module default.
        visibility[vname] = self._var_visibility(
            vname,
            bool(getattr(sym, 'is_private', False))
            or "PRIVATE" in [a.upper() for a in stmt.attributes],
            bool(getattr(sym, 'is_public', False)),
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
            return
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
    def _build_module_proc_map(h_units) -> dict:
        """Build the procedure → parent module map."""
        module_proc_map: Dict[str, str] = {}
        for hu in h_units:
            if hu.kind != HirUnitKind.MODULE:
                continue
            mname = hu.name.lower()
            for child in hu.contains:
                if child.name:
                    module_proc_map[child.name.lower()] = mname
        return module_proc_map

    def _scan_hir_use(self, hu,
                       module_use_map: Dict[Tuple[str, str], List[str]],
                       module_rename_map: Dict[Tuple[str, str], Dict[str, str]],
                       module_vars: Dict[str, List[Dict]],
                       module_visibility: Dict[str, Dict[str, str]] = None,
                       external_module_vars: Dict[str, Dict[str, Any]] = None,
                       external_module_use: Dict[Tuple[str, str], Dict[str, Dict]] = None,
                       converted_modules: Set[str] = None,
                       module_file_map: Dict[str, str] = None,
                       converted_exports: Dict[str, Dict[str, Dict]] = None) -> None:
        """Recursively scan a HIR unit (and its CONTAINS) for USE statements.

        PRIVATE module variables are never imported (Fortran visibility rules).
        """
        from src.hir.nodes import HirUseStmt
        fid = hu.file_id
        uname = hu.name.lower()
        key = (fid, uname)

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
                continue
            mod_vars = module_vars.get(module_name, [])
            visibility = module_visibility.get(module_name, {})
            imported, rename_updates = self._use_imported_names(
                stmt, mod_vars, visibility)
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
                        if isinstance(init_value, str):
                            init_str, lit_type = \
                                init_value, info.get("lit_type", "")
                        else:
                            init_str, lit_type = self._hir_param_init_to_cpp(
                                init_value)
                        if init_str is None:
                            continue  # non-literal initializer: legacy path
                        # The inlined literal's kind is the DECLARATION's
                        # storage type (``cpp_type``), not the initializer
                        # literal's own kind: ``REAL*8, PARAMETER :: ONE =
                        # 1.0D0`` declares an 8-byte constant whose 1.0D0
                        # literal is a DOUBLE PRECISION value (16 bytes under
                        # gfortran -r8).  Inlining with lit_type "DOUBLE"
                        # widens the ABI temporary to f2c_double (16B) while
                        # the REAL*8 dummy reads f2c_r8 (8B) → garbage
                        # (gap_module_const_scalar_arg i8 DIFF).
                        lit_type = self._normalize_param_lit_type(
                            cpp_type, lit_type)
                        ext_var_entries[vname] = {
                            "cpp_type": cpp_type,
                            "is_parameter": True,
                            "init_value": init_str,
                            "lit_type": lit_type,
                            "owner": owner,
                        }
                    else:
                        ext_var_entries[vname] = {
                            "cpp_type": cpp_type,
                            "owner": owner,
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
                               converted_exports)

    def _record_external_module_imports(self, key, stmt, module_name,
                                        ext_vars, external_module_use) -> None:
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
        # converted-module path uses (``_use_imports_name``): an ONLY: list
        # imports the listed/renamed names, while a bare ``USE`` (no ONLY
        # clause) imports EVERY public entity — use association is transitive
        # (F2018 8.4.1.2), so ``rename_pairs`` alone (empty for a bare USE)
        # would drop every re-exported variable.  The rename mapping only
        # rewrites the local spelling where the USE renames; otherwise the
        # local name equals the original name.
        for orig, entry in ext_vars.items():
            if entry is None or not self._use_imports_name(stmt, orig):
                continue
            local = orig
            for _local, _orig in stmt.rename_pairs:
                if (_orig or "").lower() == orig:
                    local = (_local or orig)
                    break
            local = local.lower()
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
            else:
                cpp_type = entry
                is_param = False
                init_value = None
                lit_type = ""
                owner = module_name
            if cpp_type is None or is_void_cpp_type(cpp_type):
                continue
            external_module_use.setdefault(key, {})[local] = {
                "module": owner,
                "name": orig,
                "cpp_type": cpp_type,
                "is_parameter": is_param,
                "init_value": init_value,
                "lit_type": lit_type,
            }

    def _collect_external_module_vars(
            self, ctx, converted_modules: Set[str]
    ) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, CppStructDef]]:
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

        Returns ``(module_vars, structs, module_procs)`` where ``module_vars``
        maps module → {var → info}, ``structs`` maps lowercase derived-type
        name → ``CppStructDef`` for every derived type transitively visible
        from an external module (so a using unit can re-emit the ``struct``
        body its ``extern`` declaration references), and ``module_procs`` maps
        each PUBLIC module procedure (own or re-exported) → its owning module,
        so a converted caller can mangle the call to the native-Fortran
        ``F2C_ABI_MODULE(owner, proc)`` linker symbol.
        """
        converted_paths = {hu.source_file for hu in ctx.hir_units if hu.source_file}
        used_modules: Set[str] = set()

        def _collect(unit) -> None:
            for stmt in getattr(unit, 'body', []):
                if isinstance(stmt, HirUseStmt) and stmt.module_name:
                    used_modules.add(stmt.module_name)
            for child in getattr(unit, 'contains', []):
                _collect(child)

        for hu in ctx.hir_units:
            _collect(hu)

        external_names = {m for m in used_modules if m not in converted_modules}
        if not external_names:
            return {}, {}, {}

        unit_dirs = {os.path.dirname(hu.source_file)
                     for hu in ctx.hir_units if hu.source_file}

        # ── Index every module name → its source file (tier 1 + tier 2) ──
        # Transitive USE resolution must be able to find the OWNING module of
        # a re-exported variable (a_mod does ``use b_mod, only: x`` and a
        # using unit does ``use a_mod, only: x`` → the owner is b_mod).  Walk
        # the same two tiers as the historical search, but record a full
        # module→path map instead of stopping at the first external name hit.
        # ── Two-phase native-module index ──
        # Every native module is derived through Path A in ONE shared context,
        # so a selector whose value is declared in another file still resolves
        # (see _build_native_module_index).  This replaces a per-file scan that
        # could not see across files — the D1 divergence.
        native = {}
        for _roots in (unit_dirs, {os.path.dirname(d) for d in unit_dirs}):
            by_path, module_sources = self._build_native_module_index(
                ctx, _roots, converted_paths)
            for _p, _mods in by_path.items():
                native.setdefault(_p, {})
                for _m, _info in _mods.items():
                    native[_p].setdefault(_m, _info)
            native_sources = module_sources
            if native_sources:
                break
        module_sources: Dict[str, str] = native_sources

        def _scan_cached(path, _ctx, warn=False):
            return native.get(path) or self._scan_module_file(path, _ctx, warn)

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
        memo: Dict[str, tuple] = {}

        def _resolve(mname: str, stack: frozenset) -> tuple:
            if mname in memo:
                return memo[mname]
            if mname in stack:
                memo[mname] = ({}, {}, {})
                return ({}, {}, {})
            path = module_sources.get(mname)
            if not path:
                memo[mname] = ({}, {}, {})
                return ({}, {}, {})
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
            stack = stack | {mname}
            for use in mod_info.get("uses") or []:
                target = (getattr(use, 'module_name', '') or '').lower()
                if not target:
                    continue
                t_exports, t_structs, t_procs = _resolve(target, stack)
                for sname, sdef in t_structs.items():
                    structs.setdefault(sname, sdef)
                for var, info in t_exports.items():
                    if self._use_imports_name(use, var):
                        # ``info`` already carries the owner resolved at the
                        # target — never overwrite it with this intermediate
                        # module's name.
                        exports.setdefault(var, info)
                for pname, owner in t_procs.items():
                    if self._use_imports_name(use, pname):
                        procs.setdefault(pname, owner)
            self._resolve_char_lengths(exports)
            # A MODULE-SCOPE declaration may carry a USE-imported kind
            # selector (REAL(dp)); resolve it against the assembled export
            # set exactly as the members below are.  Ordering matters: the
            # selector's own value must be resolvable first, and
            # ``_resolve_char_lengths`` above may have just supplied it.
            self._resolve_module_var_kinds(exports, flags)
            # A derived-type member may use a USE-imported kind selector
            # (REAL(DOUBLE)); the single-file scanner cannot fold it, but the
            # assembled export set can — the native-module analogue of
            # KindResolutionPass (mirrors ``_resolve_char_lengths`` above).
            self._resolve_struct_kinds(
                structs, mod_info.get("struct_kinds") or {}, exports, flags)
            # A derived-type member may also use a USE-imported CHARACTER
            # length specifier (CHARACTER(LEN=JCARD_LEN)); the assembled
            # export set resolves it the same way — the native-module
            # analogue of CharLenResolutionPass (mirrors
            # ``_resolve_struct_kinds`` above).
            self._resolve_struct_char_lens(
                structs, mod_info.get("struct_char_lens") or {}, exports, flags)
            # Only PUBLIC entities belong to the module's export set — a
            # PRIVATE variable is inaccessible to USE association (F2018
            # 8.4.1.2), so it must never be imported by a bare ``USE`` and
            # shadow a same-named local in the using unit
            # (gap_bare_use_imports_private_var).
            visibility = mod_info.get("visibility") or {}
            exports = {var: info for var, info in exports.items()
                       if visibility.get(var, "public") != "private"}
            memo[mname] = (exports, structs, procs)
            return (exports, structs, procs)

        for mname in external_names:
            exports, structs, procs = _resolve(mname, frozenset())
            result[mname] = exports
            for sname, sdef in structs.items():
                all_structs.setdefault(sname, sdef)
            all_procs.update(procs)
        return result, all_structs, all_procs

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
    def _wrap_ast_dims(element_type, dims) -> "CppArrayType":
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

    @staticmethod
    def _resolve_module_var_kinds(exports: Dict[str, Any], flags) -> None:
        """Rewrite ``cpp_type`` of MODULE-SCOPE variables whose kind selector
        is a symbol.

        A native module may declare ``REAL(dp) :: x`` where ``dp`` is a
        PARAMETER imported via USE from another module.  The single-file
        scanner (``_scan_module_file``) cannot see ``dp``, so it maps the
        declaration with the default width; here the full export set is
        assembled, so the selector resolves to the target PARAMETER's
        ``init_value`` — the same authority ``_resolve_struct_kinds`` uses for
        derived-type MEMBERS, and the same shape as ``_resolve_char_lengths``
        for CHARACTER lengths (the native-module analogue of
        ``KindResolutionPass``).

        Without this, a module-scope declaration kept the default width while
        a member was resolved correctly — the divergence
        ``gap_native_module_scope_kind`` pins, which is invisible in exactly
        the configurations where the default happens to match the selector.
        """
        from src.type_mapping import fortran_to_cpp_type
        from src.ast_nodes import FortranType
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
                except Exception:
                    continue
                if new_type is None:
                    continue
                info["cpp_type"] = new_type
                info["kind_name"] = ""   # resolved — clear the marker
                changed = True

    @staticmethod
    def _resolve_struct_kinds(structs, struct_kinds, exports, flags) -> None:
        """Resolve USE-imported kind selectors in derived-type members.

        A native module may declare ``REAL(DOUBLE) :: x`` inside a ``TYPE``
        block where ``DOUBLE`` is imported via USE.  The single-file scanner
        (``_scan_module_file``) maps such a member to the default-width type
        (``f2c_real``) because it cannot see ``DOUBLE``; here the full export
        set is assembled, so the kind symbol resolves the same way
        ``_resolve_char_lengths`` resolves a CHARACTER length symbol: the
        value is the target PARAMETER's ``init_value`` (the same authority
        ``KindResolutionPass`` reads for converted-module declarations).
        The resolved member is re-mapped with ``derived_type_member_to_cpp_member``
        so the struct body and the converted-module representation lower
        byte-identically.
        """
        from src.ast_nodes import TypeMember as _ASTTypeMember
        for sname, m_map in (struct_kinds or {}).items():
            sdef = structs.get(sname)
            if sdef is None:
                continue
            for member in sdef.members:
                info = m_map.get(member.name)
                if info is None:
                    continue
                kname = info.get("kind_name")
                if not kname:
                    continue
                target = exports.get(kname)
                if target is None:
                    continue
                init = target.get("init_value")
                try:
                    kind = int(init) if init is not None else None
                except (ValueError, TypeError):
                    kind = None
                if not kind:
                    continue
                tm = _ASTTypeMember(
                    name=member.name, var_type=info["var_type"], kind=kind,
                    char_len=info["char_len"], dimension=info["dimension"],
                    initial_value=info["initial_value"],
                    is_pointer=info["is_pointer"],
                    is_allocatable=info["is_allocatable"])
                new_member = derived_type_member_to_cpp_member(tm, flags)
                member.type = new_member.type
                member.array_extents = new_member.array_extents
                member.init = new_member.init

    @staticmethod
    def _resolve_struct_char_lens(structs, struct_char_lens, exports,
                                  flags) -> None:
        """Resolve USE-imported CHARACTER lengths in derived-type members.

        A native module may declare ``CHARACTER(LEN=JCARD_LEN) :: method``
        inside a ``TYPE`` block where ``JCARD_LEN`` is imported via USE.  The
        single-file scanner (``_scan_module_file``) maps such a member to the
        placeholder width (``fstring<1>``) because it cannot see
        ``JCARD_LEN``; here the full export set is assembled, so the length
        symbol resolves the same way ``_resolve_char_lengths`` resolves a
        CHARACTER length symbol: a ``LEN(sym)`` inquiry yields *sym*'s
        CHARACTER length, a bare *sym* yields *sym*'s value (an integer named
        constant), and a specification expression is folded over those
        values.  The resolved member is re-mapped with
        ``derived_type_member_to_cpp_member`` so the struct body and the
        converted-module representation lower byte-identically.
        """
        from src.ast_nodes import TypeMember as _ASTTypeMember
        for sname, m_map in (struct_char_lens or {}).items():
            sdef = structs.get(sname)
            if sdef is None:
                continue
            for member in sdef.members:
                info = m_map.get(member.name)
                if info is None:
                    continue
                length = None
                if info.get("length_expr") is not None:
                    length = ModuleUsePass._eval_export_len_expr(
                        info["length_expr"], exports)
                else:
                    ln = info.get("length_name") or ""
                    target = exports.get(ln) if ln else None
                    if info.get("length_inquiry"):
                        length = ModuleUsePass._char_len(
                            target.get("cpp_type")) \
                            if target is not None else None
                    else:
                        init = target.get("init_value") \
                            if target is not None else None
                        try:
                            length = int(init) if init is not None else None
                        except (ValueError, TypeError):
                            length = None
                if not length or length < 1:
                    continue
                tm = _ASTTypeMember(
                    name=member.name, var_type=info["var_type"],
                    char_len=length, dimension=info["dimension"],
                    initial_value=info["initial_value"],
                    is_pointer=info["is_pointer"],
                    is_allocatable=info["is_allocatable"])
                new_member = derived_type_member_to_cpp_member(tm, flags)
                member.type = new_member.type
                member.array_extents = new_member.array_extents
                member.init = new_member.init

    @staticmethod
    def _char_len(cpp_type) -> Optional[int]:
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
    def _with_char_len(cpp_type, new_len: int) -> CppType:
        """Rewrite a CHARACTER scalar/array type to the given element length.

        Preserves the array shape, replacing only the element type — mirrors
        ``CharLenResolutionPass._retype_symbol`` so the native-module export
        set and converted declarations lower byte-identically.
        """
        new_scalar = CppStringType(length=new_len)
        if isinstance(cpp_type, CppArrayType):
            return CppArrayType(
                element_type=new_scalar,
                extents=list(cpp_type.extents),
                lower_bounds=list(cpp_type.lower_bounds),
                is_c_array=cpp_type.is_c_array,
                is_assumed_size=cpp_type.is_assumed_size,
                is_assumed_shape=cpp_type.is_assumed_shape,
                view_base=cpp_type.view_base,
            )
        return new_scalar

    @staticmethod
    def _eval_export_len_expr(expr, exports: Dict[str, Any]) -> Optional[int]:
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
    def _collect_external_struct_defs(external_module_use, all_structs) -> Dict[str, list]:
        """Collect the derived-type struct bodies each using unit must re-emit.

        ``external_module_use`` maps ``(file_id, unit) → {local → info}``; an
        ``info``'s ``cpp_type`` may be a ``CppNamedType`` naming a derived type
        whose defining module stays native Fortran.  The using unit's ``.h``
        declares ``extern <type> F2C_ABI_MODULE(...)``, so it must also carry
        the ``struct`` body (and, transitively, the bodies of any nested
        derived-type members) — the native module emits no header to include.
        """
        per_file: Dict[str, Dict[str, CppStructDef]] = {}

        def _collect_member_structs(member_type, into, visiting) -> None:
            if isinstance(member_type, CppNamedType):
                _collect(member_type.name, into, visiting)
            elif isinstance(member_type, CppArrayType):
                _collect_member_structs(member_type.element_type, into, visiting)

        def _collect(struct_name: str, into, visiting) -> None:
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

        return {fid: list(structs.values()) for fid, structs in per_file.items()}

    def _build_native_module_index(self, ctx, roots, converted_paths):
        """Derive EVERY native module through Path A, in one shared context.

        Two phases, because a native module's facts are not independent of its
        neighbours:

          Phase 1  parse every native source once, recording which module each
                   file defines (first-wins, so a duplicate module name
                   resolves to the same file the historical search picked);
          Phase 2  lower ALL of those files into ONE HIR context and run
                   Path A's derivation chain over it.

        One shared context is the point.  A selectors' VALUE may live in
        another file (``mod_b`` says ``REAL(dp)`` and ``dp`` is declared in
        ``mod_kinds``), so a per-file derivation cannot resolve it — that was
        the D1 divergence, and the reason a bare ``ast_to_hir`` swap regressed
        it.

        Returns ``(by_path, module_sources)``:
          * ``by_path`` maps a native source path to ``{module -> module_info}``
            in the historical schema, so consumers are unchanged;
          * ``module_sources`` maps module name to the file that defines it.
        """
        from src.lexer.lexer import FortranLexer
        from src.parser.parser import FortranParser

        parsed: Dict[str, list] = {}
        module_sources: Dict[str, str] = {}

        for d in sorted(roots):
            if not d or not os.path.isdir(d):
                continue
            for root, dirs, filenames in os.walk(d):
                dirs.sort()
                for fn in sorted(filenames):
                    path = os.path.join(root, fn)
                    if not is_fortran_file(path) or path in converted_paths:
                        continue
                    if path in parsed:
                        continue
                    try:
                        text = open(path, 'r', errors='replace').read()
                        lexer = FortranLexer(text, path,
                                             free_format=is_free_format(path))
                        units = FortranParser(lexer.tokenize(), path).parse()
                    except Exception:
                        continue
                    parsed[path] = units
                    for u in units:
                        mname = (getattr(u, 'name', '') or '').lower()
                        if mname and mname not in module_sources:
                            module_sources[mname] = path

        # Only the files that WON a module name are lowered, so a duplicate
        # definition cannot enter the shared context and shadow the winner.
        winning = set(module_sources.values())
        by_path = self._derive_native_modules(
            {p: u for p, u in parsed.items() if p in winning}, ctx)
        return by_path, module_sources

    def _derive_native_modules(self, parsed, ctx):
        """Lower every native source into ONE context and derive all modules."""
        from src.passes.ast_to_hir import FortranASTToHIRPass
        from src.passes.kind_resolution import KindResolutionPass
        from src.passes.char_len_resolution import CharLenResolutionPass
        from src.passes.type_decl_pass import TypeDeclPass
        import dataclasses as _dc

        def _to_dict(o):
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
        for _p in (KindResolutionPass(), CharLenResolutionPass()):
            try:
                _p.run(sub, {})
            except Exception:
                pass
        try:
            TypeDeclPass().run(sub, {})
        except Exception:
            pass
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
            for info in module_vars.get(mname, []):
                vname = info.get('name') or ''
                if not vname:
                    continue
                cpp_type = info.get('cpp_type')
                # A PARAMETER is a named constant Fortran inlines (no link
                # symbol), so its value must reach the consumer as a RENDERED
                # C++ LITERAL — never the HIR expression this derivation
                # carries.  ``init_value`` is the same authority the converted
                # path uses (``_hir_param_init_to_cpp``), and its kind is
                # normalized to the DECLARED type for the same reason (see
                # ``_normalize_param_lit_type``).
                is_param = bool(info.get('is_parameter'))
                init_str, lit_type = None, ""
                if is_param:
                    init_str, lit_type = self._hir_param_init_to_cpp(
                        info.get('init_value'))
                    lit_type = self._normalize_param_lit_type(
                        cpp_type, lit_type)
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
            for c in getattr(hu, 'contains', []):
                pname = (getattr(c, 'name', '') or '').lower()
                if not pname:
                    continue
                if self._var_visibility(
                        pname, False, False, hu.private_default,
                        explicit_public, explicit_private) == "private":
                    continue
                procs.append(pname)
            by_file.setdefault(hu.file_id, []).append({
                'name': mname,
                'vars': vars_,
                'uses': uses,
                'structs': structs_by_name,
                'struct_kinds': {},
                'struct_char_lens': {},
                'visibility': {k.lower(): v for k, v in
                               (module_visibility.get(mname) or {}).items()},
                'procs': procs,
            })
        for path, infos in by_file.items():
            by_path[path] = {i['name']: i for i in infos}
        return by_path

    def _scan_module_file(self, path: str, ctx,
                          warn: bool = False) -> Dict[str, Dict[str, Any]]:
        """Derive an unconverted (native) module's facts through Path A.

        A native module stays Fortran, so its declarations never enter
        ``ctx.module_vars`` — but the SAME derivation must still answer what
        they are.  Rather than re-derive them from the raw AST with a parallel
        hand-written walk (which drifted: see the D1/D2 divergences in
        ``docs/phase1_module_survey.md``), this reuses Path A's pipeline on the
        native source:

            lex + parse  ->  ast_to_hir  ->  _collect_module_vars
                                            + TypeDeclPass (structs)

        so there is ONE derivation and the two inputs (converted vs native)
        differ only in emission, never in fact.  The three producer passes are
        the exact ones Path A runs, including the struct production that a
        bare ``ast_to_hir`` call would drop.

        Returns the same ``{module -> module_info}`` schema the historical
        scanner did, so every consumer is unchanged.
        """
        from src.lexer.lexer import FortranLexer
        from src.parser.parser import FortranParser
        from src.passes.ast_to_hir import FortranASTToHIRPass
        from src.passes.kind_resolution import KindResolutionPass
        from src.passes.char_len_resolution import CharLenResolutionPass
        from src.passes.type_decl_pass import TypeDeclPass
        # TEMPORARY: the HIR path cannot yet resolve cross-file selectors
        # (see /tmp/p2/merge_contract.md), so the historical scanner stays in
        # effect until the two-phase index lands.  Keeping the switch here
        # makes the rollout a one-line change and the tree green throughout.
        if os.environ.get('F2C_MODULE_SCAN') != 'hir':
            return self._scan_module_file_ast(path, ctx, warn)
        return self._scan_module_file_via_hir(
            path, ctx, warn, FortranLexer, FortranParser,
            FortranASTToHIRPass, KindResolutionPass, CharLenResolutionPass,
            TypeDeclPass)

    def _scan_module_file_via_hir(self, path, ctx, warn, FortranLexer,
                                  FortranParser, ASTToHIR, KindResolution,
                                  CharLenResolution, TypeDeclPass
                                  ) -> Dict[str, Dict[str, Any]]:
        """Implementation seam for :meth:`_scan_module_file` (testable)."""
        result: Dict[str, Dict[str, Any]] = {}
        try:
            text = open(path, 'r', errors='replace').read()
        except OSError:
            if warn:
                self._dc.warning(
                    "W042", f"could not read external module source "
                            f"'{path}' — its exports degrade to no type info")
            return result
        try:
            lexer = FortranLexer(text, path, free_format=is_free_format(path))
            units = FortranParser(lexer.tokenize(), path).parse()
        except Exception:
            if warn:
                self._dc.warning(
                    "W043", f"could not parse external module source "
                            f"'{path}' — its exports degrade to no type info")
            return result

        # Feed the parsed AST through the SAME bridge Path A uses.
        import dataclasses as _dc

        def _to_dict(o):
            if _dc.is_dataclass(o):
                d = {'__type__': type(o).__name__}
                for f in _dc.fields(o):
                    d[f.name] = _to_dict(getattr(o, f.name))
                return d
            if isinstance(o, (list, tuple)):
                return [_to_dict(x) for x in o]
            return o

        sub = ctx.__class__()
        # The native module's own facts must be derived in the NATIVE ABI
        # layout, not the session's (a struct a module variable is typed by is
        # cross-unit shared and must mirror the Fortran layout).
        sub.mixed_build = True
        try:
            ASTToHIR().run(sub, {'files': [{
                'status': 'ok', 'source_path': path, 'id': path,
                'units': [_to_dict(u) for u in units]}]})
        except Exception:
            if warn:
                self._dc.warning(
                    "W044", f"could not lower external module source "
                            f"'{path}' to HIR — its exports degrade to no "
                            f"type info")
            return result
        if not sub.hir_units:
            return result

        module_vars, module_visibility = self._collect_module_vars(
            sub.hir_units, sub)
        sub.module_vars = module_vars
        # The rest of Path A's chain, in the real pipeline's order: a kind or
        # CHARACTER-length selector is resolved AFTER the module variables are
        # known, from the same global symbol table.  Skipping these leaves
        # every selector at its default width — the D1 divergence, reintroduced
        # by the merge itself.
        for _pass in (KindResolution(), CharLenResolution()):
            try:
                _pass.run(sub, {})
            except Exception:
                if warn:
                    self._dc.warning(
                        "W047", f"could not resolve imported kind/length "
                                f"specifiers for '{path}' — they keep their "
                                f"default width")
        try:
            TypeDeclPass().run(sub, {})
        except Exception:
            if warn:
                self._dc.warning(
                    "W046", f"could not derive derived-type layout for "
                            f"'{path}' — struct exports degrade to none")
        struct_defs = getattr(sub, 'struct_defs', None) or {}

        # ── Normalize into the historical schema ──────────────────────
        # ``struct_defs`` is keyed by file id with a flat list; the consumer
        # expects ``{module -> structs}``.  Every struct is attached to every
        # module in this file: a native module has no header, so the using
        # unit must re-emit whichever structs it references, and a struct
        # defined in this file is reachable from any of its modules.
        flat_structs = [sd for defs in struct_defs.values() for sd in defs]
        structs_by_name = {sd.name.lower(): sd for sd in flat_structs}

        for hu in sub.hir_units:
            if getattr(hu, 'kind', None) is None or \
                    getattr(hu.kind, 'name', '') != 'MODULE':
                continue
            mname = (hu.name or '').lower()
            if not mname:
                continue
            vars_: Dict[str, Dict[str, Any]] = {}
            visibility: Dict[str, str] = {}
            for hu2, info_list in ((hu, module_vars.get(mname, [])),):
                for info in info_list:
                    vname = info.get('name') or ''
                    if not vname:
                        continue
                    vars_[vname] = {
                        'cpp_type': info.get('cpp_type'),
                        'is_parameter': bool(info.get('is_parameter')),
                        'init_value': info.get('init_value'),
                        'lit_type': '',
                        # The kind/length selectors were resolved by the shared
                        # derivation, so no unresolved marker is carried.
                        'kind_name': '',
                        'length_name': '',
                        'length_expr': None,
                        'length_inquiry': False,
                    }
            visibility.update(
                {k.lower(): v for k, v in
                 (module_visibility.get(mname) or {}).items()})
            uses = [st for st in getattr(hu, 'body', [])
                    if isinstance(st, HirUseStmt)]
            procs = [c.name.lower() for c in getattr(hu, 'contains', [])
                     if getattr(c, 'name', '')]
            result[mname] = {
                'vars': vars_,
                'uses': uses,
                'structs': dict(structs_by_name),
                'struct_kinds': {},
                'struct_char_lens': {},
                'visibility': visibility,
                'procs': procs,
            }
        return result

    def _scan_module_file_ast(self, path: str, ctx,
                              warn: bool = False) -> Dict[str, Dict[str, Any]]:
        """HISTORICAL scanner (hand-written AST derivation) — kept for reference.

        Superseded by :meth:`_scan_module_file`, which routes the same native
        source through ``ast_to_hir`` and reuses Path A's derivation.  Retained
        so the merge is a visible, revertible swap rather than a rewrite whose
        behaviour can only be inferred.

        Parse one unconverted Fortran file; return ``{module → module_info}``.

        Each ``module_info`` is ``{"vars": {var → info}, "uses": [UseStmt, ...],
        "structs": ..., "visibility": {var → "public"|"private"}}``.
        Each ``info`` is ``{cpp_type, is_parameter, init_value, lit_type}``;
        for PARAMETER constants ``init_value`` holds the inlined C++ literal
        (``None`` when the initializer is not a scalar literal).  The ``uses``
        list is the module's own USE statements, used by the caller to resolve
        transitive re-exports down to their owning module.  ``visibility`` is
        the per-name PRIVATE/PUBLIC visibility of the module's own
        declarations, resolved by ``_var_visibility`` — the AST analogue of
        ``module_visibility`` in ``_collect_module_vars``.

        ``warn`` enables degradation diagnostics: the directory-tree probe
        (``_index_roots``) keeps silent because it scans unrelated candidate
        files, but when a *needed* module's source is being resolved
        (``_resolve``), a scan failure is a real degradation and is surfaced
        as a WARNING carrying the source path.
        """
        from src.lexer.lexer import FortranLexer
        from src.parser.parser import FortranParser
        from src.ast_nodes import Module as _ASTModule, Declaration as _ASTDeclaration
        from src.ast_nodes import UseStmt as _ASTUse
        from src.ast_nodes import (
            TypeDeclaration as _ASTType, StructureDeclaration as _ASTStructure,
        )

        result: Dict[str, Dict[str, Any]] = {}
        try:
            with open(path, 'r', errors='replace') as f:
                text = f.read()
        except OSError:
            if warn:
                self._dc.warning(
                    "W042", f"could not read external module source "
                            f"'{path}' — its exports degrade to no type info")
            return result
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
                                 compiler=ctx.fortran_compiler, mixed_build=True)
        try:
            lexer = FortranLexer(text, path, free_format=is_free_format(path))
            tokens = lexer.tokenize()
            units = FortranParser(tokens, path).parse()
        except Exception:
            if warn:
                self._dc.warning(
                    "W043", f"could not parse external module source "
                            f"'{path}' — its exports degrade to no type info")
            return result
        for unit in units:
            if not isinstance(unit, _ASTModule):
                continue
            mname = (getattr(unit, 'name', '') or '').lower()
            if not mname:
                continue
            vars_: Dict[str, Any] = {}
            uses: List[Any] = []
            structs: Dict[str, CppStructDef] = {}
            # Unresolved kind selectors (REAL(DOUBLE)) of derived-type members
            # — the single-file scanner cannot fold a USE-imported symbol, so
            # it records the raw member info here and the caller resolves it
            # against the assembled export set (see ``_resolve_struct_kinds``).
            struct_kinds: Dict[str, Dict[str, Dict[str, Any]]] = {}
            # Unresolved CHARACTER length specifiers of derived-type members
            # (``CHARACTER(LEN=JCARD_LEN)``) — the same deferred-resolution
            # contract as ``struct_kinds``, for lengths (see
            # ``_resolve_struct_char_lens``).
            struct_char_lens: Dict[str, Dict[str, Dict[str, Any]]] = {}
            # Per-name PRIVATE/PUBLIC visibility (the AST analogue of the
            # converted-module ``module_visibility`` computed by
            # ``_collect_module_vars``) — the external-module export set
            # must exclude PRIVATE entities, which are inaccessible to USE
            # association (gap_bare_use_imports_private_var).
            default_private = bool(getattr(unit, 'private_default', False))
            explicit_public = {n.lower() for n in
                               getattr(unit, 'public_names', [])}
            explicit_private = {n.lower() for n in
                                getattr(unit, 'private_names', [])}
            visibility: Dict[str, str] = {}
            for stmt in getattr(unit, 'body', []):
                if isinstance(stmt, _ASTUse):
                    uses.append(stmt)
                    continue
                if isinstance(stmt, (_ASTType, _ASTStructure)):
                    try:
                        sdef = self._ast_struct_def_to_cpp(stmt, flags)
                    except Exception:
                        # Same best-effort contract as the variable loop below:
                        # an unmappable member degrades to "no struct" — the
                        # extern declaration then references a bare type name
                        # and fails loudly at C++ compile time, never silently.
                        if warn:
                            self._dc.warning(
                                "W044",
                                f"could not map derived type in external "
                                f"module source '{path}' — degrading to no "
                                f"struct (a bare type name fails loudly at "
                                f"C++ compile time if referenced)")
                        sdef = None
                    if sdef is not None:
                        structs[sdef.name.lower()] = sdef
                        sk = self._ast_struct_kinds(stmt)
                        if sk:
                            struct_kinds[sdef.name.lower()] = sk
                        scl = self._ast_struct_char_lens(stmt)
                        if scl:
                            struct_char_lens[sdef.name.lower()] = scl
                    continue
                if not isinstance(stmt, _ASTDeclaration):
                    continue
                stmt_attrs = [a.upper() for a in getattr(stmt, 'attributes', []) or []]
                for vi in getattr(stmt, 'variables', []):
                    vname = (getattr(vi, 'name', '') or '').lower()
                    if not vname:
                        continue
                    visibility[vname] = self._var_visibility(
                        vname, "PRIVATE" in stmt_attrs, "PUBLIC" in stmt_attrs,
                        default_private, explicit_public, explicit_private)
                    dims = list(getattr(vi, 'dimension', []) or stmt.dimension or [])
                    # Derived-type names are case-insensitive in Fortran, but
                    # the re-emitted C++ struct is lower-cased (see
                    # _ast_struct_def_to_cpp), so normalize the reference here —
                    # the external-module name-resolution analogue of the
                    # case-folding ast_to_hir / symbol_collector / type_decl_pass
                    # do for converted modules.  Without this the extern
                    # declaration names an UPPER-CASE spelling that no struct
                    # defines (gap_derived_type_case_mismatch).
                    var_type = stmt.var_type or ""
                    if var_type.upper().startswith("TYPE(") \
                            and var_type.upper().endswith(")"):
                        # Inner name extraction — no magic indices on the
                        # TYPE(...) spelling.
                        _tname = re.match(r'TYPE\((.*)\)', var_type, re.I)
                        if _tname:
                            var_type = f"TYPE({_tname.group(1).strip().lower()})"
                    try:
                        cpp_type = fortran_to_cpp_type(
                            FortranType.from_decl(var_type, stmt.kind,
                                                  stmt.length, dims,
                                                  deferred=bool(getattr(
                                                      stmt, 'length_deferred', False))),
                            flags)
                    except Exception:
                        if warn:
                            self._dc.warning(
                                "W045",
                                f"could not map external module variable "
                                f"'{vname}' in '{path}' — it degrades to no "
                                f"type info")
                        continue
                    if cpp_type is None or is_void_cpp_type(cpp_type):
                        continue
                    # Deferred-shape (``:`` bounds) module variables are
                    # ALLOCATABLE/POINTER arrays → native-Fortran descriptor.
                    deferred = any(
                        (isinstance(d, str) and d.strip() == ':')
                        or (isinstance(d, (list, tuple)) and ':' in d)
                        for d in dims)
                    # A DERIVED element type comes back from
                    # ``fortran_to_cpp_type`` as a bare scalar (CppNamedType) —
                    # it drops the dimensions entirely, unlike an intrinsic
                    # element type which returns a CppArrayType.  The guard
                    # below would therefore miss and the array shape would be
                    # lost (declaration degrades to a scalar of the element
                    # type; ``size(arr)`` then fails to compile).  Rebuild the
                    # array wrapper first, from the same dimension rules the
                    # scalar path uses, so both element kinds converge on one
                    # representation before the deferred marker is applied.
                    if dims and not isinstance(cpp_type, CppArrayType):
                        cpp_type = ModuleUsePass._wrap_ast_dims(cpp_type, dims)
                    if (deferred and isinstance(cpp_type, CppArrayType)
                            and not cpp_type.is_assumed_shape):
                        cpp_type = CppArrayType(
                            element_type=cpp_type.element_type,
                            extents=list(cpp_type.extents),
                            lower_bounds=list(cpp_type.lower_bounds),
                            is_c_array=cpp_type.is_c_array,
                            is_assumed_size=cpp_type.is_assumed_size,
                            is_assumed_shape=True,
                            view_base=cpp_type.view_base)
                    # A PARAMETER (compile-time) constant emits no link-time
                    # symbol — Fortran inlines it at every use site.  Record
                    # its literal value so lowering can inline it instead of
                    # emitting an extern reference (which would be unresolved).
                    is_param = (getattr(stmt, 'var_type', '') or '').upper() == "PARAMETER" \
                        or "PARAMETER" in stmt_attrs
                    init_str = None
                    lit_type = ""
                    if is_param:
                        init_str, lit_type = self._ast_param_init_to_cpp(
                            getattr(vi, 'initial_value', None))
                        lit_type = self._normalize_param_lit_type(
                            cpp_type, lit_type)
                    # A CHARACTER length specifier the parser could not fold
                    # (a USE-imported named constant, or the target of a
                    # ``LEN()`` inquiry) is carried forward — the single-file
                    # scanner cannot resolve it, but the caller assembles the
                    # transitive export set and resolves it there (the
                    # native-module analogue of CharLenResolutionPass).
                    length_name = (getattr(stmt, 'length_name', '') or '').lower()
                    vars_[vname] = {
                        "cpp_type": cpp_type,
                        # A kind selector that is a SYMBOL the single-file
                        # scanner cannot fold (``REAL(dp)`` with ``dp``
                        # USE-imported).  Carried forward exactly like
                        # ``length_name`` below: the caller assembles the
                        # transitive export set and resolves it there — the
                        # native-module analogue of KindResolutionPass.
                        # Without this a MODULE-SCOPE declaration silently
                        # keeps the default width while a derived-type MEMBER
                        # is resolved, which is the D1 divergence
                        # (gap_native_module_scope_kind).
                        "kind_name": (getattr(stmt, 'kind_name', '') or '').lower(),
                        # Raw inputs the resolver replays once the selector
                        # resolves — the module-scope analogue of the member
                        # fields ``_ast_struct_kinds`` carries.
                        "_var_type": var_type,
                        "_length": getattr(stmt, 'length', 0) or 0,
                        "_dims": dims,
                        "_deferred": bool(getattr(stmt, 'length_deferred', False)),
                        "is_parameter": is_param,
                        "init_value": init_str,
                        "lit_type": lit_type,
                        "length_name": length_name,
                        "length_inquiry": bool(getattr(stmt, 'length_inquiry', False)),
                        "length_expr": getattr(stmt, 'length_expr', None),
                    }
            # Module procedures (CONTAINS subprograms) are callable from a
            # using unit exactly like module variables are referenceable: a
            # native-Fortran module procedure's linker symbol is the
            # Fortran-mangled ``F2C_ABI_MODULE(module, proc)`` symbol, so a
            # converted caller must know the procedure's owning module to
            # mangle the call (gap_char_dummy_shadow_module_array: the
            # CONTAINS dummy shadowed the module array, and the forwarded
            # CALL to the module's own ``callee`` lowered to the bare
            # ``F2C_ABI_PROC`` spelling → ``callee_`` undefined).  PRIVATE
            # module procedures are inaccessible to USE association (F2018
            # 8.4.1.2), so they never enter the export set — the same
            # visibility rule as the variables.
            procs: List[str] = []
            for proc in getattr(unit, 'contains', []):
                pname = (getattr(proc, 'name', '') or '').lower()
                if not pname:
                    continue
                if self._var_visibility(
                        pname, False, False, default_private,
                        explicit_public, explicit_private) == "private":
                    continue
                procs.append(pname)
            result[mname] = {"vars": vars_, "uses": uses, "structs": structs,
                             "struct_kinds": struct_kinds,
                             "struct_char_lens": struct_char_lens,
                             "visibility": visibility, "procs": procs}
        return result

    @staticmethod
    def _ast_struct_char_lens(tdecl) -> Dict[str, Dict[str, Any]]:
        """Collect derived-type members whose CHARACTER length is a symbol.

        The single-file scanner cannot fold a USE-imported length
        (``CHARACTER(LEN=JCARD_LEN)``), so it records every such member's raw
        declaration info here; the caller (``_resolve_struct_char_lens``)
        resolves the length against the assembled export set and re-maps the
        member with ``derived_type_member_to_cpp_member``.  Returns
        ``{member_name → info}`` — empty when no member carries an unresolved
        length symbol.
        """
        lengths: Dict[str, Dict[str, Any]] = {}
        for m in getattr(tdecl, 'members', []) or []:
            ln = (getattr(m, 'length_name', '') or '').lower()
            lx = getattr(m, 'length_expr', None)
            if not ln and lx is None:
                continue
            lengths[(getattr(m, 'name', '') or '').lower()] = {
                "length_name": ln,
                "length_inquiry": bool(getattr(m, 'length_inquiry', False)),
                "length_expr": lx,
                "var_type": getattr(m, 'var_type', ''),
                "char_len": getattr(m, 'char_len', 0),
                "dimension": list(getattr(m, 'dimension', []) or []),
                "initial_value": getattr(m, 'initial_value', None),
                "is_pointer": bool(getattr(m, 'is_pointer', False)),
                "is_allocatable": bool(getattr(m, 'is_allocatable', False)),
            }
        return lengths

    @staticmethod
    def _ast_struct_kinds(tdecl) -> Dict[str, Dict[str, Any]]:
        """Collect derived-type members whose kind selector is a symbol.

        The single-file scanner cannot fold a USE-imported kind (``REAL(DOUBLE)``),
        so it records every such member's raw declaration info here; the
        caller (``_resolve_struct_kinds``) resolves the kind against the
        assembled export set and re-maps the member with
        ``derived_type_member_to_cpp_member``.  Returns ``{member_name →
        info}`` — empty when no member carries an unresolved kind symbol.
        """
        kinds: Dict[str, Dict[str, Any]] = {}
        for m in getattr(tdecl, 'members', []) or []:
            kn = (getattr(m, 'kind_name', '') or '').lower()
            if not kn:
                continue
            kinds[(getattr(m, 'name', '') or '').lower()] = {
                "kind_name": kn,
                "var_type": getattr(m, 'var_type', ''),
                "char_len": getattr(m, 'char_len', 0),
                "dimension": list(getattr(m, 'dimension', []) or []),
                "initial_value": getattr(m, 'initial_value', None),
                "is_pointer": bool(getattr(m, 'is_pointer', False)),
                "is_allocatable": bool(getattr(m, 'is_allocatable', False)),
            }
        return kinds

    @staticmethod
    def _ast_struct_def_to_cpp(tdecl, flags) -> Optional[CppStructDef]:
        """Map an AST ``TYPE``/``STRUCTURE`` block to a ``CppStructDef``.

        The member mapping is shared with ``TypeDeclPass`` (converted modules)
        via ``derived_type_member_to_cpp_member``: a ``TypeMember`` and a
        ``HirStructureMember`` carry the same fields, so the native-Fortran and
        converted representations of a derived type lower byte-identically.
        """
        name = (getattr(tdecl, 'name', '') or '').lower()
        if not name:
            return None
        members = [
            derived_type_member_to_cpp_member(m, flags)
            for m in (getattr(tdecl, 'members', []) or [])
        ]
        return CppStructDef(name=name, members=members)

    def _build_converted_module_exports(self, h_units, module_vars,
                                        external_module_vars,
                                        module_visibility) -> dict:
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

            # Entities re-exported via USE → keep the owner resolved
            # upstream (never overwrite it with this intermediate module).
            # Collected BEFORE the own-declaration pass so a module's own
            # PARAMETER initializer can reference a USE-imported constant
            # (use association makes it visible, F2018 8.4.1.2) — the
            # cross-module analogue of the same-module chaining below.
            reexports: Dict[str, dict] = {}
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
                for var, info in t_exports.items():
                    if info is None or not self._use_imports_name(stmt, var):
                        continue
                    reexports.setdefault(var, dict(info))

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
                if info.get("is_parameter"):
                    init_str, lit_type = self._hir_param_init_to_cpp(
                        info.get("init_value"), param_values)
                    if init_str is not None:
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

    @staticmethod
    def _use_imports_name(use, var: str) -> bool:
        """True when a USE statement makes ``var`` accessible in the using unit.

        For an ``ONLY:`` list only the listed/renamed original names are
        imported; without ``ONLY`` every public name is imported.  PRIVATE
        visibility is resolved upstream, when a module's export set is
        assembled (``_collect_external_module_vars`` /
        ``_build_converted_module_exports``) — an export set never contains
        a PRIVATE entity, so a bare ``USE`` cannot import one.
        """
        rename_pairs = getattr(use, 'rename_pairs', []) or []
        only_flag = getattr(use, 'only_flag', False)
        if only_flag:
            return var in {orig.lower() for (_local, orig) in rename_pairs}
        return True

    def _ast_param_init_to_cpp(self, init_node) -> Tuple[Optional[str], str]:
        """Render a PARAMETER initializer (AST) to ``(C++ literal, lit_type)``.

        Only scalar literals and simple unary negation are inlined — anything
        more complex (binary expressions, intrinsic calls, array constructors)
        returns ``(None, "")`` so the caller keeps the historical extern path
        (a loud link failure) instead of emitting a wrong constant.
        """
        from src.ast_nodes import Literal as _ASTLiteral, UnaryOp as _ASTUnaryOp
        if init_node is None:
            return None, ""
        if isinstance(init_node, _ASTUnaryOp):
            if (init_node.op or "").strip() != "-":
                return None, ""
            inner_str, lit_type = self._ast_param_init_to_cpp(init_node.operand)
            if inner_str is None or inner_str.startswith("-"):
                return None, ""
            return "-" + inner_str, lit_type
        if not isinstance(init_node, _ASTLiteral):
            return None, ""
        return self._param_init_literal_to_cpp(
            init_node.lit_type, init_node.value)

    def _hir_param_init_to_cpp(self, init_expr,
                               param_values: Optional[Dict[str, str]] = None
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
        definition (``HALF = 1.0D0/TWO``) folds against them.
        """
        if init_expr is None:
            return None, ""
        init_str = resolve_hir_param_expr(init_expr, param_values=param_values)
        if init_str is None:
            return None, ""
        return init_str, self._infer_hir_param_lit_type(init_expr)

    @staticmethod
    def _infer_hir_param_lit_type(expr) -> str:
        """Infer the initializer's own Fortran kind for ABI normalization.

        The DECLARATION's storage type (``cpp_type``) is the semantic
        authority for a named constant's kind (see
        ``_normalize_param_lit_type``); this helper only classifies the
        initializer's own kind so the normalization has a starting point.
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

    @staticmethod
    def _normalize_param_lit_type(cpp_type, lit_type: str) -> str:
        """Map a PARAMETER's inlined-literal kind to its DECLARED storage type.

        A named constant's storage is its declaration's ``cpp_type``, not the
        initializer literal's own kind: ``REAL*8, PARAMETER :: ONE = 1.0D0``
        declares an 8-byte constant, but the ``1.0D0`` literal is a DOUBLE
        PRECISION value (16 bytes under gfortran -r8).  Inlining with the
        literal kind (``lit_type="DOUBLE"``) widens the ABI temporary to
        ``f2c_double`` (16B) while a REAL*8 dummy reads ``f2c_r8`` (8B) —
        the high bytes are garbage (gap_module_const_scalar_arg i8 DIFF).
        The declaration is the semantic authority for the constant's
        storage; the literal kind only selects the C++ literal text.
        """
        if isinstance(cpp_type, CppFundamentalType):
            if cpp_type.name == REAL8_CPP_TYPE:
                return "REAL"
            if cpp_type.name == DOUBLE_CPP_TYPE:
                return "DOUBLE"
        return lit_type

    def _use_imported_names(self, stmt, mod_vars, visibility) -> tuple:
        """Compute imported names and rename updates for one USE statement."""
        rename_pairs = stmt.rename_pairs

        def _is_public(mv_name: str) -> bool:
            return visibility.get(mv_name, "public") != "private"

        imported = []
        rename_updates = {}
        if stmt.only_flag and rename_pairs:
            local_to_orig = dict(rename_pairs)
            only_names = set(local_to_orig.values())
            rename_updates = local_to_orig
            if not mod_vars:
                # The defining module is external (not among the converted
                # HIR units), so its variable list and PRIVATE visibility are
                # unavailable.  The ONLY-list itself is the authoritative
                # statement of what this unit imports: record every local name
                # so lowering can emit an extern declaration instead of a bare
                # reference.
                imported = list(local_to_orig.keys())
            else:
                for mv in mod_vars:
                    if not _is_public(mv["name"]):
                        continue
                    if mv["name"] in only_names:
                        imported.append(mv["name"])
                    for local_n, orig_n in local_to_orig.items():
                        if orig_n == mv["name"] and local_n not in imported:
                            imported.append(local_n)
        elif rename_pairs:
            imported = [mv["name"] for mv in mod_vars
                        if _is_public(mv["name"])]
            for lname, oname in rename_pairs:
                if lname not in imported:
                    imported.append(lname)
                rename_updates[lname] = oname
        else:
            imported = [mv["name"] for mv in mod_vars
                        if _is_public(mv["name"])]
        return imported, rename_updates

    def _detect_use_cycles(self, h_units) -> List[List[str]]:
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
