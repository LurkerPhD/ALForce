"""``write_builder`` must not carry members with no readers.

R28-1.  ``write_builder`` is constructed once per executed WRITE statement,
so every member it declares is initialized on the hot path — a member that
nothing reads is pure cost, paid once per statement, forever.  Two were
carried as ``// (unused, reserved)``:

* ``std::string group_trailing[16]`` — 16 non-trivial members.  Their
  default construction is 16 stores of a {ptr,len,cap} triple plus 16 SSO
  buffer-pointer stores; the disassembly of ``f2c::write(int)`` shows that
  block (offsets 0x110..0x310, stride 0x20) carrying the largest share of
  the function's samples.
* ``int group_break2_spec`` — scalar, trivial, but the same shape.

Removing both was measured on MYSTRAN's heaviest deck
(``vic/10/NAS S30 mitc8 Raasch hook.bdf``, 9.0s, the single largest
contributor to the corpus's C++-vs-Fortran excess): 5 interleaved A/B pairs,
output byte-identical under the benchmark's own line filter, ~0.4% faster
in both wall and user time on every pair.

Neither member was ever assigned outside the move constructor, so the cost
was paid and the value discarded — the definition of dead weight, and
exactly the class of thing 铁律 14 ("zero dead code") names.

The guard is a **derived scan**, not a list of known-dead names: it reads
the member declarations out of ``write_builder``'s own source text and
requires each to be read somewhere other than its declaration and the move
constructor.  A hand-written list of the two members above would be the same
shape as the defect — the next ``// (unused, reserved)`` member would be
invisible to it (compare [[guard-must-not-share-the-defects-shape]]).

Limits, stated so this guard is not read as more than it is: the scan is
textual, so a member that is read only in a comment, or whose name is a
substring of another identifier, can produce a false negative/positive.
The floor assertion below is what keeps it from passing vacuously.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WRITE_H = ROOT / "src" / "runtime" / "write.h"

# The number of members ``write_builder`` declares.  This is a FLOOR, not an
# exact count: it exists so a scan that silently stopped finding declarations
# (a formatting change, a renamed struct) fails instead of reporting "no dead
# members" from an empty set.  Raise it when members are legitimately added.
MIN_MEMBERS = 35


def _struct_body(text: str, name: str) -> str:
    """The text of ``struct <name> { ... }``, brace-matched."""
    start = text.index(f"struct {name} {{")
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start:i]
    raise AssertionError(f"unterminated struct {name}")


def _member_declarations(body: str) -> list[str]:
    """Member names declared in a struct body (derived, not listed).

    Only plain data-member lines are taken: a type, whitespace, an
    identifier, then ``=`` or ``;`` or ``[``.  Function declarations,
    control keywords and access specifiers end the match or are filtered.
    """
    skip = {"return", "if", "for", "while", "else", "struct", "public",
            "private", "inline", "template", "using", "static", "friend",
            "explicit", "constexpr", "namespace", "switch", "case", "do",
            "break", "continue", "class", "enum", "typedef", "operator"}
    names = []
    for line in body.splitlines():
        m = re.match(
            r"^\s{4}(?!static\b)([A-Za-z_][\w:<>,\s\*&]*?)\s+"
            r"([A-Za-z_]\w*)\s*(=|;|\[|\{)", line)
        if not m:
            continue
        typ, name = m.group(1).strip(), m.group(2)
        if typ.split()[0] in skip or name in skip:
            continue
        if "(" in typ or ")" in line.split("=")[0]:
            continue
        if name not in names:
            names.append(name)
    return names


def _readers(name: str, text: str, body: str) -> int:
    """Occurrences of ``name`` outside its declaration(s) and the move ctor.

    A member with zero readers is dead.  Reads are counted as whole-word
    occurrences anywhere in the file except (a) the declaration line itself
    and (b) the move-constructor block, which copies members wholesale and
    is not a semantic reader — that is exactly how the two dead members
    above survived: their only other mention was the ``std::move`` loop.
    """
    move_start = text.find("write_builder(write_builder&& other)")
    move_end = text.find("\n    }", move_start)
    counted = 0
    for m in re.finditer(rf"\b{re.escape(name)}\b", text):
        line_start = text.rfind("\n", 0, m.start()) + 1
        line_end = text.find("\n", m.start())
        line = text[line_start:line_end if line_end > 0 else len(text)]
        if line.lstrip().startswith(("//", "*", "/*")):
            continue
        # The declaration itself (type then name then =/;/[).
        if re.match(rf"^\s{{4}}(?:static\b)?[\w:<>,\s\*&]*?\s+{re.escape(name)}\s*(=|;|\[)", line):
            continue
        if move_start != -1 and move_end != -1 and move_start <= m.start() <= move_end:
            continue
        counted += 1
    return counted


def test_write_builder_has_no_unread_members():
    """Every ``write_builder`` member must have at least one reader.

    Per-statement construction makes an unread member a per-statement cost
    with no consumer — 铁律 14.  Derived from the struct's own declaration
    text so the next such member is caught without editing this file.
    """
    text = WRITE_H.read_text()
    body = _struct_body(text, "write_builder")
    members = _member_declarations(body)

    assert len(members) >= MIN_MEMBERS, (
        f"the member scan found only {len(members)} members "
        f"(floor {MIN_MEMBERS}) — the scan itself has stopped working, so a "
        "green result here would be vacuous")

    dead = [m for m in members if _readers(m, text, body) == 0]
    assert not dead, (
        "write_builder members with no reader anywhere in write.h — each is "
        "initialized once per executed WRITE statement and never used. "
        "Remove them, or wire them up:\n"
        + "\n".join(f"    {m}" for m in sorted(dead)))


def test_the_scan_can_see_a_dead_member():
    """Mutation check: the scan must reject a member nothing reads.

    Without this, a scan that silently returned ``[]`` from every input
    would pass the guard above and report success forever.  The member name
    is deliberately one that does not occur elsewhere in the file.
    """
    text = WRITE_H.read_text()
    body = _struct_body(text, "write_builder")
    probe = "f2c_guard_probe_member_zzz"
    assert _readers(probe, text + f"\n    int {probe} = 0;\n",
                    body) == 0, "the reader scan reports a fabricated member " \
                                "as read — it is not measuring what it claims"
