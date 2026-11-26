"""
Pass infrastructure for alforce.

Each pass is a self-contained transformation that consumes a
specific input representation and produces a specific output.
Passes are composed into a lowering pipeline:

    Fortran AST (dict) → [HIR passes] → HIR → [Lowering passes] → CppIR → emit

Pass design rules:
  1. Stateless: a pass may cache computations internally but MUST NOT
     rely on mutable state persisting across invocations.
  2. Single responsibility: each pass does ONE thing.
  3. Explicit I/O: input and output types are declared.
  4. Idempotent: running the same pass twice on the same input produces
     the same output.
  5. Diagnostics: errors/warnings go to a ``DiagnosticCollector``.

Usage::

    from src.passes import Pass, PassContext, PassResult

    class MyPass(Pass):
        name = "my-pass"
        input_type = dict   # Fortran AST (parse.json format)
        output_type = HirUnit

        def run(self, ctx: PassContext, input_data: dict) -> PassResult:
            ...
"""

from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Type, TYPE_CHECKING

from src.diagnostics import DiagnosticCollector
from src.symbol_table import ScopedSymbolTable
from src.compile_commands import FileCompileFlags


@dataclass(frozen=True)
class DefSite:
    """One place a name is defined: which file, and what kind of symbol.

    ``func_def_file`` maps a name to the SET of these, because a name may be
    defined in several files and only the consumer knows which one it wants.
    The map used to be ``{name: file_id}`` — one file, last writer wins —
    which cannot express "two files define it"; the four error families that
    came out of that collapsing are listed at ``CrossFileMapPass.run``.

    ``module_child`` says the definition is a subprogram of a MODULE
    (``CONTAINS``), so its linkage name is the module-mangled one
    (``__la_xisnan_MOD_disnan``) and NOT the plain external (``disnan_``).
    A caller that wrote ``EXTERNAL DISNAN`` — no ``USE`` — calls the latter,
    so a module child is the wrong definer to resolve such a call to.
    """
    file_id: str
    module_child: bool = False
    # For a MODULE's CONTAINS subprogram, which module it belongs to — the
    # unit a caller must ``USE`` for this definition to be the one its call
    # binds to.  Decides between same-named definers: ``SISNAN`` is a top-level
    # external in ``SRC/sisnan.f`` AND a ``LA_XISNAN`` module procedure, and a
    # caller that wrote ``use LA_XISNAN`` wants the module-mangled one.
    owner_module: str = ""


def _hir_unit_to_dict(hu: HirUnit) -> Dict[str, Any]:
    """Serialize one HirUnit (and nested nodes) to a JSON-compatible dict.

    Generic dataclass walk — the HIR layer has no ``to_dict`` of its own, so
    the debug snapshot uses the same recursive strategy as CppIR's
    ``_dataclass_to_dict`` (audit 3.11).
    """
    from dataclasses import fields, is_dataclass

    def _conv(node: Any) -> Any:
        if is_dataclass(node):
            result = {"__type__": type(node).__name__}
            for f in fields(node):
                result[f.name] = _conv(getattr(node, f.name))
            return result
        if isinstance(node, list):
            return [_conv(v) for v in node]
        if isinstance(node, dict):
            return {k: _conv(v) for k, v in node.items()}
        if isinstance(node, (str, int, float, bool)) or node is None:
            return node
        return repr(node)

    return _conv(hu)


def _absorb(dst: DiagnosticCollector, src: DiagnosticCollector) -> None:
    """Copy diagnostic records from ``src`` into ``dst``.

    Uses the public ``emit`` interface on ``DiagnosticCollector`` so that
    internal storage representation changes do not break this.
    """
    if src is None or src is dst:
        return
    for d in list(getattr(src, 'diagnostics', []) or []):
        try:
            dst.emit(d)
        except (TypeError, ValueError, AttributeError):
            import sys
            print(f"[WARN] Failed to absorb diagnostic: {d}", file=sys.stderr)

if TYPE_CHECKING:
    # Only names actually used as live annotations belong here.  The string
    # annotation ``array_result_shapes: Dict[str, "CppArrayType"]`` resolves
    # through this import; the former HirUnit/HirSymbol/CppCommonBlock/
    # CppTranslationUnit/FlowUnitInfo entries were referenced only in
    # comments/docstrings (audit round 9 F3).
    from src.cpp_ir.cpp_types import CppArrayType
    from src.hir.nodes import HirUnit


# ═══════════════════════════════════════════════════════════════════
# Pass result
# ═══════════════════════════════════════════════════════════════════

@dataclass
class PassResult:
    """The result of running a pass.

    ``ok`` indicates whether the pass completed successfully.
    On failure, ``diagnostics`` contains error details and
    ``output`` is the best-effort partial result (may be None).
    """
    ok: bool = True
    output: Any = None
    diagnostics: DiagnosticCollector = field(default_factory=DiagnosticCollector)

    @classmethod
    def success(cls, output: Any,
                diagnostics: Optional[DiagnosticCollector] = None) -> 'PassResult':
        return cls(ok=True, output=output,
                   diagnostics=diagnostics or DiagnosticCollector())

    @classmethod
    def failure(cls, diagnostics: DiagnosticCollector,
                partial_output: Any = None) -> 'PassResult':
        return cls(ok=False, output=partial_output, diagnostics=diagnostics)


