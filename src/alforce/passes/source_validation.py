"""Validate SourceProgram structural and provenance contracts."""

from __future__ import annotations

from typing import Any, Set

from alforce.diagnostics import DiagnosticCollector
from alforce.hir.source_model import (
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceProgram,
    SourceSyntaxDiagnostic,
)
from alforce.hir.source_program_builder import validate_source_program
from alforce.passes.infrastructure import Pass, PassContext, PassResult


class SourceValidationPass(Pass):
    """Verify decoded SourceProgram graphs before semantic collection."""

    name = "source-validation"
    description = "Validate SourceProgram syntax and provenance invariants"
    input_type = object
    output_type = object
    requires: Set[str] = {"source_program", "source_programs"}
    produces: Set[str] = {"source_validated"}

    def run(self, ctx: PassContext, input_data: Any) -> PassResult:
        dc = DiagnosticCollector()
        programs = ctx.source_programs or (
            [ctx.source_program] if ctx.source_program is not None else []
        )
        if not programs:
            dc.error("E013", "No SourceProgram inputs available for validation")
            return PassResult.failure(dc, partial_output=input_data)

        for program in programs:
            if not isinstance(program, SourceProgram):
                dc.error("E013", f"Expected SourceProgram, got {type(program).__name__}")
                continue
            if id(program) not in ctx._prevalidated_source_programs:
                try:
                    validate_source_program(program, program.guard_domain)
                except ValueError as exc:
                    dc.error("E013", f"Invalid SourceProgram provenance: {exc}")
                    continue

            for diag in program.diagnostics:
                dc.error("E013", f"{diag.code}: {diag.message}")

            for node in program.nodes:
                for sfield in node.fields:
                    for item in sfield.items:
                        self._check_item_diagnostics(item, dc)

        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        ctx.source_validated = True
        return PassResult.success(input_data, diagnostics=dc)

    @staticmethod
    def _check_item_diagnostics(item: Any, dc: DiagnosticCollector) -> None:
        pending = [item]
        while pending:
            current = pending.pop()
            if isinstance(current, SourceChoice):
                for alt in current.alternatives:
                    if isinstance(alt.diagnostic, SourceSyntaxDiagnostic):
                        dc.error("E013", alt.diagnostic.message)
                    for child in alt.items:
                        if isinstance(child, (SourceChild, SourceChoice)):
                            pending.append(child)
            elif isinstance(current, SourceFieldValueChoice):
                for alt_f in current.alternatives:
                    if isinstance(alt_f.diagnostic, SourceSyntaxDiagnostic):
                        dc.error("E013", alt_f.diagnostic.message)
                    pending.append(alt_f.value)
