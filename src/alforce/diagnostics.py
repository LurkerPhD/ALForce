"""
Unified diagnostic system for alforce.

All pipeline stages (lexer, parser, semantic, transformer, codegen)
MUST use this module for error/warning reporting.  Never raise
bare exceptions for user-facing errors — use ``DiagnosticCollector``
or the ``emit_*`` helpers instead.

Usage::

    from alforce.diagnostics import Diagnostic, DiagnosticSeverity, SourceLocation

    loc = SourceLocation(file="foo.f", line=10, col=5)
    diag = Diagnostic.error("E001", "Unexpected token", loc)
    collector.emit(diag)
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Dict, List, Optional, Iterator


# ═══════════════════════════════════════════════════════════════════
# Source location
# ═══════════════════════════════════════════════════════════════════

@dataclass(frozen=True, slots=True)
class SourceLocation:
    """A position in source code.

    ``file`` is the logical source path (e.g. "mis/alg.f").
    ``line`` and ``col`` are 1-based.
    """
    file: str = ""
    line: int = 0
    col: int = 0

    def __str__(self) -> str:
        f = self.file or "<unknown>"
        # line/col are 1-based; (0, 0) means "no position known".  Rendering
        # "file:0:0" would falsely claim a position exists, so omit it.
        if self.line == 0 and self.col == 0:
            return f
        return f"{f}:{self.line}:{self.col}"


# Singleton for unknown location (defined after class)
_UNKNOWN = SourceLocation()


def unknown_location() -> SourceLocation:
    """Return a shared SourceLocation singleton for unknown positions."""
    return _UNKNOWN


class SourceMap:
    """Lazy source-text provider for caret rendering.

    Maps ``file`` → list of source lines (1-based indexing).  Files are
    loaded on first access and cached; a missing/unreadable file yields
    ``None`` from ``get_line`` so rendering degrades gracefully.
    """

    def __init__(self, root_dirs: Optional[List[str]] = None) -> None:
        self._lines: Dict[str, List[str]] = {}
        self._root_dirs = root_dirs or []

    def add_file(self, file: str, text: str) -> None:
        self._lines[file] = text.splitlines()

    def get_line(self, file: str, line: int) -> Optional[str]:
        lines = self._lines.get(file)
        if lines is None:
            lines = self._load_file(file)
            if lines is None:
                return None
            self._lines[file] = lines
        if 1 <= line <= len(lines):
            return lines[line - 1]
        return None

    def _load_file(self, file: str) -> Optional[List[str]]:
        import os
        candidates = [file] + [os.path.join(d, file) for d in self._root_dirs]
        for path in candidates:
            try:
                with open(path, "r", errors="replace") as f:
                    return f.read().splitlines()
            except OSError:
                continue
        return None


# ═══════════════════════════════════════════════════════════════════
# Severity
# ═══════════════════════════════════════════════════════════════════

class DiagnosticSeverity(Enum):
    ERROR = auto()    # translation cannot proceed for this file
    WARNING = auto()  # likely a bug in generated code
    NOTE = auto()     # informational (e.g. "using fallback for X")


# ═══════════════════════════════════════════════════════════════════
# Diagnostic message
# ═══════════════════════════════════════════════════════════════════

@dataclass(slots=True)
class Diagnostic:
    """A single diagnostic message.

    ``code`` is a stable identifier (e.g. "E001", "W042") for
    suppression and documentation.

    ``notes`` chains secondary locations onto the primary diagnostic
    (multi-position reporting, e.g. "here is the conflicting declaration").
    """
    severity: DiagnosticSeverity
    code: str
    message: str
    location: SourceLocation = field(default_factory=unknown_location)
    hint: str = ""  # optional fix suggestion
    notes: List['Diagnostic'] = field(default_factory=list)

    # ── Factory helpers ───────────────────────────────────────

    @classmethod
    def error(cls, code: str, message: str,
              location: Optional[SourceLocation] = None,
              hint: str = "") -> 'Diagnostic':
        return cls(DiagnosticSeverity.ERROR, code, message,
                   location or unknown_location(), hint)

    @classmethod
    def warning(cls, code: str, message: str,
                location: Optional[SourceLocation] = None,
                hint: str = "") -> 'Diagnostic':
        return cls(DiagnosticSeverity.WARNING, code, message,
                   location or unknown_location(), hint)

    @classmethod
    def note(cls, code: str, message: str,
             location: Optional[SourceLocation] = None,
             hint: str = "") -> 'Diagnostic':
        return cls(DiagnosticSeverity.NOTE, code, message,
                   location or unknown_location(), hint)

    def add_note(self, message: str, location: Optional[SourceLocation] = None,
                 hint: str = "") -> 'Diagnostic':
        """Attach a secondary NOTE to this diagnostic (multi-position chain)."""
        self.notes.append(Diagnostic.note("N1", message, location, hint))
        return self

    def __str__(self) -> str:
        sev = self.severity.name.lower()
        loc = str(self.location)
        msg = f"{loc}: {sev}[{self.code}]: {self.message}"
        if self.hint:
            msg += f"\n  hint: {self.hint}"
        for n in self.notes:
            nloc = str(n.location)
            msg += f"\n{nloc}: note[{n.code}]: {n.message}"
            if n.hint:
                msg += f"\n  hint: {n.hint}"
        return msg

    def render_with_source(self, source: Optional['SourceMap'] = None) -> str:
        """Render this diagnostic with an optional source-line/caret excerpt.

        When ``source`` (a ``SourceMap``) provides the file contents, the
        offending source line plus a ``^``-caret are printed under the header.
        """
        head = str(self)
        if source is None or not self.location.line:
            return head
        line_text = source.get_line(self.location.file, self.location.line)
        if line_text is None:
            return head
        caret = " " * max(0, self.location.col - 1) + "^"
        return f"{head}\n  | {line_text.rstrip()}\n  | {caret}"


# ═══════════════════════════════════════════════════════════════════
# Collector
# ═══════════════════════════════════════════════════════════════════

@dataclass
class DiagnosticCollector:
    """Collects diagnostics during a pipeline stage.

    Thread-safe: no.  One collector per stage invocation.
    """
    diagnostics: List[Diagnostic] = field(default_factory=list)

    def emit(self, diag: Diagnostic) -> None:
        """Record a diagnostic."""
        self.diagnostics.append(diag)

    def error(self, code: str, message: str,
              location: Optional[SourceLocation] = None,
              hint: str = "") -> None:
        """Shorthand for emitting an ERROR diagnostic."""
        self.emit(Diagnostic.error(code, message, location, hint))

    def warning(self, code: str, message: str,
                location: Optional[SourceLocation] = None,
                hint: str = "") -> None:
        """Shorthand for emitting a WARNING diagnostic."""
        self.emit(Diagnostic.warning(code, message, location, hint))

    def note(self, code: str, message: str,
             location: Optional[SourceLocation] = None,
             hint: str = "") -> None:
        """Shorthand for emitting a NOTE diagnostic."""
        self.emit(Diagnostic.note(code, message, location, hint))

    # ── Query ─────────────────────────────────────────────────

    @property
    def has_errors(self) -> bool:
        return any(d.severity == DiagnosticSeverity.ERROR for d in self.diagnostics)

    @property
    def error_count(self) -> int:
        return sum(1 for d in self.diagnostics if d.severity == DiagnosticSeverity.ERROR)

    @property
    def warning_count(self) -> int:
        return sum(1 for d in self.diagnostics if d.severity == DiagnosticSeverity.WARNING)

    def errors(self) -> Iterator[Diagnostic]:
        return (d for d in self.diagnostics if d.severity == DiagnosticSeverity.ERROR)

    def warnings(self) -> Iterator[Diagnostic]:
        return (d for d in self.diagnostics if d.severity == DiagnosticSeverity.WARNING)

    # ── Output ────────────────────────────────────────────────

    # Severity ranking (least → most severe).  Higher rank = more urgent.
    _SEVERITY_RANK = {
        DiagnosticSeverity.NOTE: 0,
        DiagnosticSeverity.WARNING: 1,
        DiagnosticSeverity.ERROR: 2,
    }

    def report(self, min_severity: DiagnosticSeverity = DiagnosticSeverity.ERROR,
               max_errors: int = 50,
               source: Optional['SourceMap'] = None) -> str:
        """Format diagnostics at or above ``min_severity`` as a readable report.

        The default ``min_severity=ERROR`` suppresses warnings and notes from
        normal output; pass ``min_severity=WARNING`` / ``NOTE`` to surface more
        detail.  ``to_json()`` always retains the full set regardless of level.

        Pass ``source=SourceMap(...)`` to include a source-line/caret excerpt
        for diagnostics that carry a source location.
        """
        lines = []
        error_n = 0
        warn_n = 0
        min_rank = self._SEVERITY_RANK[min_severity]
        for d in self.diagnostics:
            if self._SEVERITY_RANK[d.severity] < min_rank:
                continue
            if d.severity == DiagnosticSeverity.ERROR:
                error_n += 1
                if error_n <= max_errors:
                    lines.append(d.render_with_source(source))
            elif d.severity == DiagnosticSeverity.WARNING:
                warn_n += 1
                if warn_n <= max_errors:
                    lines.append(d.render_with_source(source))
            else:
                lines.append(d.render_with_source(source))
        if error_n > max_errors:
            lines.append(f"  ... and {error_n - max_errors} more errors")
        if warn_n > max_errors:
            lines.append(f"  ... and {warn_n - max_errors} more warnings")
        return "\n".join(lines)

    def to_json(self) -> list:
        """Serialize diagnostics for JSON intermediate output."""
        return [{
            "severity": d.severity.name.lower(),
            "code": d.code,
            "message": d.message,
            "file": d.location.file,
            "line": d.location.line,
            "col": d.location.col,
            "hint": d.hint,
        } for d in self.diagnostics]


# ═══════════════════════════════════════════════════════════════════
# Error codes registry
# ═══════════════════════════════════════════════════════════════════

# Lexer errors
E_LEX_INVALID_CHAR   = "E001"  # Invalid character in source
E_LEX_UNTERM_STRING  = "E002"  # Unterminated string literal

# Parser errors
E_PARSE_UNEXPECTED   = "E010"  # Unexpected token
E_PARSE_EXPECTED     = "E011"  # Expected specific token
E_PARSE_UNSUPPORTED  = "E012"  # Unsupported syntax construct

# Semantic errors
E_SEM_UNDECLARED     = "E020"  # Undeclared variable
E_SEM_TYPE_MISMATCH  = "E021"  # Type mismatch
E_SEM_REDECLARED     = "E022"  # Redeclared symbol
E_SEM_IMPLICIT_CONF  = "E023"  # Conflicting IMPLICIT rules

# Transformer / lowering errors
E_XFORM_UNSUPPORTED  = "E030"  # Cannot lower this construct
E_XFORM_COMMON       = "E031"  # COMMON block layout error
E_XFORM_EQUIV        = "E032"  # EQUIVALENCE resolution error
E_XFORM_ENTRY        = "E033"  # ENTRY expansion error

# Codegen errors
E_CODEGEN_TYPE       = "E040"  # Type resolution failure
E_CODEGEN_EMIT       = "E041"  # Emission failure

# Warnings
W_SEM_IMPLICIT_VAR   = "W001"  # Implicitly typed variable
W_SEM_UNUSED         = "W002"  # Unused variable
W_SEM_UNREACHABLE    = "W003"  # Unreachable code
W_XFORM_FALLBACK     = "W010"  # Using fallback codegen
W_CODEGEN_UNSAFE     = "W020"  # Potentially unsafe cast
W_SEM_MODULE_CYCLE   = "W040"  # USE dependency cycle between modules
W_SEM_INDEX_CAPPED   = "W044"  # native-module index walk hit its bound

# Cray pointer semantic checks (W030–W034)
W_CRAY_PTR_ARRAY     = "W030"  # Cray pointer declared as array
W_CRAY_PTR_NOT_INT   = "W031"  # Cray pointer not an integer variable
W_CRAY_POINTEE_INIT  = "W032"  # Cray pointee initialized (DATA/init value)
W_CRAY_POINTEE_ALLOC = "W033"  # Cray pointee ALLOCATABLE
W_CRAY_POINTEE_TARGET = "W034"  # Cray pointee TARGET
