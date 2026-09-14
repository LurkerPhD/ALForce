"""A function must not fetch the unit manager more than once.

R28-5.  ``units()`` returns ``UnitManager::instance()`` — a
**process-lifetime singleton** (heap-allocated, deliberately never
destroyed; see its own comment).  Its reference is therefore stable for
the whole run, so calling ``units()`` repeatedly inside one function is
pure redundancy: every call re-enters ``instance()`` and re-loads the
singleton pointer from its guard variable.

``~write_builder()`` called it **21 times**.  The destructor runs once
per executed WRITE statement, so on MYSTRAN's heaviest deck that was
~21 x 6.28M calls; callgrind attributes 62,851,253 ``instance()`` and
62,851,253 ``get_info`` entries to the destructor alone.

The guard derives the call sites from the source text rather than naming
functions, so the next function that does this is caught without editing
this file.  It is a **counting** guard, not a symptom guard: the
redundancy is a defect regardless of what the calls happen to do.

Scope note: this checks the whole ``write.h``.  ``unit_manager.h``
itself is excluded because ``units()`` is defined there, and the
definition and its own doc comment legitimately mention it — this guard
is about *consumers* repeating the call, not about the definition.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WRITE_H = ROOT / "src" / "runtime" / "write.h"

# Control-flow and other keywords that can precede a "(...)" and a "{",
# which a naive "name(...) {" scan would mistake for a function definition.
_NOT_A_FUNCTION = frozenset((
    "if", "for", "while", "switch", "catch", "do", "else", "return",
    "defined", "sizeof", "static_assert", "alignas",
))


def _strip_comments(text: str) -> str:
    """Blank out comments, preserving offsets and line count.

    Comment text is not code: without this, a doc comment mentioning a
    parenthesised phrase can be parsed as a "definition" and the guard
    reports a function name that does not exist.
    """
    out = list(text)
    i, n = 0, len(text)
    while i < n:
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            for k in range(i, j):
                if text[k] != "\n":
                    out[k] = " "
            i = j
        elif text[i] in "\"'":
            # Skip a (possibly multi-line) character/string literal so a
            # brace inside it is not counted.
            q = text[i]
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == q:
                    i += 1
                    break
                i += 1
        else:
            i += 1
    return "".join(out)


def _functions(text: str):
    """Yield ``(line_no, name, body)`` for each function definition.

    Derived from the text: a definition is ``name(...)`` immediately
    followed by ``{``, where ``name`` is not a control-flow keyword.
    Bodies are brace-matched, so a nested block does not truncate the
    body being counted.
    """
    clean = _strip_comments(text)
    # A definition body opens at a ``{`` that follows ``)`` — possibly via
    # ``const`` / ``noexcept``.  Walk back from that ``)`` over a BALANCED
    # parameter list to its ``(``, then take the identifier before it.
    # Matching the parameter list with a regex instead would let
    # ``__attribute__((noinline))`` swallow the real signature: a
    # ``[^;{}]*`` parameter group can contain ``)``, so it stretches from
    # the attribute's paren to the definition's closing paren and reports
    # the attribute as the function name.
    opener = re.compile(r"\)\s*(?:const\s*)?(?:noexcept\s*)?\{")
    for m in opener.finditer(clean):
        rp = m.start()
        depth, lp = 0, -1
        for k in range(rp, -1, -1):
            if clean[k] == ")":
                depth += 1
            elif clean[k] == "(":
                depth -= 1
                if depth == 0:
                    lp = k
                    break
        if lp < 0:
            continue
        nm = re.search(r"([A-Za-z_]\w*(?:::\w+)*)\s*$", clean[:lp])
        if not nm:
            continue
        name = nm.group(1)
        if name.rsplit("::", 1)[-1] in _NOT_A_FUNCTION:
            continue
        start = m.end() - 1
        depth = 0
        for j in range(start, len(clean)):
            if clean[j] == "{":
                depth += 1
            elif clean[j] == "}":
                depth -= 1
                if depth == 0:
                    break
        yield clean[:nm.start()].count("\n") + 1, name, clean[start:j + 1]


def _manager_calls(body: str) -> int:
    return len(re.findall(r"\bunits\(\)", body))


def test_no_function_fetches_the_manager_repeatedly():
    """At most one ``units()`` call per function body.

    The manager is a stable singleton reference, so a second call in the
    same body can only be redundant work.
    """
    offenders = []
    total = 0
    for line, name, body in _functions(WRITE_H.read_text()):
        n = _manager_calls(body)
        if n > 1:
            offenders.append(f"    {name} (line {line}) calls units() {n} times")
            total += n - 1
    assert not offenders, (
        f"units() is a process-lifetime singleton, so these are "
        f"{total} redundant singleton fetches:\n" + "\n".join(offenders))


def test_the_scan_finds_a_repeated_call():
    """Mutation check: the scan must reject a body with two calls.

    Without this, a scan that always returned 0 would pass the guard
    above forever.
    """
    fabricated = "void f2c_probe_zzz() {\n    units().can_write(1);\n" \
                 "    units().get_info(1);\n}\n"
    hits = [(n, b) for _, n, b in _functions(fabricated)
            if _manager_calls(b) > 1]
    assert hits, ("the repeat scan does not see a fabricated duplicate — "
                  "it is not measuring what it claims")


def test_the_scan_excludes_control_flow():
    """The scan must not mistake ``if (...) {`` for a function.

    A control-flow block containing two units() calls is one region, not
    two functions — counting it as a definition would report a phantom
    offender and the guard would be untrustworthy.
    """
    fabricated = "void f2c_probe_zzz2() {\n" \
                 "    if (units().can_write(1)) {\n" \
                 "        units().get_info(1);\n" \
                 "    }\n}\n"
    names = [n for _, n, _ in _functions(fabricated)]
    assert "if" not in names, (
        f"the scan parsed a control-flow block as a function: {names}")