class PassDependencyError(Exception):
    """Raised when a non-optional pass's ``requires`` are not yet produced.

    Mirrors LLVM's ``getAnalysis`` contract: a pass must declare every ctx
    field it reads in ``requires``, and the pipeline must have produced it
    before the pass runs.  Unmet dependencies are fatal — never warn-and-run.
    """



# ═══════════════════════════════════════════════════════════════════
# Pass context
# ═══════════════════════════════════════════════════════════════════

@dataclass
class PassContext:
    """Shared context available to all passes.

    Carries configuration, cross-file information, and the
    global symbol table that accumulates across passes.

    All fields are explicitly declared — no dynamic ``ctx.xxx = ...``.
    Passes read/write these fields directly; no ``getattr`` needed.
    """

    # ── Compiler flags ──
    int_width: int = 4
    real_width: int = 8
    fortran_compiler: str = "gfortran"
    name_suffix: str = "_"
    fno_automatic: bool = False
    finit_local_zero: bool = False
    source_map: bool = False
    # Per-file compiler flags (``compile_commands.json``).  Key is file_id.
    # Empty means the global flags above apply to every file.
    file_flags: Dict[str, FileCompileFlags] = field(default_factory=dict)

    # ── Session mode (produced by ModuleUsePass) ──
    # Whether this conversion session keeps native Fortran in the executable
    # (no converted PROGRAM unit — a native PROGRAM stays).  In a mixed build
    # every derived-type layout must mirror the Fortran compiler ABI (its
    # ALLOCATABLE components are compiler descriptors, not f2c::arr), and
    # generated units may take Fortran-runtime symbol references.  Single
    # authority for both consumers (TypeDeclPass struct layout, EmitPass
    # F2C_MIXED_BUILD macro).
    mixed_build: bool = False

    # ── Working directory ──
    work_dir: str = ".f2c_work"
    output_dir: str = ".f2c_output"

    # Roots of the source trees this run converts (see src.output_layout).
    # The emitter places each file below the root that contains it; the value
    # is DATA, so a pass never has to know how the roots were discovered
    # (compile database, declared source dirs).
    tree_roots: List[str] = field(default_factory=list)

    # ── Cross-file data (populated by passes) ──
    global_symbols: ScopedSymbolTable = field(default_factory=ScopedSymbolTable)

    # ── Phase 1: AST → HIR ──
    hir_units: List[Any] = field(default_factory=list)  # List[HirUnit]

    # ── Branch-aware M2 bound pipeline artifacts ──
    source_program: Any = None
    source_programs: List[Any] = field(default_factory=list)
    source_file_paths: Dict[Any, str] = field(default_factory=dict)
    source_file_flag_ids: Dict[Any, str] = field(default_factory=dict)
    source_flag_ids_by_path: Dict[str, str] = field(default_factory=dict)
    external_module_file_ids: frozenset[Any] = frozenset()
    source_validated: Any = None
    guard_domain: Any = None
    abi_target: Any = None
    semantic_builder: Any = None
    scopes_collected: Any = None
    declarations_collected: Any = None
    associations_closed: Any = None
    implicit_entities_collected: Any = None
    reference_inventory: Any = None
    collection_ready: Any = None
    solved_program: Any = None
    operation_plan_index: Dict[Any, Any] = field(default_factory=dict)
    call_plan_store: Dict[Any, Any] = field(default_factory=dict)
    write_plan_index: Dict[Any, Any] = field(default_factory=dict)
    planned_program: Any = None
    storage_lifecycle_ready: Any = None
    export_ready: Any = None
    bound_program: Any = None
    bound_validated: Any = None
    cpp_program: Any = None

    # ── Phase 2: Cross-unit analysis ──
    implicit_types: Dict[tuple, Dict[str, Any]] = field(default_factory=dict)
    common_layouts: Dict[str, Dict] = field(default_factory=dict)
    common_blocks_ir: List[Any] = field(default_factory=list)  # List[CppCommonBlock]
    # Per-file COMMON view (analysis output): file_id -> CppCommonBlock list.
    # Produced once by CommonLoweringPass; lowering looks it up instead of
    # re-filtering the global common_blocks_ir per file (LLVM-style).
    file_common_blocks: Dict[str, list] = field(default_factory=dict)
    equiv_groups: Dict[tuple, list] = field(default_factory=dict)
    blockdata_inits: List[dict] = field(default_factory=list)
    type_decls: Dict[tuple, Dict] = field(default_factory=dict)
    struct_defs: Dict[str, list] = field(default_factory=dict)
    interface_map: Dict[str, Any] = field(default_factory=dict)
    bind_c_interface_names: Dict[str, str] = field(default_factory=dict)  # proc → C symbol
    bind_c_interface_params: Dict[str, list] = field(default_factory=dict)  # proc → [(param, cpp_type_str, is_value)]
    bind_c_results: Dict[str, str] = field(default_factory=dict)  # proc → C++ result type (f2c_r8 …)
    entry_info: Dict[tuple, list] = field(default_factory=dict)
    # (file_id, unit_name) → {label: format string}.  The key is the unit
    # ITSELF, not its name: two files routinely define a same-named unit
    # (BLAS TESTING's sblat2.f/sblat3.f both have SCHK1), and a statement
    # label belongs to one executable program unit (F2018 6.2.5).  The inner
    # map is keyed by the integer statement label (see
    # ``LowerContext.format_labels``), not by str — the old ``Dict[str, ...]``
    # annotation was wrong and made the ``LowerContext`` construction at
    # lower_to_cppir._build_lower_ctx_uncached look like an error.
    format_labels: Dict[tuple, Dict[int, str]] = field(default_factory=dict)
    assumed_char_params: Dict[str, list] = field(default_factory=dict)
    assumed_char_returns: Set[str] = field(default_factory=set)
    # fn → the RESULT declaration's CHARACTER length specifier (an HIR
    # expression in the DEFINING unit's scope: ``LEN(s)``, an arithmetic tree
    # over such inquiries, or an integer variable).  The hidden result buffer
    # of a CHARACTER-valued call lives at the CALL SITE, so the caller must
    # render this specifier against the actuals the same call binds to the
    # callee's dummies — the scalar analogue of ``array_result_dims``.
    char_return_len_specs: Dict[str, Any] = field(default_factory=dict)
    # {unit: {dummy: length-spec HIR expr}} — the LEN each CHARACTER dummy's
    # DECLARATION fixes (F2018 8.5.8).  The single authority for both sides
    # of a call: the caller renders it against the actuals, the callee binds
    # its view from it (CharLenPass).
    char_dummy_len_specs: Dict[str, Any] = field(default_factory=dict)
    # {unit: {local_array_name: [HirDim]}} — a callee's OWN array
    # declarations, published so a result-length specifier that names one of
    # them can be resolved at the CALL SITE.  A specifier is written in the
    # callee's scope (F2018 7.5.2), and its leaves are not only dummies: an
    # initialisation expression may use a local array's bounds
    # (``character(lbound(sv2,1)-3) f``), which the caller cannot otherwise
    # evaluate (CharLenPass).
    callee_local_array_dims: Dict[str, Any] = field(default_factory=dict)
    # {unit: {local constant: the file-scope identifier it is PUBLISHED
    # under}} — the companion of ``callee_local_array_dims`` for a leaf that
    # names one of the callee's own PARAMETERs.  Such a constant is scoped to
    # the callee (F2018 19.3.1) while the specifier is evaluated at the call
    # site, so it is emitted at file scope under this identifier and both
    # sides read that one object (CharLenPass).
    callee_local_params: Dict[str, Any] = field(default_factory=dict)
    # {(unit, constant): the identifier above}, for emission: a constant in
    # this table is placed at file scope instead of inside its unit's body.
    hoisted_params: Dict[Tuple[str, str], str] = field(default_factory=dict)
    array_result_functions: Set[str] = field(default_factory=set)
    array_result_shapes: Dict[str, "CppArrayType"] = field(default_factory=dict)  # fn → defining-side result CppArrayType
    array_result_dims: Dict[str, list] = field(default_factory=dict)  # fn → HIR dims of the result (re-renderable in another scope)
    call_arg_counts: Dict[str, int] = field(default_factory=dict)
    call_arg_visible_counts: Dict[str, int] = field(default_factory=dict)
    call_arg_hidden_counts: Dict[str, int] = field(default_factory=dict)
    func_def_file: Dict[str, Set["DefSite"]] = field(default_factory=dict)
    file_id_to_header: Dict[str, str] = field(default_factory=dict)
    file_includes: Dict[str, Dict] = field(default_factory=dict)

    # ── Phase 3: Flow & ABI analysis ──
    flow_info: Dict[str, Any] = field(default_factory=dict)  # Dict[str, FlowUnitInfo]

    # ── Phase 4: Storage & lowering ──
    # (name, cpp_type, init_str, source_file, cpp_name) — cpp_name resolved
    # against the DECLARING unit's scope by ParamCollectPass.
    param_globals: List[tuple] = field(default_factory=list)
    # (file_id, unit_name) → {PARAMETER name → rendered constant}: the
    # program-unit-scoped companion of ``param_globals``.  ``param_globals``
    # is deduplicated per FILE (first wins), so two units of one file that
    # declare same-named PARAMETERs collapse to one entry; a consumer that
    # must fold a constant in the scope of the unit that declared it (the
    # BLOCK DATA DATA fold) reads this table instead (audit round-18 F-3).
    param_values_by_unit: Dict[tuple, Dict[str, str]] = field(default_factory=dict)
    # file_id (os.path.normpath of the source) → list of CppFunction
    # constructors.  BlockdataGenPass (the producer) assigns a ``Dict[str, ...
    # list[CppFunction*]]``; the old ``list`` annotation was wrong and hid both
    # the dict protocol and the key type from the consumer
    # (lower_to_cppir._lower_one_file).
    blockdata_constructors: Dict[str, list] = field(default_factory=dict)
    module_vars: Dict[str, Any] = field(default_factory=dict)
    # (file_id, unit_name) → imported local names.  Was ``Dict[str, Any]``,
    # which is not even a *shape* the producers agree on: ModuleUsePass
    # declares ``Dict[Tuple[str, str], List[str]]`` and every consumer
    # (this file's own units, save_param_pass) keys it by the unit tuple.
    # Annotating the real shape lets ``.get((fid, unit), [])`` type-check.
    module_use_map: Dict[Tuple[str, str], List[str]] = field(default_factory=dict)
    module_proc_map: Dict[str, str] = field(default_factory=dict)  # proc_name_lower → module_name_lower
    _live_source_programs: Dict[str, Any] = field(default_factory=dict)
    _prevalidated_source_programs: Set[int] = field(default_factory=set)
    # module_name_lower → the set of its own CONTAINS procedure names.  The
    # non-flattening companion of ``module_proc_map`` (which keeps one owner
    # per bare name): lets a caller be told whether its OWN module declares a
    # name two modules both export.
    module_proc_members: Dict[str, Set[str]] = field(default_factory=dict)
    module_rename_map: Dict[Tuple[str, str], Dict[str, str]] = field(default_factory=dict)  # (file_id, unit) → {local: original}
    # (file_id, unit) → {declared local derived-type spelling: the name its
    # struct is EMITTED under}.  A derived type's scope is its scoping unit
    # (F2018 19.1), so one file may declare the same spelling in several units
    # and mean several different types; C++ has one global struct namespace, so
    # every definition but the survivor takes a unit-derived name.  This is
    # that map — built once by TypeDeclPass (which emits the structs) and read
    # by DeclResolutionPass, which spells a declaration's ``TYPE(name)`` with
    # it.  Empty for a file that declares no colliding type name.
    local_type_renames: Dict[Tuple[str, str], Dict[str, str]] = field(default_factory=dict)
    # (local_alias, original_name) → the module the alias was imported from.
    # ``module_proc_map`` keys on the ORIGINAL name, which two modules may both
    # export; an alias identifies one of them exactly.
    module_rename_owner: Dict[Tuple[str, str], str] = field(default_factory=dict)
    # module name → the scope key ``(file_id, unit)`` its HIR unit is
    # registered under.  The bridge ``module_rename_owner`` needs: it names a
    # module, while every per-unit table (``local_type_renames`` above all) is
    # keyed by the scope key.  Built once from ``hir_units`` by TypeDeclPass —
    # only MODULE units are indexed, since a USE statement can only name a
    # module (a SUBMODULE is a distinct kind for exactly that reason).
    module_scope_keys: Dict[str, Tuple[str, str]] = field(default_factory=dict)
    # (file_id, unit) → {local procedure spelling → the module whose
    # ``F2C_ABI_MODULE(mod, name)`` symbol it reaches}.  This is the CALLING
    # unit's USE association, which is what Fortran name resolution actually
    # binds: ``module_proc_map`` is flat (one owner per bare name), so with
    # four modules each declaring ``func`` every call reached whichever module
    # won the map (gap_dg_entry_14).  A name two used modules both export is
    # ambiguous (illegal without a rename) and is left out, so the flat map
    # keeps answering for it.
    module_proc_imports: Dict[Tuple[str, str], Dict[str, str]] = field(default_factory=dict)
    module_visibility: Dict[str, Dict[str, str]] = field(default_factory=dict)  # module → {name: "public"|"private"}
    # module_name_lower → {group_name_lower → [member names]}.  A NAMELIST
    # group declared in a module is part of its export set (F2018 8.6.1), so
    # a unit that USE-associates the module resolves the group through this
    # table — the per-unit declaration table cannot answer it.
    namelist_group_modules: Dict[str, Dict[str, List[str]]] = field(default_factory=dict)
    # USE-imported variables whose defining module stays native Fortran:
    # (file_id, unit) → {local_name → {"module": mod, "name": original, "cpp_type": CppType}}
    external_module_use: Dict[Tuple[str, str], Dict[str, Dict]] = field(default_factory=dict)
    # file_id → [CppStructDef] derived-type struct bodies a using unit must
    # re-emit in its own .h because the defining module stays native Fortran.
    external_struct_defs: Dict[str, list] = field(default_factory=dict)
    # ── Memoised derived-type member tables (see lower_to_cppir) ──
    #
    # ``_pointer_member_table`` / ``_alloc_member_table`` fold
    # ``{type: {member: bool}}`` from ``hir_units`` by walking every unit
    # body.  Both are consulted while building a LowerContext, and that
    # context is rebuilt at every unit / ENTRY / label-copy boundary — so
    # without a memo their walk ran once per rebuilt context over the whole
    # corpus.  Measured on NASTRAN-95: 1232 walks, 19.3M nodes visited, 83%
    # of the lowering pass, and the conversion's whole superlinear growth.
    #
    # They live HERE rather than on the pass because this is the object whose
    # lifetime IS one conversion.  Declared (not set from elsewhere) so the
    # attribute's existence is checkable; None means "not computed yet".
    _struct_pointer_members_cache: Optional[Dict[str, Dict[str, bool]]] = None
    _struct_alloc_members_cache: Optional[Dict[str, Dict[str, bool]]] = None
    # proc_name_lower → {"params": [HirParam], "return_type": CppType} for the
    # PUBLIC procedures of NATIVE (unconverted) modules.  ModuleUsePass derives
    # them (the modules are not in ``hir_units``, so nothing else can);
    # CalleeSignaturePass — the producer of ``callee_signatures`` — merges them
    # into that authority so a converted caller sees a native module
    # procedure's signature exactly as it sees a converted one's.
    external_module_proc_sigs: Dict[str, dict] = field(default_factory=dict)
    callee_signatures: Dict[str, Any] = field(default_factory=dict)  # callee_name_lower → {params, ...}
    entry_names: Set[str] = field(default_factory=set)  # subroutine ENTRY point names
    # interface procedure name → [is_descriptor] per dummy, in dummy-argument
    # order.  An interface body IS the declared procedure (F2018 15.4.3), so
    # this is where the dummies of a ``PROCEDURE(iface) :: name`` callee are
    # declared; a call through that dummy reads the descriptor decision from
    # here (``hir.iface_dummies`` owns the walk and the predicate).
    iface_descriptor_dummies: Dict[str, list] = field(default_factory=dict)
    #: ``"write(formatted)"`` / ``"read(formatted)"`` → the specific a
    #: module-level INTERFACE block names.  Defined I/O has two declaration
    #: forms: a type-bound ``generic`` (in ``struct_bindings``) and a
    #: module-level ``interface write(formatted) / module procedure s``,
    #: which is this table.  Produced by ``hir.iface_result_shape.
    #: defined_io_interface_specifics`` — one traversal, both consumers
    #: (declaration resolution and lowering) read it.
    defined_io_interface: Dict[str, str] = field(default_factory=dict)
    # interface procedure name → its RESULT type text.  Same authority and
    # same walk (``hir.iface_dummies.interface_return_types``): a call through
    # a ``PROCEDURE(iface)`` dummy reads its result type here.
    iface_return_types: Dict[str, str] = field(default_factory=dict)
    # (file_id, unit) → {procedure name: RESULT CppType} for the unit's
    # ``PROCEDURE`` declarations.  A procedure entity's own ``cpp_type`` is
    # its STORAGE (a code address); what a CALL through it returns is this,
    # TypeDeclPass's answer from the interface or the declaration type-spec
    # (``procedure(character(len=5)), pointer :: pp``).
    proc_result_types: Dict[Tuple[str, str], Dict[str, Any]] = field(
        default_factory=dict)
    # interface procedure name → [(dummy, declared type text, rank)].  What a
    # call through a ``procedure(iface)`` dummy binds each actual by.
    iface_param_types: Dict[str, List[Tuple[str, str, int, bool, list]]] = field(
        default_factory=dict)

    # ── Derived analysis results (pre-computed by passes) ──
    cray_pointer_names: Set[str] = field(default_factory=set)  # pointee-carrying pointer var names
    cray_pointee_names: Set[str] = field(default_factory=set)  # pointee var names (project-wide)
    cray_ptr_to_pointees: Dict[str, Set[str]] = field(default_factory=dict)  # pointer → {pointee names}
    # (unit_lower, pointer_lower) → {pointee names}.  The same relation with
    # the DECLARING unit kept, because a POINTER statement introduces its
    # pointee into that unit and nowhere else (R853) — the project-wide map
    # above cannot answer "does THIS unit have this pointee".
    cray_ptr_to_pointees_by_unit: Dict[tuple, Set[str]] = field(default_factory=dict)

    # ── Internal fields (_ prefix: implementation detail) ──
    _cray_pointer_map: Dict[tuple, str] = field(default_factory=dict)
    _cpp_units: List[Any] = field(default_factory=list)  # List[CppTranslationUnit]
    _shared_headers: Dict[str, str] = field(default_factory=dict)
    _emitted: Dict[str, Dict] = field(default_factory=dict)
    _lower_errors: List[tuple] = field(default_factory=list)
    _external_fwd_decls: Dict[str, list] = field(default_factory=dict)
    _common_data_init: Any = None
    _local_data_inits: Dict[str, Any] = field(default_factory=dict)
    # DATA init for EQUIVALENCE group members (lowercased Fortran name →
    # rendered C++ value).  These initialize the shared ``_f2c_equiv_*``
    # storage buffer statically instead of as a runtime assignment, so the
    # value is present even when only an ENTRY point of the unit is called.
    _equiv_data_inits: Dict[str, Any] = field(default_factory=dict)
    # Array DATA initializer values, grouped per unit (unit name →
    # array name → {0-based flat storage position: rendered C++ value}).
    # Populated by LowerToCppIRPass from HIR DATA statements so SAVE-hoisted
    # arrays can be statically initialized.  Per-unit grouping is required:
    # a plain name-to-values map would let a same-named array in another
    # unit (e.g. DATA-initialized `nums` in both the PROGRAM and a called
    # SUBROUTINE) overwrite the values of the hoisted file-scope array.
    _array_data_inits: Dict[str, Dict[str, Dict[int, str]]] = field(default_factory=dict)

    # ── AST lifecycle — once HIR is ready, the raw dict AST must die ──

    def _purge_ast_after_hir_conversion(self) -> None:
        """Destroy the raw AST dict after HIR is complete.

        ╔══════════════════════════════════════════════════════════════════════╗
        ║  Once HIR (ctx.hir_units) is populated, the raw dict AST must be   ║
        ║  discarded.  ALL subsequent analysis must operate on HIR or the    ║
        ║  context fields derived from it.  Keeping the AST alive creates    ║
        ║  a dual-representation anti-pattern where passes can silently      ║
        ║  bypass HIR, leading to inconsistencies when the two              ║
        ║  representations drift.                                           ║
        ║                                                                    ║
        ║  This method bears an intentionally verbose, self-documenting     ║
        ║  name so that any future agent or developer encountering the      ║
        ║  purge understands WHY the AST was removed — and does NOT         ║
        ║  attempt to restore it without first migrating the consumer       ║
        ║  to HIR.                                                          ║
        ╚══════════════════════════════════════════════════════════════════════╝
        """
        # The purge-once semantics are driven by the pass index in
        # _maybe_purge_ast; this method is kept as the named, self-documenting
        # point where the raw AST is declared dead.
        pass

    @classmethod
    def from_config(cls, config: dict) -> 'PassContext':
        """Create a PassContext from a config dict."""
        return cls(
            int_width=config.get("int_width", 4),
            real_width=config.get("real_width", 4),
            fortran_compiler=config.get("fortran_compiler", "gfortran"),
            name_suffix=config.get("name_suffix", "_"),
            fno_automatic=config.get("saveall", False),
            finit_local_zero=config.get("finit_local_zero", False),
            source_map=config.get("source_map", False),
        )


