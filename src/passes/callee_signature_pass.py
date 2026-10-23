"""
CalleeSignaturePass — pre-compute callable target metadata for lowering.

Lowering used to traverse all HIR units to find callee parameter types and
ENTRY point info.  This pass pre-computes those into context fields so
lowering can do simple dict lookups.

Populates::
    ctx.callee_signatures  — {name_lower: {"params": [...], "is_entry": bool,
                               "is_contained": bool, "kind": HirUnitKind,
                               "result_name": str}}
    ctx.entry_names         — Set[str] of all ENTRY point names (subroutines)

``result_name`` is the unit's RESULT-clause name (lowercased), empty when it
has none.  A consumer that must name the unit's result variable — the
lowering's ``_ret_`` mapping does, for a result reached through host
association — cannot recover it from the KEY, because the key is the
procedure's name: ``function f(x) result(res)`` is registered under ``f``
while the result variable is ``res``.
"""

from __future__ import annotations
from typing import Any, Dict, List, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector
from src.hir.nodes import HirParam, HirUnit, HirUnitKind, HirCall, HirStmt
from src.passes.hir_utils import CONSTRUCT_BODY_ATTRS


# Nested body lists come from the shared authority (round-21 audit, H-6):
# the private list had `cases` but not `default_body`/`elsewhere`, so a CALL
# in a CASE DEFAULT block skipped the C001/C002 arity check.
_STMT_BODY_ATTRS = CONSTRUCT_BODY_ATTRS


