"""Core type-emission, line-buffer, and scalar-init helpers for CppEmitter."""

from __future__ import annotations
import re
from typing import List, Optional

from alforce.cpp_ir.cpp_types import (
    CppType,
)
from alforce.cpp_ir.nodes import (
    CppStatement,
)
from alforce.abi.names import (
    ARRAY_AGGREGATE_PREFIXES,
)



def emit_type(t: CppType, *, is_const: bool = False) -> str:
    """Lazy wrapper around ``src.abi.types.type_to_string``."""
    from alforce.abi.types import type_to_string
    return type_to_string(t, is_const=is_const)


def local_array_is_farrs(t: CppType) -> bool:
    """Whether a body-local array is declared ``f2c::farrs``.

    Thin forwarder to the single authority in ``src.type_mapping``, so the
    declaration side and any lowering reader share one answer — the same
    arrangement ``module_array_is_farrs`` below has.
    """
    from alforce.type_mapping import local_array_is_farrs as _f
    return _f(t)


def module_array_is_farrs(t: CppType) -> bool:
    """Whether a module explicit-shape array is declared ``f2c::farrs``.

    Thin forwarder to the single authority in ``src.type_mapping`` — the
    LOWERING calls the same function to decide whether the name may be
    subscripted the Fortran way, and the two must never disagree about a
    symbol whose type every translation unit shares.
    """
    from alforce.type_mapping import module_array_is_farrs as _f
    return _f(t)


class _LineBuffer(list):
    """A list of emitted source lines carrying per-emission state.

    ``last_loc`` tracks the most recent ``#line`` source position so the
    stateless emitter can dedupe consecutive directives without any
    module-level mutable state (each emit call owns its own buffer).
    ``source_map`` gates ``#line`` directive emission (opt-in).
    """

    last_loc: Optional[tuple] = None
    source_map: bool = False


_LINE_DIRECTIVE_RE = re.compile(
    r'^#line\s+(\d+)(?:\s+"((?:[^"\\]|\\.)*)")?\s*$', re.MULTILINE)


def extract_line_map(cpp_text: str) -> List[dict]:
    """Extract the Fortran source mapping from emitted ``#line`` directives.

    Returns a list of ``{"out_line", "in_file", "in_line"}`` entries, one per
    ``#line`` directive in the generated ``.cpp``.  ``out_line`` is the 1-based
    line in the generated file where the directive appears; ``in_line`` is the
    1-based line in the Fortran source (``in_file``).
    """
    out = []
    for m in _LINE_DIRECTIVE_RE.finditer(cpp_text):
        in_line = int(m.group(1))
        in_file = (m.group(2) or "").replace('\\\\', '\\').replace('\\"', '"')
        out_line = cpp_text.count("\n", 0, m.start()) + 1
        out.append({"out_line": out_line, "in_file": in_file,
                    "in_line": in_line})
    return out


def _emit_source_line_directive(stmt: CppStatement, lines: List[str]) -> None:
    """Emit a ``#line`` directive when the statement's Fortran source
    position advances (audit A1 — source mapping for debugging).

    ``#line`` is a standard C/C++ preprocessor directive: it changes the
    reported ``__FILE__``/``__LINE__`` for the remainder of the TU without
    affecting the generated program's behavior, giving debuggers and error
    messages the originating Fortran position.

    Gated on the buffer's ``source_map`` flag — directives are only emitted
    when source mapping is explicitly requested (``--source-map``).
    """
    if not getattr(lines, 'source_map', False):
        return
    loc = getattr(stmt, 'source_loc', None)
    if loc is None:
        return
    file = getattr(loc, 'file', '') or ''
    line = getattr(loc, 'line', 0) or 0
    if not line:
        return
    last = getattr(lines, 'last_loc', None)
    cur = (file, line)
    if last == cur:
        return
    if file:
        esc = file.replace('\\', '\\\\').replace('"', '\\"')
        lines.append(f'#line {line} "{esc}"')
    else:
        lines.append(f'#line {line}')
    try:
        # setattr, not attribute assignment: the buffer may be a plain list
        # (no per-emission state — see the class docstring), and only the
        # _LineBuffer subclass can hold last_loc.  Same read/write idiom as
        # the getattr() calls above, and the except stays the same.
        setattr(lines, 'last_loc', cur)
    except AttributeError:
        pass  # plain list buffer (no mapping tracking) — directive still emitted


# ── Statement / body emission helpers ───────────────────────────

def _is_scalar_fill_init(text: str) -> bool:
    """Whether an array declaration's initializer is a scalar FILL value.

    ``INTEGER :: A(4) = 0`` fills every element with one value, which the
    container's ``(dims, value)`` constructor spells.  Anything else — a
    ``RESHAPE(...)`` call, a function reference, an array variable — is an
    ARRAY-VALUED initializer and initializes the object itself.
    """
    import re as _re
    t = (text or "").strip()
    if not t:
        return False
    if (t.startswith('{"') or t.startswith('{ "')) and t.endswith("}"):
        # A one-element fill value spelled as a brace list is the ELEMENT's
        # initializer, not an array value: `A(4) = {"x"}`.
        return t.count(',') == 0
    # A C++ numeric literal may carry a SUFFIX — the lowering renders a REAL
    # with its width (`5.4321f`, `1.0`, `2.5l`) and an INTEGER with its own
    # (`7u`).  Reading only the bare form classified ``REAL :: array(5) =
    # 5.4321`` as ARRAY-VALUED and emitted ``arr<float> array = 5.4321f``,
    # which no constructor accepts (measured: gap_dg_write_check3).
    if _re.fullmatch(
            r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][-+]?\d+)?'
            r'(?:[fFlL]|[uU][lL]{0,2}|[lL]{1,2}[uU])?', t):
        return True
    if _re.fullmatch(r'[-+]?\d+[uU][lL]{0,2}', t):
        return True
    low = t.lower()
    if low in (".true.", ".false.", "true", "false", "nullptr"):
        return True
    if _re.fullmatch(r'"(?:[^"\\]|\\.)*"', t):
        return True
    if _is_scalar_aggregate_init(t):
        # A TYPE-NAMED brace list is one VALUE of that type — a structure
        # constructor (``dt{}``, ``outer{inner{}, 1}``) or a fixed-width
        # string (``f2c::fstring<2>{"ab"}``) — not an array's element list.
        # It fills every element exactly as a numeric literal does.  A bare
        # ``{...}`` (no type name) stays array-valued: that IS the element
        # list.
        return True
    return False


def _is_scalar_aggregate_init(text: str) -> bool:
    """Whether *text* is ``TypeName{...}`` — ONE value of a named type.

    The braces must BALANCE (a nested constructor is still one value), and
    the prefix must be a type spelling — an identifier, possibly qualified
    or templated (``f2c::fstring<2>``) — never a call or an operator.
    """
    import re as _re
    if text.startswith(ARRAY_AGGREGATE_PREFIXES):
        return False
    m = _re.match(r'[A-Za-z_][A-Za-z0-9_:<>, *]*\{', text)
    if m is None or not text.endswith("}"):
        return False
    depth = 0
    for ch in text[m.end() - 1:]:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


