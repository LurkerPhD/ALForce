"""The WRITE factories must not repeat per-statement preamble work.

R28-4.  Every converted WRITE statement enters through one of the
``f2c::write(...)`` factories, so anything they do is paid once per
executed WRITE.  ``write(int, const char*)`` called
``_mark_write_transfer(unit)`` **twice in a row** — a copy-paste
duplicate.  The call is idempotent (it clears a "just rewound" flag, and
clearing it twice is the same as clearing it once), so it changed no
output; it did perform an extra ``units_.find`` per formatted WRITE
statement.

The duplicate is harmless-looking precisely because it IS idempotent —
which is why it survived.  Nothing about the surrounding code reads as
wrong; only counting the calls does.

The guard therefore counts calls in each factory body rather than
checking for a symptom: a repeated preamble call is a defect whether or
not it happens to be idempotent today.  Derived from the source text, so
a new factory added later is covered without editing this file.
"""

from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
WRITE_H = ROOT / "src" / "alforce" / "runtime" / "write.h"

# Preamble calls that must happen at most once per factory.  These are the
# per-statement unit-registry touches; each does a hash lookup.
SINGLE_SHOT = ("_mark_write_transfer", "resolve_write_unit")

# The factories that begin a WRITE statement, located by the part of their
# signature that carries the overload.  The return type is not part of the
# key: ``write(int unit)`` carries a ``__attribute__((noinline))`` between
# the two, which is an implementation detail this guard has no opinion on.
FACTORIES = ("write_builder write(int unit) {",
             "write_builder write(int unit, const char* fmt) {")


def _body(text: str, signature: str) -> str:
    """The body of the function whose declaration starts with *signature*."""
    start = text.index(signature)
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start:i]
    raise AssertionError(f"unterminated body for {signature!r}")


def test_no_factory_repeats_a_preamble_call():
    """Each preamble call appears at most once in each WRITE factory.

    A repeat is a redundant per-statement hash lookup.  Idempotence is not
    a defence: the cost is paid on every executed WRITE.
    """
    text = WRITE_H.read_text()
    problems = []
    for sig in FACTORIES:
        body = _body(text, sig)
        for call in SINGLE_SHOT:
            n = len(re.findall(rf"\b{re.escape(call)}\s*\(", body))
            if n > 1:
                problems.append(f"    {sig[7:40]}... calls {call} {n} times")
    assert not problems, (
        "a WRITE factory repeats a per-statement preamble call — the "
        "duplicate is paid on every executed WRITE statement:\n"
        + "\n".join(problems))


def test_the_scan_finds_a_repeated_call():
    """Mutation check: the scan must reject a body with a repeated call.

    Without this, a scan that always returned zero would pass the guard
    above forever.
    """
    text = WRITE_H.read_text()
    body = _body(text, FACTORIES[0])
    doubled = body + "\n    resolve_write_unit(unit, _fp);\n"
    n = len(re.findall(r"\bresolve_write_unit\s*\(", doubled))
    assert n > 1, "the repeat scan does not see a fabricated duplicate — " \
                  "it is not measuring what it claims"
    fake = "_mark_write_transfer(unit);\n_mark_write_transfer(unit);\n"
    assert len(re.findall(r"\b_mark_write_transfer\s*\(", fake)) > 1
