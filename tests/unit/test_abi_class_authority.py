"""The argument-ABI class vocabulary must have one authority, and it must hold.

``HirCallArg.arg_abi`` is produced by the classifier and consumed by the
wrappers in ``abi/call_lowering.py`` — two layers that may not import each
other, so the vocabulary is owned by ``src/abi/arg_classes.py``.

Before that authority existed the vocabulary lived only as prose in three
places, and they disagreed: ``hir/nodes.py`` listed seven classes,
``call_lowering``'s docstring listed eight, and ``nodes.py`` named
``subroutine_dummy`` — which no producer anywhere emits.  Worse, the wrapper
ended in an unconditional ``return CppF2CArg(...)`` default, so a class it did
not recognise silently produced ``f2c_arg(x)`` WITHOUT the hidden CHARACTER
length.  A character actual then lost a parameter slot the callee read.

Four things are asserted here, and each is load-bearing:

1. **Derived, not listed.**  The producer set is read out of the source with
   AST (``return "<literal>"``) and the consumer set with a reflection over
   the dispatcher's own source.  Writing either list out by hand would make
   this file a third copy of the thing it guards — the same shape as the
   defect, and it could not fail.
2. **Both directions.**  producer → authority AND authority → consumer.  A
   one-way assertion passes under exactly the mutation that matters: adding a
   producer the wrapper cannot dispatch.
3. **Non-trivial floor.**  A broken walk returns the empty set, which would
   satisfy both directions vacuously.
4. **No stale names.**  ``subroutine_dummy`` is the concrete case.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.abi.arg_classes import (  # noqa: E402
    ARG_ABI_CLASSES,
    MIN_ARG_ABI_CLASSES,
    UnknownArgAbiClass,
    is_known_arg_abi,
    require_arg_abi,
)

ROOT = Path(__file__).resolve().parents[2]

# Files that PRODUCE an arg_abi value.  Names only; the sets come from AST.
_PRODUCER_FILES = [
    "src/passes/call_abi_classifier.py",
    "src/lowering/call_hir.py",
]

# The dispatcher whose ``if abi == "..."`` arms must cover the vocabulary.
_DISPATCH_FILE = "src/abi/call_lowering.py"


def _produced_classes() -> set[str]:
    """Every string literal a producer function RETURNS or ASSIGNS to
    ``arg_abi``.

    Derived from source so a new ``return "xyz"`` or ``a.arg_abi = "xyz"``
    participates automatically.
    Restricted to functions that are *about* classification: a string returned
    for some unrelated reason must not be read as a class.  The filter is
    structural (the value is short, lowercase, identifier-shaped) rather than
    a hand-kept list, so it cannot drift with the vocabulary.
    """
    found: set[str] = set()
    for rel in _PRODUCER_FILES:
        tree = ast.parse((ROOT / rel).read_text())
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            for node in ast.walk(fn):
                # A class is produced by RETURNING it (the classifier's
                # per-shape helpers) or by ASSIGNING it to the argument's
                # ``arg_abi`` (the arms that also stamp a companion field,
                # such as ``poly_rank``).  Reading only ``return`` missed the
                # second form entirely, so a class declared by an assignment
                # was reported as dead even though two sites emit it — the
                # guard was incomplete, not the vocabulary.
                val = None
                if isinstance(node, ast.Return):
                    val = node.value
                elif isinstance(node, ast.Assign) and any(
                        isinstance(t, ast.Attribute) and t.attr == "arg_abi"
                        for t in node.targets):
                    val = node.value
                if not isinstance(val, ast.Constant) or not isinstance(
                        val.value, str):
                    continue
                s = val.value
                if s.isidentifier() and s.islower() and len(s) >= 3:
                    found.add(s)
    return found


def _dispatched_classes() -> set[str]:
    """Every class the wrapper has an ``if abi == "..."`` arm for."""
    src = (ROOT / _DISPATCH_FILE).read_text()
    return set(re.findall(r'if abi == "([a-z_]+)"', src))


class TestNoStaleNames:
    """Requirement 4: every name in the authority must be real."""

    def test_the_authority_has_no_dead_member(self):
        """A class with no producer can never be dispatched — it is dead.

        ``subroutine_dummy`` was exactly this: an arm in the wrapper, a
        mention in two docstrings, and no producer anywhere in the tree.
        """
        produced = _produced_classes()
        dead = sorted(ARG_ABI_CLASSES - produced)
        assert not dead, (
            "the authority declares classes nothing produces (dead entries):\n"
            f"  {dead}\n"
            "Remove them, or give them a producer — an entry that can never "
            "be dispatched makes the completeness check pass for the wrong "
            "reason.")

    def test_the_dispatcher_has_no_dead_arm(self):
        """An arm the wrapper cannot be reached for is dead too."""
        dead = sorted(_dispatched_classes() - ARG_ABI_CLASSES)
        assert not dead, (
            "the dispatcher has arms for classes outside the authority:\n"
            f"  {dead}\n"
            "Either register them in ARG_ABI_CLASSES or delete the arms.")


class TestDerivedBothWays:
    """Requirements 1 and 2: derived sets, asserted in both directions."""

    def test_every_produced_class_is_in_the_authority(self):
        produced = _produced_classes()
        missing = sorted(produced - ARG_ABI_CLASSES)
        assert not missing, (
            "a producer emits classes the authority does not declare:\n"
            f"  {missing}")

    def test_every_authority_class_is_dispatched(self):
        dispatched = _dispatched_classes()
        missing = sorted(ARG_ABI_CLASSES - dispatched)
        assert not missing, (
            "the authority declares classes the dispatcher cannot handle:\n"
            f"  {missing}\n"
            "An unhandled class reaches the trailing default instead of a "
            "real arm.")

    def test_every_dispatched_class_is_produced(self):
        """The reverse of the first: a dispatchable class nothing produces."""
        produced = _produced_classes()
        orphan = sorted(_dispatched_classes() - produced)
        assert not orphan, (
            "the dispatcher handles classes no producer emits:\n"
            f"  {orphan}")


class TestNonTrivial:
    """Requirement 3: the derivation actually found something."""

    def test_the_authority_is_not_trivially_small(self):
        assert len(ARG_ABI_CLASSES) >= MIN_ARG_ABI_CLASSES, (
            f"only {len(ARG_ABI_CLASSES)} classes, floor is "
            f"{MIN_ARG_ABI_CLASSES}")

    def test_the_derivation_actually_found_things(self):
        """Both walks must return a substantial set.

        Without this, a broken walk returning ``set()`` would satisfy the
        containment assertions in both directions and look green.
        """
        assert len(_produced_classes()) >= MIN_ARG_ABI_CLASSES, \
            "the producer AST walk found nothing — the guard is vacuous"
        assert len(_dispatched_classes()) >= MIN_ARG_ABI_CLASSES, \
            "the dispatch reflection found nothing — the guard is vacuous"


class TestUnknownClassesAreLoud:
    """Requirement: an unrecognised class must raise, not fall through."""

    def test_known_names_are_accepted(self):
        for name in ARG_ABI_CLASSES:
            assert is_known_arg_abi(name)
            assert require_arg_abi(name) == name

    def test_an_unknown_name_raises(self):
        assert not is_known_arg_abi("unknown_thing")
        with pytest.raises(UnknownArgAbiClass):
            require_arg_abi("unknown_thing")

    def test_the_wrapper_raises_instead_of_defaulting(self):
        """``wrap_call_arg`` must not answer an unknown class with f2c_arg.

        The old trailing ``return CppF2CArg(...)`` wrapped an unrecognised
        actual WITHOUT the hidden CHARACTER length, so the callee read a
        parameter slot that was never filled.
        """
        from src.abi.call_lowering import wrap_call_arg
        with pytest.raises(UnknownArgAbiClass):
            wrap_call_arg("unknown_thing", _a_var())
        # The dead arm must be gone too, not merely unreachable.
        with pytest.raises(UnknownArgAbiClass):
            wrap_call_arg("subroutine_dummy", _a_var())


def _a_var():
    from src.cpp_ir.expressions import CppVariableRef
    return CppVariableRef(name="x")