def flags_for_file(ctx: PassContext, file_id: str, source_path: str = "") -> FileCompileFlags:
    """Return effective conversion flags for one parse-result file.

    Resolves the per-file ``ctx.file_flags`` entry (populated from
    ``compile_commands.json``) against the global compiler flags, filling
    any unspecified value from the global fallback.

    Lives as a module-level pure function rather than a ``PassContext``
    method so the shared context stays a data container: passes declare
    *data-field* dependencies through ``requires`` / ``produces``, while
    *configuration* resolution (compiler identity, integer/real widths,
    SAVE semantics) sits outside that contract.
    """
    f = ctx.file_flags.get(file_id) if file_id else None
    if f is None and source_path:
        f = ctx.file_flags.get(source_path) or ctx.file_flags.get(Path(source_path).stem)
    if f is None:
        return FileCompileFlags(
            compiler=ctx.fortran_compiler,
            int_width=ctx.int_width,
            real_width=ctx.real_width,
            fno_automatic=ctx.fno_automatic,
            finit_local_zero=ctx.finit_local_zero,
        )
    # fill unspecified values from the global fallback
    return FileCompileFlags(
        compiler=f.compiler or ctx.fortran_compiler,
        int_width=f.int_width or ctx.int_width,
        real_width=f.real_width or ctx.real_width,
        fno_automatic=(f.fno_automatic if f.fno_automatic is not None
                       else ctx.fno_automatic),
        finit_local_zero=(f.finit_local_zero if f.finit_local_zero is not None
                          else ctx.finit_local_zero),
        fixed_format=f.fixed_format,
        include_dirs=list(f.include_dirs),
    )


