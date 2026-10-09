"""
CalleeSignaturePass — pre-compute callable target metadata for lowering.

Lowering used to traverse all HIR units to find callee parameter types and
ENTRY point info.  This pass pre-computes those into context fields so
lowering can do simple dict lookups.

Populates::
    ctx.callee_signatures  — {name_lower: {"params": [...], "is_entry": bool,
                               "is_contained": bool, "kind": HirUnitKind}}
    ctx.entry_names         — Set[str] of all ENTRY point names (subroutines)
"""

from __future__ import annotations
from typing import Dict, List, Set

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

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        callee_signatures: Dict[str, dict] = {}
        entry_names: Set[str] = set()
        dc = DiagnosticCollector()

        for hu in ctx.hir_units:
            # Register the unit itself as a callable
            if hu.name:
                callee_signatures[hu.name.lower()] = {
                    "params": self._visible_params(hu.params),
                    "is_entry": False,
                    "is_contained": False,
                    "kind": hu.kind,
                    "file_id": hu.file_id,
                    "return_type": hu.return_type,
                }

            # Register ENTRY points
            for entry in hu.entries:
                if entry.name:
                    ename = entry.name.lower()
                    callee_signatures[ename] = {
                        "params": self._visible_params(entry.params),
                        "is_entry": True,
                        "is_contained": False,
                        "kind": HirUnitKind.SUBROUTINE
                        if hu.kind == HirUnitKind.SUBROUTINE
                        else HirUnitKind.FUNCTION,
                        "file_id": hu.file_id,
                        "return_type": hu.return_type,
                    }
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
            callee_signatures[pname] = {
                "params": list(sig.get("params") or []),
                "is_entry": False,
                "is_contained": False,
                "kind": None,
                "file_id": "",
                "return_type": sig.get("return_type"),
                # Not a unit of THIS conversion: no lowered definition exists
                # in this run, so a consumer asking "is this name defined
                # here" (ForwardDeclPass's fallback-declaration filter) must
                # answer no and emit the extern declaration instead.  The
                # module's own object defines the symbol.
                "external_module": True,
            }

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
                callee_signatures[child.name.lower()] = {
                    "params": self._visible_params(child.params),
                    "is_entry": False,
                    "is_contained": True,
                    "kind": child.kind,
                    "file_id": getattr(hu, 'file_id', ''),
                    "return_type": child.return_type,
                }
            for entry in child.entries:
                if entry.name:
                    ename = entry.name.lower()
                    callee_signatures[ename] = {
                        "params": self._visible_params(entry.params),
                        "is_entry": True,
                        "is_contained": False,
                        "kind": HirUnitKind.SUBROUTINE,
                        "file_id": getattr(hu, 'file_id', ''),
                        "return_type": child.return_type,
                    }
                    entry_names.add(ename)
            self._scan_contains(child, callee_signatures, entry_names)