class CalleeSignaturePass(Pass):
    """Pre-compute callee signature data for lowering."""

    name = "callee-signature"
    description = "Pre-compute callee parameter types for lowering"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "external_module_proc_sigs"}
    produces: Set[str] = {"callee_signatures", "entry_names"}

    @staticmethod
    def _visible_params(params: List[HirParam]) -> list:
        """Strip alternate-return placeholders from a callee param list.

        ``HirParam(is_alternate_return=True)`` occupies a position in the
        callee's declaration (``SUBROUTINE FOO (*,A,B)``) but never in a
        call site: ``HirCall.args`` holds only the real actuals and stores
        alternate-return labels separately.  callee_signatures is the
        authority consumers index by call-site argument position
        (CallABIClassifierPass char/ac indexes, call_hir, expr_hir), so
        the registered params must line up 1:1 with call-site actuals —
        otherwise every index is off by one and an INTEGER literal actual
        (e.g. the 8 for N in NASTRAN-95 mis/ffread.f CALL K82FP
        (*3100,SAVE(KK),8,RC(KK),INT)) is misread as the CHARACTER dummy's
        hidden length slot.
        """
        return [hp for hp in params if not hp.is_alternate_return]

    @classmethod
    def _sig_record(cls, params: list, return_type: Any,
                    result_name: str = "", file_id: str = "",
                    kind: Any = None, is_entry: bool = False,
                    is_contained: bool = False,
                    external_module: bool = False,
                    is_elemental: bool = False,
                    module: str = '') -> dict:
        """The ONE shape of a ``callee_signatures`` record.

        Every field a consumer reads is named here, so a new one cannot be
        added at one registration site and forgotten at another — a failure
        mode this file has already been fixed for once (a hand-kept record
        shape in ``_scan_contains`` overwrote the records ``run`` had just
        registered, dropping ``return_type``).  ``result_name`` is the
        RESULT-clause name, which is NOT recoverable from the key: the key is
        the procedure's name (``function f(x) result(res)`` registers under
        ``f``), and the lowering's ``_ret_`` mapping needs the result's own
        name to resolve a unit's result variable reached through host
        association.
        """
        return {
            "params": cls._visible_params(params),
            "is_entry": is_entry,
            "is_contained": is_contained,
            "kind": kind,
            "file_id": file_id,
            "return_type": return_type,
            "result_name": (result_name or "").lower(),
            "external_module": external_module,
            # ELEMENTAL (F2018 R1527): an array actual may be associated with
            # this procedure's SCALAR dummy (15.5.2.4), so a generic whose
            # specifics are distinguished by rank must not refuse it on a
            # rank mismatch.  Recorded from the unit's own header by the one
            # registration site that sees it.
            "is_elemental": is_elemental,
            # The module this procedure belongs to — the OWNER half of its
            # own key, so an index built from this record can be qualified
            # the same way the record itself is.
            "module": (module or '').lower(),
        }

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        callee_signatures: Dict[str, dict] = {}
        entry_names: Set[str] = set()
        dc = DiagnosticCollector()

        for hu in ctx.hir_units:
            # Register the unit itself as a callable
            if hu.name:
                self._register(
                    callee_signatures, getattr(hu, 'module', '') or '',
                    hu.name, self._sig_record(
                        hu.params, hu.return_type,
                        result_name=getattr(hu, 'result_name', ''),
                        file_id=hu.file_id, kind=hu.kind,
                        is_elemental=bool(getattr(hu, 'is_elemental', False)),
                        module=getattr(hu, 'module', '') or ''))

            # Register ENTRY points
            for entry in hu.entries:
                if entry.name:
                    ename = entry.name.lower()
                    # An ENTRY shares the parent unit's result variable, so
                    # the record carries the PARENT's return_type and
                    # RESULT-clause name — the entry's own name is not the
                    # result variable's name.
                    self._register(
                        callee_signatures, getattr(hu, 'module', '') or '',
                        ename, self._sig_record(
                            entry.params, hu.return_type,
                            result_name=getattr(hu, 'result_name', ''),
                            file_id=hu.file_id,
                            kind=HirUnitKind.SUBROUTINE
                            if hu.kind == HirUnitKind.SUBROUTINE
                            else HirUnitKind.FUNCTION,
                            is_entry=True))
                    if hu.kind == HirUnitKind.SUBROUTINE:
                        entry_names.add(ename)

            # Recurse into CONTAINS for ENTRY/contained in modules — the ONE
            # place a CONTAINS child is registered (see _scan_contains).
            self._scan_contains(hu, callee_signatures, entry_names)

            # Audit C1: report call-site arity mismatches against the
            # registered signatures (mixed-build ABI hazards).
            self._check_unit_calls(hu, callee_signatures, dc)
            for child in getattr(hu, 'contains', []):
                self._check_unit_calls(child, callee_signatures, dc)

        self._merge_native_module_sigs(ctx, callee_signatures)
        ctx.callee_signatures = callee_signatures
        ctx.entry_names = entry_names
        return PassResult.success(input_data, diagnostics=dc)

    def _merge_native_module_sigs(self, ctx: PassContext,
                                  callee_signatures: Dict[str, dict]) -> None:
        """Add the signatures of NATIVE (unconverted) modules' procedures.

        ``hir_units`` holds only the units this run converts, so a procedure
        of a module that stays Fortran — the mandatory intermediate state of
        the EDD layering, where a consumer converts while the module declaring
        its type does not — had no entry here at all.  Every consumer of this
        authority then saw an unknown callee: a type-bound reference's result
        type could not be read (the H008 gate rejected the unit), the ABI
        classifier could not wrap the actuals, and the forward-declaration
        pass reserved one slot for the extern.

        ModuleUsePass derived these from the native modules' own sources
        (nothing else can see them) and left them on the context for THIS
        pass to merge, so ``callee_signatures`` keeps its single producer.

        A converted procedure of the same name WINS: the conversion set is
        authoritative wherever it speaks.  ``callee_signatures`` is keyed by
        bare name, so the two entities cannot both be carried here — this is
        the same flat-name limitation ``module_proc_map`` already has, and it
        costs nothing in the case this merge exists for: a type-bound call to
        a NATIVE binding is only reachable while the declaring module is not
        in the conversion set, so no converted procedure of that name is
        present to shadow it.
        """
        for pname, sig in (ctx.external_module_proc_sigs or {}).items():
            if pname in callee_signatures:
                continue
            # Not a unit of THIS conversion: no lowered definition exists in
            # this run, so a consumer asking "is this name defined here"
            # (ForwardDeclPass's fallback-declaration filter) must answer no
            # and emit the extern declaration instead.  The module's own
            # object defines the symbol.  The native module's own source did
            # not publish a RESULT-clause name, so that field stays empty —
            # no result variable of an unconverted unit can be reached by
            # host association from a unit being lowered here.
            callee_signatures[pname] = self._sig_record(
                params=list(sig.get("params") or []),
                return_type=sig.get("return_type"),
                external_module=True)

    def _check_unit_calls(self, hu: HirUnit, callee_signatures: dict,
                          dc: DiagnosticCollector) -> None:
        """Walk HIR statements, warning on call arity mismatches."""
        self._scan_calls(getattr(hu, 'body', []), callee_signatures, dc)

    def _scan_calls(self, body: list, callee_signatures: dict,
                    dc: DiagnosticCollector) -> None:
        """Recursively scan statements for CALL arity mismatches."""
        for stmt in body:
            if not isinstance(stmt, HirStmt):
                continue
            if isinstance(stmt, HirCall):
                callee = stmt.name.lower()
                info = callee_signatures.get(callee)
                if info:
                    declared = len(info["params"])
                    nargs = len(stmt.args)
                    if nargs > declared:
                        dc.warning(
                            "C001",
                            f"call to '{callee}' passes {nargs} argument(s) "
                            f"but its declaration has {declared} — the "
                            f"definition will be padded, which is an ABI "
                            f"hazard in mixed Fortran/C++ builds",
                            location=getattr(stmt, 'source_loc', None))
                    required = sum(
                        1 for p in info["params"]
                        if not p.is_optional and not p.is_alternate_return)
                    if nargs < required:
                        dc.warning(
                            "C002",
                            f"call to '{callee}' passes {nargs} argument(s) "
                            f"but {required} non-optional parameter(s) are "
                            f"declared",
                            location=getattr(stmt, 'source_loc', None))
            for attr in _STMT_BODY_ATTRS:
                nested = getattr(stmt, attr, None)
                if isinstance(nested, list):
                    self._scan_calls(nested, callee_signatures, dc)

    @staticmethod
    def _register(sigs: dict, module: str, name: str, rec: dict) -> None:
        """Publish one record under the FLAT key and, when known, its OWNER.

        The flat key is what every reader that cannot name a caller still
        uses, and it keeps the historical "last registration wins" meaning.
        The owner-qualified key is what ``hir.callee_sig.callee_signature``
        prefers, and it is the ONLY way two modules' same-named procedures
        can both be described: the flat table keeps one of them, so a caller
        in the other module was classified against the wrong dummies
        (measured: gap_dg_optional_absent_10).
        """
        low = name.lower()
        sigs[low] = rec
        if module:
            from src.hir.callee_sig import qualified_key
            sigs.setdefault(qualified_key(module, low), rec)

    def _scan_contains(self, hu: HirUnit, callee_signatures: dict,
                       entry_names: Set[str]) -> None:
        """Register the callables *hu* CONTAINS, recursively.

        A record carries the SAME fields ``run`` writes for a top-level unit,
        ``return_type`` included: it is the callee's result type, and the
        resolution layers read it to TYPE a reference to the callee
        (``ExprTypeResolutionPass._call_type``, ``_binding_result_type``).  A
        second, hand-kept record shape here used to overwrite — with a
        different, narrower record — every CONTAINS child ``run`` had just
        registered, and it left ``return_type`` out.  The result type of a
        module procedure was therefore unknown to anything reading this
        authority, and a reference to one could not be typed: an expression
        BUILDING on it (``1 + (b .tagged. 5)``) had an untypable operand and
        the unit failed the H008 gate
        (gap_defined_operator_dotted_type_bound_variant).  One record shape,
        one registration site.
        """
        for child in getattr(hu, 'contains', []):
            if child.name:
                self._register(
                    callee_signatures, getattr(child, 'module', '')
                    or getattr(hu, 'name', '') or '',
                    child.name, self._sig_record(
                        child.params, child.return_type,
                        result_name=getattr(child, 'result_name', ''),
                        file_id=getattr(hu, 'file_id', ''), kind=child.kind,
                        is_contained=True,
                        is_elemental=bool(
                            getattr(child, 'is_elemental', False)),
                        module=(getattr(child, 'module', '')
                                or getattr(hu, 'name', '') or '')))
            for entry in child.entries:
                if entry.name:
                    ename = entry.name.lower()
                    # The ENTRY's return kind is its HOST child's (an ENTRY
                    # shares the host's result variable and, when the host is
                    # a FUNCTION, its value) — the same rule ``run`` applies
                    # one level up.  Recording every entry here as a
                    # SUBROUTINE put a FUNCTION entry's name into
                    # ``entry_names``, the "returns void" set the expression
                    # path reads (``_is_subroutine_entry``), so a reference to
                    # it was lowered as a void call wrapped in a comma
                    # expression and the value was silently replaced by 0
                    # (``n2(3)`` → ``(n2_(3), 0)``).
                    _entry_kind = (HirUnitKind.SUBROUTINE
                                   if child.kind == HirUnitKind.SUBROUTINE
                                   else HirUnitKind.FUNCTION)
                    self._register(
                        callee_signatures, getattr(child, 'module', '')
                        or getattr(hu, 'name', '') or '',
                        ename, self._sig_record(
                            entry.params, child.return_type,
                            result_name=getattr(child, 'result_name', ''),
                            file_id=getattr(hu, 'file_id', ''),
                            kind=_entry_kind, is_entry=True))
                    if _entry_kind == HirUnitKind.SUBROUTINE:
                        entry_names.add(ename)
            self._scan_contains(child, callee_signatures, entry_names)