# ═══════════════════════════════════════════════════════════════════
# Base pass class
# ═══════════════════════════════════════════════════════════════════

class Pass(ABC):
    """Base class for all compiler passes.

    Subclasses must set ``name`` and implement ``run()``.
    ``input_type`` and ``output_type`` are for documentation
    and pipeline validation.

    Dependency metadata (LLVM-style)::

        class MyPass(Pass):
            name = "my-pass"
            requires = {"hir_units", "global_symbols"}     # ctx fields I read
            produces = {"entry_info"}                       # ctx fields I write
            optional = False                                # skip if deps unmet?
    """

    name: str = ""
    description: str = ""
    input_type: Type = object
    output_type: Type = object

    # ── Dependency metadata (LLVM-style) ──
    requires: Set[str] = field(default_factory=set)   # ctx fields this pass reads
    produces: Set[str] = field(default_factory=set)   # ctx fields this pass writes
    optional: bool = False      # If True, skip when dependencies are unmet

    @abstractmethod
    def run(self, ctx: PassContext, input_data: Any) -> PassResult:
        """Execute this pass.

        Args:
            ctx: Shared pass context (flags, symbols, etc.)
            input_data: The input to transform.

        Returns:
            PassResult with the transformed output and diagnostics.
        """
        ...

    def __repr__(self) -> str:
        return f"Pass({self.name})"


