"""Discriminating variant of the runtime-name authority gap.

Runtime entities (``f2c::resize_like`` and friends) are named by
``src/abi/names.py`` — the single naming authority — so lowering must never
spell one by hand (铁律 2).  ``fix: gap_allocate_source_specifier_unparsed``
introduced ``CppFunctionCall(name="f2c::resize_like", ...)`` in
``src/lowering/stmt_hir.py``, writing the name inline.

The arch guard that is supposed to catch this,
``test_arch_guards.test_no_hardcoded_f2c_runtime_strings``, detects it by the
*substring* ``'"f2c::'`` — a double-quoted spelling only.  The same proxy
therefore survives a cosmetic change:

    CppFunctionCall(name='f2c::resize_like', args=[...])        # quote swap
    CppFunctionCall(name='f2c::' + 'resize_like', args=[...])   # concatenation

Verified: ``'"f2c::' in "name='f2c::resize_like'"`` is ``False``, so the guard
stays green while the invariant is broken again.

This variant pins the invariant structurally instead of by substring: it walks
the same three layers, folds constant-string concatenations, and flags a
string constant beginning with ``f2c::`` in ANY call argument.  It fails on the
pre-fix hand-written literal and on both dodges above, and passes once the name
comes from ``abi.names`` — which is what makes it a discriminator rather than a
restatement of the guard it strengthens.
"""

import ast
import pathlib

SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "alforce"

#: The layers 铁律 2 covers — the same scope the arch guard uses.
_LAYERS = ("passes", "lowering", "cpp_ir")


def _folded_str(node):
    """The string value of *node*, folding ``"a" + "b"`` concatenations.

    Returns ``None`` for anything that is not a (foldable) string constant.
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _folded_str(node.left)
        right = _folded_str(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def test_no_f2c_runtime_name_literal_in_call_args():
    """No runtime name may reach a call as a hand-written ``f2c::`` literal.

    Detection is structural — an ``ast.Constant`` (possibly the fold of a
    constant concatenation) among a call's arguments — so quote style and
    literal splitting cannot evade it.
    """
    violations = []
    for layer in _LAYERS:
        for pyfile in sorted((SRC / layer).glob("*.py")):
            tree = ast.parse(pyfile.read_text(), filename=str(pyfile))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                values = [*node.args, *(kw.value for kw in node.keywords)]
                for arg in values:
                    text = _folded_str(arg)
                    if text is not None and text.startswith("f2c::"):
                        violations.append(
                            f"{layer}/{pyfile.name}:{arg.lineno}: {text!r}")
    assert not violations, (
        "Runtime names must come from the ABI authority "
        "(src/abi/names.py), never from a hand-written \"f2c::\" literal — "
        "including single-quoted or concatenated spellings the substring "
        "guard cannot see (铁律 2).  Violations:\n" + "\n".join(violations)
    )
