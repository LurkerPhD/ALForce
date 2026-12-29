#!/usr/bin/env python3
"""Static architecture gate for C++ runtime header ABI & I/O state hygiene.

Recursively scans ``src/alforce/runtime/**/*.h`` (including subdirectories such
as ``runtime/detail/``) and enforces two anti-regression rules:

1. **Private compiler ABI layout / magic flag hygiene** (always enabled):
   Blocks unwhitelisted private compiler ABI layouts, padding fields, or magic
   flags (``_priv_pad``, ``st_parameter_dt``, ``F2cGfcStParameter*``,
   ifort internal I/O magic flags ``0x12083...``).  Pre-existing exceptions are
   documented in an explicit whitelist with occurrence caps and tracking issues
   so no new site or file can silently accumulate ABI debt.

2. **UnitInfo I/O state-machine encapsulation** (controlled by
   ``ENFORCE_IO_STATE_METHODS``):
   Blocks direct writes to ``UnitInfo`` position/record state fields
   (``fmt_append_pos``, ``seq_trunc_end``, ``record_open``, ``nonadv_pending``)
   outside ``struct UnitInfo`` / ``UnitInfo::`` state-transition methods.
   Starts with ``ENFORCE_IO_STATE_METHODS = False`` pre-W3 integration; flip to
   ``True`` once W3 lands.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

# Coordinator flips this to True right after integrating W3 (@runtime-io).
ENFORCE_IO_STATE_METHODS: bool = False

IO_STATE_FIELDS: tuple[str, ...] = (
    "fmt_append_pos",
    "seq_trunc_end",
    "record_open",
    "nonadv_pending",
    "unformatted_rec_end",
)

# Coordinator narrows this to ``frozenset({"detail/fortran_io_bridge.h"})``
# right after integrating @runtime-io so detail/fortran_io_bridge.h is the sole
# authorized Fortran-runtime ABI bridge header.
_DEFAULT_BRIDGE_FILES: frozenset[str] = frozenset({
    "unit_manager.h",
    "detail/fortran_io_bridge.h",
})


@dataclass(frozen=True)
class WhitelistEntry:
    """One explicitly documented pre-existing ABI bridge exception."""

    rule: str
    symbol: str
    allowed_files: frozenset[str]
    max_occurrences: int
    reason: str
    tracking_issue: str


# Temporary pre-integration exceptions for Issue #31 / W3 dead-helper cleanup
# still present on master (2b183ae8c).  Coordinator deletes every entry here
# (set to ``()``) immediately after integrating @runtime-io.
PENDING_ISSUE_31_WHITELIST: tuple[WhitelistEntry, ...] = (
    WhitelistEntry(
        rule="private-abi-pad",
        symbol="_priv_pad",
        allowed_files=frozenset({"unit_manager.h"}),
        max_occurrences=1,
        reason="Pre-existing 528B F2cGfcStParameterDt private padding on master",
        tracking_issue="#31",
    ),
    WhitelistEntry(
        rule="private-abi-dt",
        symbol="F2cGfcStParameterDt",
        allowed_files=frozenset({"unit_manager.h"}),
        max_occurrences=9,
        reason="Pre-existing gfortran st_parameter_dt bridge on master",
        tracking_issue="#31",
    ),
    WhitelistEntry(
        rule="private-abi-struct",
        symbol="F2cGfcStParameterDt",
        allowed_files=frozenset({"unit_manager.h"}),
        max_occurrences=1,
        reason="Pre-existing F2cGfcStParameterDt struct definition on master",
        tracking_issue="#31",
    ),
    WhitelistEntry(
        rule="ifort-abi-magic-flags",
        symbol="0x12083a4ff03",
        allowed_files=frozenset({"unit_manager.h"}),
        max_occurrences=4,
        reason="Pre-existing _ifort_inquire_* call sites pending #31 / W3 cleanup",
        tracking_issue="#31",
    ),
)

# Legitimate pre-existing mixed-build bridges verified by static_asserts or
# e2e mixed-build tests.  Every entry is strictly capped by occurrence count
# and restricted to the unit-manager / bridge header files.
LEGACY_ABI_BRIDGE_WHITELIST: tuple[WhitelistEntry, ...] = (
    WhitelistEntry(
        rule="private-abi-struct",
        symbol="F2cGfcStParameterCommon",
        allowed_files=_DEFAULT_BRIDGE_FILES,
        max_occurrences=1,
        reason="Public GFORTRAN_8 st_parameter_common ABI (static_asserted 48B)",
        tracking_issue="W3-bridge",
    ),
    WhitelistEntry(
        rule="private-abi-struct",
        symbol="F2cGfcStParameterInquire",
        allowed_files=_DEFAULT_BRIDGE_FILES,
        max_occurrences=1,
        reason="GFORTRAN_8 st_parameter_inquire ABI (static_asserted offsets)",
        tracking_issue="W3-bridge",
    ),
    WhitelistEntry(
        rule="private-abi-struct",
        symbol="F2cGfcStParameterClose",
        allowed_files=_DEFAULT_BRIDGE_FILES,
        max_occurrences=1,
        reason="GFORTRAN_8 st_parameter_close ABI (static_asserted 64B)",
        tracking_issue="W3-bridge",
    ),
    WhitelistEntry(
        rule="private-abi-struct",
        symbol="F2cGfcStParameterOpen",
        allowed_files=_DEFAULT_BRIDGE_FILES,
        max_occurrences=1,
        reason="GFORTRAN_8 st_parameter_open ABI (static_asserted offsets)",
        tracking_issue="W3-bridge",
    ),
    WhitelistEntry(
        rule="ifort-abi-magic-flags",
        symbol="0x12083a4ff03",
        allowed_files=_DEFAULT_BRIDGE_FILES,
        max_occurrences=1,
        reason="Pre-existing ifort for_open mixed-build bridge (gap_cpp_open_fortran_write)",
        tracking_issue="W3-bridge",
    ),
    WhitelistEntry(
        rule="ifort-abi-magic-flags",
        symbol="0x1208384ff00",
        allowed_files=_DEFAULT_BRIDGE_FILES,
        max_occurrences=1,
        reason="Pre-existing ifort for_close mixed-build bridge",
        tracking_issue="W3-bridge",
    ),
)

DEFAULT_WHITELIST: tuple[WhitelistEntry, ...] = (
    PENDING_ISSUE_31_WHITELIST + LEGACY_ABI_BRIDGE_WHITELIST
)

_PRIV_PAD_RE = re.compile(r"\b(_priv_pad\w*)\b")
_ST_PARAM_DT_RE = re.compile(r"\b(F2cGfcStParameterDt|st_parameter_dt)\b")
_ABI_STRUCT_DECL_RE = re.compile(
    r"\b(?:struct|class|union)\s+(F2cGfcStParameter\w+|st_parameter_\w+|F2cIfort\w*)\b"
)
_IFORT_MAGIC_RE = re.compile(r"\b(0x12083[0-9a-fA-F]+)[uUlL]*\b")

_IO_STATE_ALT = "|".join(IO_STATE_FIELDS)
_IO_STATE_WRITE_RE = re.compile(
    rf"(?:\+\+|--)\s*[\w\[\]().>-]+(?:\.|->)\s*(?P<pre>{_IO_STATE_ALT})\b"
    rf"|(?:\.|->)\s*(?P<post>{_IO_STATE_ALT})\s*(?:=(?!=)|[+\-*/%&|^]=|<<=|>>=|\+\+|--)"
)

_UNIT_INFO_DECL_RE = re.compile(r"\b(?:struct|class)\s+UnitInfo\b")
_UNIT_INFO_OUT_OF_LINE_RE = re.compile(r"\bUnitInfo\s*::\s*[~A-Za-z_]\w*\s*\(")


def _strip_cpp_comments_and_strings(source: str) -> str:
    """Replace C++ comments and string/char literals with spaces, preserving lines."""
    out: list[str] = []
    i = 0
    n = len(source)
    while i < n:
        c = source[i]
        # Line comment: // ...
        if c == "/" and i + 1 < n and source[i + 1] == "/":
            out.append("  ")
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            continue
        # Block comment: /* ... */
        if c == "/" and i + 1 < n and source[i + 1] == "*":
            out.append("  ")
            i += 2
            while i + 1 < n and not (source[i] == "*" and source[i + 1] == "/"):
                if source[i] == "\n":
                    out.append("\n")
                i += 1
            if i + 1 < n:
                i += 2
            else:
                i = n
            continue
        # C++11 raw string literal: R"delim(...)delim"
        if c == "R" and i + 1 < n and source[i + 1] == '"':
            j = i + 2
            while j < n and source[j] not in ("(", "\n", '"'):
                j += 1
            if j < n and source[j] == "(":
                delim = source[i + 2 : j]
                end_seq = f'){delim}"'
                k = source.find(end_seq, j + 1)
                if k != -1:
                    chunk = source[i : k + len(end_seq)]
                    out.append(" " + "\n" * chunk.count("\n"))
                    i = k + len(end_seq)
                    continue
        # Normal string or char literal
        if c in ('"', "'"):
            quote = c
            out.append(" ")
            i += 1
            while i < n and source[i] != quote:
                if source[i] == "\\" and i + 1 < n:
                    if source[i + 1] == "\n":
                        out.append("\n")
                    i += 2
                else:
                    if source[i] == "\n":
                        out.append("\n")
                    i += 1
            if i < n:
                i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _unit_info_line_mask(stripped_lines: Sequence[str]) -> list[bool]:
    """Return a per-line mask that is True inside ``struct UnitInfo`` or
    out-of-line ``UnitInfo::method(...)`` bodies."""
    mask = [False] * len(stripped_lines)
    in_scope = False
    awaiting_brace = False
    depth = 0
    for idx, line in enumerate(stripped_lines):
        if not in_scope and not awaiting_brace:
            if _UNIT_INFO_DECL_RE.search(line) or _UNIT_INFO_OUT_OF_LINE_RE.search(line):
                # Distinguish forward declaration ``struct UnitInfo;`` from a
                # definition whose opening brace is on this or a following line.
                m = _UNIT_INFO_DECL_RE.search(line) or _UNIT_INFO_OUT_OF_LINE_RE.search(line)
                tail = line[m.end() :] if m else line
                brace_pos = tail.find("{")
                semi_pos = tail.find(";")
                if brace_pos != -1 and (semi_pos == -1 or brace_pos < semi_pos):
                    in_scope = True
                    mask[idx] = True
                    for ch in tail[brace_pos:]:
                        if ch == "{":
                            depth += 1
                        elif ch == "}":
                            depth -= 1
                            if depth == 0:
                                in_scope = False
                                break
                    continue
                if semi_pos == -1:
                    awaiting_brace = True
                    mask[idx] = True
                    continue
        elif awaiting_brace:
            mask[idx] = True
            brace_pos = line.find("{")
            semi_pos = line.find(";")
            if brace_pos != -1 and (semi_pos == -1 or brace_pos < semi_pos):
                awaiting_brace = False
                in_scope = True
                for ch in line[brace_pos:]:
                    if ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        if depth == 0:
                            in_scope = False
                            break
            elif semi_pos != -1:
                awaiting_brace = False
                mask[idx] = False
            continue
        elif in_scope:
            mask[idx] = True
            for ch in line:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        in_scope = False
                        break
    return mask


def _is_skipped_part(part: str) -> bool:
    return part == "__pycache__" or part.startswith(".")


def _iter_runtime_headers(runtime_dir: Path) -> list[Path]:
    headers: list[Path] = []
    for p in sorted(runtime_dir.rglob("*.h")):
        if not p.is_file():
            continue
        rel = p.relative_to(runtime_dir)
        if any(_is_skipped_part(part) for part in rel.parts):
            continue
        headers.append(p)
    return headers


def _check_abi_rules_on_file(
    rel_path: str,
    stripped_lines: Sequence[str],
) -> list[tuple[str, str, int, str]]:
    """Return ``(rule, normalized_symbol, lineno, line_snippet)`` hits."""
    hits: list[tuple[str, str, int, str]] = []
    for lineno, line in enumerate(stripped_lines, 1):
        for m in _PRIV_PAD_RE.finditer(line):
            hits.append(("private-abi-pad", m.group(1), lineno, line.strip()))
        for m in _ST_PARAM_DT_RE.finditer(line):
            hits.append(("private-abi-dt", m.group(1), lineno, line.strip()))
        for m in _ABI_STRUCT_DECL_RE.finditer(line):
            hits.append(("private-abi-struct", m.group(1), lineno, line.strip()))
        for m in _IFORT_MAGIC_RE.finditer(line):
            hits.append(("ifort-abi-magic-flags", m.group(1).lower(), lineno, line.strip()))
    return hits


def _check_io_state_writes_on_file(
    rel_path: str,
    stripped_lines: Sequence[str],
) -> list[str]:
    errors: list[str] = []
    in_unit_info = _unit_info_line_mask(stripped_lines)
    for idx, line in enumerate(stripped_lines):
        if in_unit_info[idx]:
            continue
        for m in _IO_STATE_WRITE_RE.finditer(line):
            field = m.group("pre") or m.group("post")
            errors.append(
                f"{rel_path}:{idx + 1}: io-state-direct-write: "
                f"direct write to UnitInfo::{field} outside UnitInfo state methods "
                f"({line.strip()!r})"
            )
    return errors


def check_runtime_dir(
    runtime_dir: Path,
    *,
    whitelist: Iterable[WhitelistEntry] = DEFAULT_WHITELIST,
    enforce_io_state_methods: bool | None = None,
) -> list[str]:
    """Scan *runtime_dir* recursively and return human-readable violation strings."""
    runtime_dir = Path(runtime_dir)
    if not runtime_dir.is_dir():
        return [f"{runtime_dir}: runtime directory does not exist"]

    enforce_io = (
        ENFORCE_IO_STATE_METHODS
        if enforce_io_state_methods is None
        else enforce_io_state_methods
    )

    wl_entries = tuple(whitelist)
    # Build (rule, symbol) -> list of WhitelistEntry so multiple entries (e.g.
    # legacy + pending #31) compose additively per allowed file set.
    wl_by_key: dict[tuple[str, str], list[WhitelistEntry]] = defaultdict(list)
    for entry in wl_entries:
        wl_by_key[(entry.rule, entry.symbol)].append(entry)

    # Track consumed budget per whitelist entry index.
    remaining: dict[int, int] = {
        idx: entry.max_occurrences for idx, entry in enumerate(wl_entries)
    }
    entry_index: dict[int, int] = {id(entry): idx for idx, entry in enumerate(wl_entries)}

    errors: list[str] = []
    for hdr in _iter_runtime_headers(runtime_dir):
        rel = hdr.relative_to(runtime_dir).as_posix()
        raw = hdr.read_text(encoding="utf-8", errors="replace")
        stripped = _strip_cpp_comments_and_strings(raw)
        stripped_lines = stripped.splitlines()

        for rule, symbol, lineno, snippet in _check_abi_rules_on_file(rel, stripped_lines):
            candidates = [
                e for e in wl_by_key.get((rule, symbol), ())
                if rel in e.allowed_files
            ]
            consumed = False
            for cand in candidates:
                cidx = entry_index[id(cand)]
                if remaining[cidx] > 0:
                    remaining[cidx] -= 1
                    consumed = True
                    break
            if not consumed:
                errors.append(
                    f"{rel}:{lineno}: {rule}: unwhitelisted private compiler ABI "
                    f"token {symbol!r} ({snippet!r})"
                )

        if enforce_io:
            errors.extend(_check_io_state_writes_on_file(rel, stripped_lines))

    return errors


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Static hygiene gate for src/alforce/runtime/**/*.h",
    )
    default_rt = Path(__file__).resolve().parents[2] / "src" / "alforce" / "runtime"
    parser.add_argument(
        "--runtime-dir",
        type=Path,
        default=default_rt,
        help="Runtime header root to scan recursively (default: src/alforce/runtime)",
    )
    parser.add_argument(
        "--enforce-io-state-methods",
        dest="enforce_io",
        action="store_true",
        default=None,
        help="Enable direct UnitInfo I/O state-field write checks",
    )
    parser.add_argument(
        "--no-enforce-io-state-methods",
        dest="enforce_io",
        action="store_false",
        help="Disable direct UnitInfo I/O state-field write checks",
    )
    args = parser.parse_args(argv)
    errors = check_runtime_dir(
        args.runtime_dir,
        enforce_io_state_methods=args.enforce_io,
    )
    for err in errors:
        print(err, file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