# ═══════════════════════════════════════════════════════════════════
# Pass pipeline (sequencer)
# ═══════════════════════════════════════════════════════════════════

@dataclass
class PassPipeline:
    """A linear sequence of passes with dependency validation.

    Executes passes in order.  If a pass fails, subsequent passes
    are skipped (fail-fast by default).

    Dependency validation (LLVM-style):
      - Passes declare ``requires`` (names of passes that must run before).
      - ``validate()`` checks that all dependencies are satisfied.
      - ``run()`` warns if a pass with unmet ``requires`` is encountered
        and skips it if ``optional=True``.

    Usage::

        pipeline = PassPipeline([
            SymbolCollectorPass(),
            ImplicitResolverPass(),
            CommonLayoutPass(),
            LowerToCppIRPass(),
        ])
        result = pipeline.run(ctx, ast_dict)
    """

    passes: List[Pass] = field(default_factory=list)
    debug: bool = False
    debug_dir: str = "."
    dump_ir: bool = False  # debug: write full HIR/CppIR JSON, not just len counts
    # ── Pass-level execution control (audit C2 / LLVM opt bisect) ──
    stop_after: Optional[str] = None    # run this named pass, then stop
    pass_filter: Optional[str] = None   # substring; only run matching passes
    bisect_limit: Optional[int] = None  # stop after this many executed passes

    # ── AST lifecycle ──
    # After Phase 1 (AST→HIR) completes, the raw AST dict must be destroyed.
    # Set this to the number of Phase 1 passes (currently 8) to enable.
    purge_ast_after_n_passes: int = 0  # 0 = disabled

    # ── Pass timing ──
    # Per-pass wall time, collected only when asked for.  Default off so a
    # normal run pays nothing (two clock reads per pass) and prints nothing.
    # Set by ``--time-passes``, or by ``F2C_TIME_PASSES=1`` so a caller that
    # cannot pass an argument (the e2e/edd path builds its own pipeline)
    # still gets the measurement.
    #
    # Why it exists: the LAPACK corpus (2339 files) spends minutes in
    # ``transpile`` with NO output at all — the step writes its files only at
    # the end — so "which pass is the time going to" was unanswerable, and a
    # parallelisation plan for the step had no profile to target.  Measured
    # on the format matrix's own conversion, the whole pipeline is one
    # sequential walk over a SHARED PassContext, which is also why the step
    # cannot be parallelised per file the way step3_parse is.
    time_passes: bool = False
    # (name, seconds, n_units) per executed pass, in run order.
    _pass_times: list = field(default_factory=list, repr=False)

    # ── Internal tracking ──
    _completed: set = field(default_factory=set, repr=False)
    _produced: set = field(default_factory=set, repr=False)  # ctx fields produced so far

    def add(self, p: Pass) -> None:
        self.passes.append(p)

    def run(self, ctx: PassContext, initial_input: Any,
            fail_fast: bool = True) -> PassResult:
        """Execute all passes in sequence.

        Before running, validates dependency declarations.
        During execution, tracks produced ctx fields and warns/skips
        when dependencies are unmet.

        Args:
            ctx: Shared context.
            initial_input: The initial input for the first pass.
            fail_fast: If True, stop at the first failing pass.

        Returns:
            The final PassResult.
        """
        # ── Validate dependencies before running ──
        dep_errors = self._validate_deps()
        if dep_errors:
            dc = DiagnosticCollector()
            for e in dep_errors:
                dc.error("E060", f"PassPipeline dependency issue: {e}")
            return PassResult.failure(dc, partial_output=initial_input)

        self._completed = set()
        self._produced = {"parse_result"}  # initial input is always available
        data = initial_input
        agg_dc = DiagnosticCollector()
        ran = 0
        for i, p in enumerate(self.passes):
            if self.pass_filter and self.pass_filter not in p.name:
                continue
            try:
                if not self._dependency_gate(p):
                    continue
            except PassDependencyError as e:
                dc = DiagnosticCollector()
                dc.error("E060", str(e))
                return PassResult.failure(dc, partial_output=data)
            if self.debug:
                self._dump_debug_snapshot(p.name, i, ctx, data, self.dump_ir)
            if self.time_passes:
                import sys
                import time
                # Announce BEFORE running: a pass that takes minutes (LAPACK's
                # whole-corpus run) otherwise gives no sign of where it is.
                print(f"  [pass] {p.name} ...", file=sys.stderr, flush=True)
                t0 = time.perf_counter()
            result = p.run(ctx, data)
            if self.time_passes:
                dt = time.perf_counter() - t0
                self._pass_times.append((p.name, dt))
                print(f"  [pass] {p.name} {dt:.2f}s", file=sys.stderr,
                      flush=True)
            if result.diagnostics is not None:
                _absorb(agg_dc, result.diagnostics)
            if not result.ok and fail_fast:
                return result
            self._completed.add(p.name)
            self._produced.update(p.produces)
            data = self._maybe_purge_ast(i, ctx, result.output)
            ran += 1
            if self.stop_after and p.name == self.stop_after:
                break
            if self.bisect_limit is not None and ran >= self.bisect_limit:
                break
        if self.time_passes:
            self._report_pass_times()
        if agg_dc.has_errors:
            return PassResult.failure(agg_dc, partial_output=data)
        return PassResult.success(data, diagnostics=agg_dc)

    def _report_pass_times(self) -> None:
        """Print the per-pass breakdown, slowest first.

        The tail is what a reader wants: one pass usually dominates, and
        knowing which is the difference between optimising it and
        parallelising the step (which the shared PassContext forbids).
        """
        import sys
        total = sum(dt for _n, dt in self._pass_times)
        # Percentages against a zero total would divide by zero on an empty
        # pass list; the guard is on the total, not on len(), so a list of
        # very fast passes still reports honest sub-millisecond numbers.
        denom = total if total > 0 else 1.0
        print(f"\n  [pass-times] {len(self._pass_times)} passes, "
              f"{total * 1000:.1f} ms total", file=sys.stderr)
        for name, dt in sorted(self._pass_times, key=lambda t: -t[1])[:12]:
            print(f"      {dt * 1000:9.2f} ms  {100 * dt / denom:5.1f}%  {name}",
                  file=sys.stderr)
        sys.stderr.flush()

    def _dependency_gate(self, p: Pass) -> bool:
        """Gate a pass on its ``requires``; True when the pass may run.

        Unmet deps on a non-optional pass are fatal (``PassDependencyError``,
        LLVM-style hard assertion).  Optional passes are skipped with a
        stderr note.
        """
        import sys
        unmet = self._unmet_deps(p)
        if not unmet:
            return True
        if p.optional:
            print(f"[SKIP] {p.name} (unmet deps: {', '.join(sorted(unmet))})",
                  file=sys.stderr)
            return False
        if self.pass_filter:
            # Debug mode (audit C2): the user explicitly filtered the pass
            # list, so a missing producer from a filtered-out pass is
            # expected.  Warn and continue (LLVM `opt`-style) instead of
            # failing — the hard gate remains the production contract.
            print(f"[WARN] {p.name} running with unmet deps (pass-filter "
                  f"active): {', '.join(sorted(unmet))}", file=sys.stderr)
            return True
        raise PassDependencyError(
            f"{p.name} requires ctx fields not produced by any earlier pass: "
            f"{', '.join(sorted(unmet))}")

    def _maybe_purge_ast(self, i: int, ctx: PassContext, data: Any) -> Any:
        """Destroy the raw AST after the HIR bridge pass (Phase 2+ uses ctx)."""
        if self.purge_ast_after_n_passes \
                and i == self.purge_ast_after_n_passes - 1:
            ctx._purge_ast_after_hir_conversion()
            return None  # AST consumed; Phase 2+ passes MUST use ctx.hir_units
        return data

    def _unmet_deps(self, p: Pass) -> Set[str]:
        """Return set of required ctx fields that have not yet been produced."""
        return p.requires - self._produced

    def _validate_deps(self) -> List[str]:
        """Check that all declared dependencies are produced by some pass.

        Returns a list of error messages (empty = valid).
        """
        errors = []
        # Collect all fields produced by any pass in the pipeline
        all_produced: Set[str] = {"parse_result"}  # initial input
        for p in self.passes:
            all_produced.update(p.produces)

        for p in self.passes:
            missing = p.requires - all_produced
            for _miss in sorted(missing):
                errors.append(
                    f"{p.name}: requires '{_miss}' which no pass produces"
                )

        # ── Check topological ordering: at least one producer must run before consumer ──
        # Build index map: field → first index that produces it (satisfies dependency)
        first_producer: Dict[str, int] = {}
        for i, p in enumerate(self.passes):
            for f in p.produces:
                if f not in first_producer:
                    first_producer[f] = i
        for i, p in enumerate(self.passes):
            for f in p.requires:
                prod_idx = first_producer.get(f)
                if prod_idx is not None and prod_idx > i:
                    errors.append(
                        f"{p.name}: requires '{f}' first produced by pass at index {prod_idx}, "
                        f"but {p.name} runs at index {i} (all producers run AFTER)"
                    )

        return errors

    def _dump_debug_snapshot(self, pass_name: str, idx: int,
                             ctx: PassContext, data: Any,
                             full_ir: bool = False) -> None:
        """Dump intermediate JSON snapshot for debugging.

        With ``full_ir`` the HIR/CppIR trees are serialized completely
        (``CppStatement.to_dict`` / dataclass walk) so ``--dump-ir`` can be
        diffed across builds (audit 3.11); otherwise only ctx field length
        summaries are written (the historical lightweight form).
        """
        import json
        import os
        os.makedirs(self.debug_dir, exist_ok=True)
        fname = f"pass_{idx:02d}_{pass_name}.json"
        fpath = os.path.join(self.debug_dir, fname)
        # Collect dumpable ctx attributes (summary counts, not full data).
        # Values are heterogeneous: a short rendered summary string for
        # containers, the raw value for a numeric ctx flag.
        ctx_summary: Dict[str, object] = {}
        for key in sorted(dir(ctx)):
            if key.startswith('__'):
                continue
            val = getattr(ctx, key, None)
            if val is None or callable(val):
                continue
            if isinstance(val, dict):
                ctx_summary[key] = f"<dict len={len(val)}>"
            elif isinstance(val, list):
                ctx_summary[key] = f"<list len={len(val)}>"
            elif isinstance(val, (str, int, float, bool)):
                ctx_summary[key] = val
            else:
                ctx_summary[key] = f"<{type(val).__name__}>"
        hir: List[Any]
        cpp_ir: List[Any]
        if full_ir:
            hir = [_hir_unit_to_dict(u) for u in (ctx.hir_units or [])]
            from src.cpp_ir.nodes import _dataclass_to_dict as _cpp_to_dict
            cpp_ir = []
            for tu in (ctx._cpp_units or []):
                cpp_ir.append(_cpp_to_dict(tu))
        else:
            hir = [repr(u) for u in (ctx.hir_units or [])]
            cpp_ir = [repr(u) for u in (ctx._cpp_units or [])]
        dump = {
            "pass": pass_name,
            "index": idx,
            "ctx": ctx_summary,
            "hir": hir,
            "cpp_ir": cpp_ir,
        }
        try:
            with open(fpath, 'w') as f:
                json.dump(dump, f, indent=2, default=str)
        except (OSError, TypeError, ValueError) as e:
            import sys
            print(f"[WARN] Failed to write debug snapshot {fpath}: {e}", file=sys.stderr)
