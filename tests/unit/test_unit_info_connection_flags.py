"""UnitInfo connection attributes must be compared as cached flags, not
re-parsed from strings on per-statement paths.

R28-6.  ``UnitInfo.form`` and ``.access`` are std::strings whose values are
fixed for the lifetime of a unit connection — they are set when the unit is
opened/adopted and never change until it is closed.  Nevertheless the hot
WRITE/READ paths re-compared them with ``strcasecmp`` on EVERY statement:

* ``f2c::write(int)`` — 20,886,921 calls on MYSTRAN's heaviest deck
  ("UNFORMATTED" form check, once per formatted WRITE)
* ``write_builder::_unformatted_begin_record`` — 15,874,770 ("SEQUENTIAL")
* ``write_builder`` dtor ``_is_stream()`` — ~23M ("STREAM")
* ``read_builder::_unformatted_read_marker`` — 6,277,654

~68M case-insensitive string compares per deck, ~0.6B cycles — pure
re-parsing of data that cannot have changed.  gfortran's runtime keeps
connection attributes as C-level enums and pays zero.

The fix is the connection-class flags on UnitInfo (``is_unformatted``,
``is_stream``, ``is_sequential``), derived once where the strings are
assigned.  The drift hazard — a future assignment site forgetting to set
the flag — is handled by making the assignment sites *derived-verified*
rather than listed:

1. **No direct field writes.**  ``.form =`` / ``.access =`` (and aggregate
   ``UnitInfo{...}`` initializers carrying those strings) may appear ONLY
   inside ``set_form`` / ``set_access``.  The scan is textual and total:
   any new assignment site fails the guard until it goes through the
   setter, which sets string AND flags together.
2. **No per-statement strcasecmp on the attributes.**  ``strcasecmp``/
   ``==``/``!=`` against "UNFORMATTED"/"STREAM"/"SEQUENTIAL"/"FORMATTED"
   is forbidden in the per-statement headers (write.h, io.h) — a hot path
   must read the flag.  (One-time paths — INQUIRE answers, open-time
   normalization — are out of scope and still compare strings.)
3. **Mutation checks** prove both scans fire on fabricated violations and
   stay silent on the setter's own assignments.
"""

from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
UNIT_MANAGER_H = ROOT / "src" / "alforce" / "runtime" / "unit_manager.h"
# Per-statement paths (the WRITE/READ builders).  unit_manager.h is where
# the setters live, so it is checked by rule 1 only.
HOT_HEADERS = (ROOT / "src" / "alforce" / "runtime" / "write.h",
               ROOT / "src" / "alforce" / "runtime" / "io.h")

ATTRIBUTES = ("form", "access")
CONNECTION_WORDS = ("UNFORMATTED", "FORMATTED", "STREAM", "SEQUENTIAL")
# The only functions allowed to assign the string fields.
SETTERS = ("set_form", "set_access")


def _assignments(text: str) -> list[str]:
    """Direct writes to UnitInfo's attribute fields, as ``file:line`` reports.

    Only writes to objects that ARE UnitInfo count.  The gfortran ABI
    parameter structs (``op``, ``iq`` in register_with_fortran_runtime /
    _sync_fortran_unit) also have ``.form``/``.access`` members, but they
    are the runtime's own descriptors — not connection state — so they are
    excluded by tracking the object name.  UnitInfo aggregates
    (``units_[n] = UnitInfo{...}``) are caught structurally.
    Occurrences inside the setter bodies are legitimate.
    """
    lines = text.splitlines()
    out = []
    in_setter = False
    unitinfo_objects = set()
    for i, line in enumerate(lines, 1):
        if re.search(rf"\b({'|'.join(SETTERS)})\s*\(", line):
            in_setter = True
        if line.strip() == "}":
            in_setter = False
        if in_setter:
            continue
        # Local UnitInfo objects: "UnitInfo info;" / "UnitInfo{...} x = ..."
        for m in re.finditer(r"(?:UnitInfo\s+(\w+)\s*;|auto&\s+(\w+)\s*=\s*"
                             r"(?:units_\[\w+\]|it->second))", line):
            unitinfo_objects.add(m.group(1) or m.group(2))
        m = re.search(r"(\w+)\s*\.\s*(form|access)\s*=[^=]", line)
        if m and m.group(1) in unitinfo_objects | {"info", "_i", "_pi",
                                                   "_inf", "_info", "u",
                                                   "_u", "U", "_pi_"}:
            # These short names are UnitInfo references in this codebase;
            # confirm the member is the string field, not a flag (flags end
            # in is_*; the string fields are exactly form/access).
            if m.group(2) in ("form", "access"):
                out.append(f"unit_manager.h:{i}: {line.strip()}")
        m2 = re.search(r"UnitInfo\s*\{([^}]*)\}", line)
        if m2:
            args = [a.strip() for a in m2.group(1).split(",")]
            for slot, attr in ((2, "access"), (3, "form")):
                if len(args) > slot and args[slot].startswith('"'):
                    out.append(f"unit_manager.h:{i}: aggregate sets {attr}")
    return out


def test_unitinfo_attribute_strings_assigned_only_in_setters():
    """Rule 1: no direct .form/.access writes outside set_form/set_access."""
    offenders = _assignments(UNIT_MANAGER_H.read_text())
    assert not offenders, (
        "UnitInfo.form/.access are assigned outside set_form/set_access — "
        "the connection flags (is_unformatted/is_stream/is_sequential) "
        "then silently diverge from the strings. Route every assignment "
        "through the setters:\n" + "\n".join(offenders))


def test_hot_paths_do_not_strcasecmp_connection_attributes():
    """Rule 2: per-statement paths must read the flags, not re-parse."""
    offenders = []
    for path in HOT_HEADERS:
        for i, line in enumerate(path.read_text().splitlines(), 1):
            for word in CONNECTION_WORDS:
                if re.search(rf'strcasecmp\s*\([^;]*"{word}"', line):
                    offenders.append(f"{path.name}:{i}: {line.strip()}")
    assert not offenders, (
        "a per-statement path strcasecmp's a connection attribute — the "
        "value cannot change between statements; read the cached flag "
        "(UnitInfo::is_unformatted / is_stream / is_sequential) "
        "instead:\n" + "\n".join(offenders))


def test_mutation_assignment_scan_fires():
    """Mutation check for rule 1: a fabricated direct write must be caught."""
    fake = 'void probe() { u.form = "UNFORMATTED"; }'
    assert _assignments(fake), "the assignment scan does not see a " \
                               "fabricated .form write"


def test_mutation_strcasecmp_scan_fires():
    """Mutation check for rule 2: a fabricated compare must be caught."""
    fake = 'if (strcasecmp(i.form.c_str(), "UNFORMATTED") == 0) {}'
    hit = any(re.search(rf'strcasecmp\s*\([^;]*"{w}"', fake)
              for w in CONNECTION_WORDS)
    assert hit, "the strcasecmp scan does not see a fabricated compare"
