"""The argument-ABI and PassingKind authorities must hold in both directions.

1. ``ARG_ABI_CLASSES`` in ``src/abi/arg_classes.py`` is the single vocabulary
   for ``src/abi/call_lowering.py::wrap_call_arg``. Both directions are
   checked by AST/regex reflection with a non-trivial floor and no stale names.
2. Path A ``PassingKind`` in ``src/hir/semantic_plans.py`` is produced by
   ``src/passes/operation_plan.py`` and consumed by ``src/lowering/bound_call.py``
   and ``src/lowering/bound_proc.py``.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from alforce.abi.arg_classes import (
    ARG_ABI_CLASSES,
    MIN_ARG_ABI_CLASSES,
    UnknownArgAbiClass,
    is_known_arg_abi,
    require_arg_abi,
)
from alforce.hir.semantic_plans import PassingKind

ROOT = Path(__file__).resolve().parents[2]

_DISPATCH_FILE = "src/alforce/abi/call_lowering.py"
_PASSING_KIND_PRODUCER = "src/alforce/passes/operation_plan.py"
_PASSING_KIND_CONSUMERS = (
    "src/alforce/lowering/bound_call.py",
    "src/alforce/lowering/_call_slot.py",
    "src/alforce/lowering/_call_elemental.py",
    "src/alforce/lowering/_call_fwd.py",
    "src/alforce/lowering/_call_user_func.py",
    "src/alforce/lowering/bound_proc.py",
)


def _dispatched_classes() -> set[str]:
    """Every class the wrapper has an ``if abi == "..."`` arm for."""
    src = (ROOT / _DISPATCH_FILE).read_text(encoding="utf-8")
    return set(re.findall(r'if abi == "([a-z_]+)"', src))


def _passing_kind_refs(rel_path: str) -> set[str]:
    """Every ``PassingKind.<MEMBER>`` attribute referenced in *rel_path*."""
    tree = ast.parse((ROOT / rel_path).read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "PassingKind"
        ):
            found.add(node.attr)
    return found


class TestNoStaleNames:
    def test_the_dispatcher_has_no_dead_arm(self):
        dead = sorted(_dispatched_classes() - ARG_ABI_CLASSES)
        assert not dead, (
            "the dispatcher has arms for classes outside the authority:\n"
            f"  {dead}"
        )

    def test_subroutine_dummy_is_absent_from_authority_and_dispatcher(self):
        assert "subroutine_dummy" not in ARG_ABI_CLASSES
        assert "subroutine_dummy" not in _dispatched_classes()


class TestDerivedBothWays:
    def test_every_authority_class_is_dispatched(self):
        dispatched = _dispatched_classes()
        missing = sorted(ARG_ABI_CLASSES - dispatched)
        assert not missing, (
            "the authority declares classes the dispatcher cannot handle:\n"
            f"  {missing}"
        )

    def test_every_dispatched_class_is_in_authority(self):
        dispatched = _dispatched_classes()
        extra = sorted(dispatched - ARG_ABI_CLASSES)
        assert not extra, (
            "the dispatcher handles classes outside ARG_ABI_CLASSES:\n"
            f"  {extra}"
        )

    def test_path_a_passing_kind_produced_and_consumed_bidirectionally(self):
        # Argument-level PassingKind variants produced by operation_plan and
        # consumed by bound_call/bound_proc (RESULT_BUFFER and ALTERNATE_RETURN
        # are reserved non-slot PassingKind values).
        slot_kinds = {
            PassingKind.BY_REFERENCE.name,
            PassingKind.BY_VALUE.name,
            PassingKind.DESCRIPTOR.name,
        }
        assert len({m.name for m in PassingKind}) >= 3
        produced = _passing_kind_refs(_PASSING_KIND_PRODUCER)
        consumed: set[str] = set()
        for rel in _PASSING_KIND_CONSUMERS:
            consumed |= _passing_kind_refs(rel)
        assert slot_kinds == produced, (
            f"PassingKind vs operation_plan mismatch: missing={slot_kinds - produced}, extra={produced - slot_kinds}"
        )
        assert slot_kinds == consumed, (
            f"PassingKind vs bound lowering mismatch: missing={slot_kinds - consumed}, extra={consumed - slot_kinds}"
        )


class TestNonTrivial:
    def test_the_authority_is_not_trivially_small(self):
        assert len(ARG_ABI_CLASSES) >= MIN_ARG_ABI_CLASSES

    def test_the_derivation_actually_found_things(self):
        assert len(_dispatched_classes()) >= MIN_ARG_ABI_CLASSES


class TestUnknownClassesAreLoud:
    def test_known_names_are_accepted(self):
        for name in ARG_ABI_CLASSES:
            assert is_known_arg_abi(name)
            assert require_arg_abi(name) == name

    def test_an_unknown_name_raises(self):
        assert not is_known_arg_abi("unknown_thing")
        with pytest.raises(UnknownArgAbiClass):
            require_arg_abi("unknown_thing")

    def test_the_wrapper_raises_instead_of_defaulting(self):
        from alforce.abi.call_lowering import wrap_call_arg

        with pytest.raises(UnknownArgAbiClass):
            wrap_call_arg("unknown_thing", _a_var())
        with pytest.raises(UnknownArgAbiClass):
            wrap_call_arg("subroutine_dummy", _a_var())


def _a_var():
    from alforce.cpp_ir.expressions import CppVariableRef

    return CppVariableRef(name="x")
