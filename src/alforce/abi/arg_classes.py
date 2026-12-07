"""The argument-ABI class vocabulary — single source of truth.

Every ``HirCallArg`` carries an ``arg_abi`` string saying how the actual
argument crosses the ``void*`` ABI boundary.  The class is PRODUCED by the
classifier (``passes/call_abi_classifier.py``, plus the omitted-dummy
placeholder in ``lowering/call_hir.py``) and CONSUMED by the wrappers in
``abi/call_lowering.py`` — a producer/consumer pair in two layers that may
not import each other, which is why the vocabulary lives here: ``src/abi/``
is imported by ``passes/``, ``lowering/`` and ``cpp_ir/`` alike, and by
nothing in reverse.

Why this is a module and not a comment
-------------------------------------
The vocabulary was previously maintained as prose in three places that had
drifted apart — ``hir/nodes.py``'s ``HirCallArg`` docstring listed seven
classes, ``call_lowering``'s listed eight, and ``nodes.py`` named
``subroutine_dummy``, which has no producer anywhere in the tree.  A class the
wrapper does not recognise fell through ``wrap_call_arg``'s trailing default
and silently produced ``f2c_arg(x)`` with no hidden CHARACTER length, so a
character actual lost its length slot.  Adding a class means touching the
classifier, the wrapper, the hidden-length logic and the counts scanner; a
list that lives in prose cannot fail, so drift produced no signal.

``tests/unit/test_abi_class_authority.py`` is the guard: it derives both the
producer set and the consumer set from the source with AST and reflection,
asserts each is exactly this set in both directions, and pins a lower bound
so a broken walk cannot pass vacuously.

This module is standalone — it must not import ``src.hir`` (enforced by
``tests/unit/test_layer_imports.py``), so it holds strings and pure
predicates only.
"""

from __future__ import annotations

from typing import FrozenSet

# Every class a producer may emit, and every class the wrapper must handle.
ARG_ABI_CLASSES: FrozenSet[str] = frozenset({
    "array",           # whole array / array element passed as a pointer
    "char_star",       # CHARACTER actual: data pointer + hidden length
    "char_star_null",  # non-CHARACTER actual to a CHARACTER*(*) dummy: null + 0
    "class_descriptor",  # actual bound to a POLYMORPHIC (``class(t)``) dummy
                       # of a NATIVE module procedure: address of a
                       # {data, type_info} descriptor with a NULL tag (that
                       # word is the compiler's own vtype slot there)
    "class_descriptor_tagged",  # the same descriptor for a CONVERTED callee,
                       # whose ``f2c::class_desc<T>`` dummy reads the actual's
                       # DYNAMIC type from the tag word
    "contained_proc",  # actual bound to a procedure dummy that names a
                       # CONTAINS (internal) procedure: the closure's code
                       # address, which a closure with no capture-default
                       # already publishes
    "descriptor",      # scalar POINTER/ALLOCATABLE actual: address of the
                       # descriptor OBJECT (not its data() field)
    "external_dummy",  # EXTERNAL dummy: pointer to the caller's procedure arg
    "external_func",   # external FUNCTION: reinterpret_cast<void*>(&fn)
    "literal",         # materialised temporary (no addressable storage)
    "omitted",         # OPTIONAL dummy omitted: a bare nullptr IN ITS SLOT
    "poly_descriptor", # actual bound to an UNLIMITED POLYMORPHIC (``class(*)``)
                       # dummy of a CONVERTED callee: the tag-carrying
                       # descriptor (``runtime/f2c_class_desc.h``), built
                       # from the actual's declared type
    "proc_pointer_ref",  # actual bound to a PROCEDURE-POINTER dummy
                       # (``procedure(iface), pointer :: p``): that dummy is
                       # a POINTER OBJECT of the caller, so the ADDRESS of
                       # the actual's pointer variable crosses the slot
                       # (``void**``) — the reference compiler does the same
                       # (``T (**p)()``), and it is what lets the callee's
                       # ``p => abs`` define the caller's pointer
    "scalar",          # ordinary scalar: address-of
})

# A class that only the wrapper knows about is dead weight (it can never be
# dispatched); one that only the classifier produces silently hits the
# wrapper's default.  Both directions are therefore assertions, not comments.
#
# The floor is the count above, written out rather than derived from the set:
# a truncated set must fail loudly instead of agreeing with itself.
MIN_ARG_ABI_CLASSES = 14

#: The classes whose slot holds the ACTUAL'S OWN OBJECT, so an OPTIONAL
#: dummy forwarding it passes that slot on unchanged.
#:
#: Every polymorphic actual's object IS its descriptor (``poly`` /
#: ``poly_array`` / ``class_desc``), and the received ``_p_*`` ABI slot points
#: at that object — or is null, which is how F2018 15.5.2.12's "absent"
#: travels across a call.  Both halves of that sentence are the reason this
#: is a set of CLASSES and not a per-call-site decision: a wrapper that builds
#: a fresh descriptor from the actual instead (which is what the descriptor
#: BUILDERS do, correctly, for a concrete actual) hands the callee the address
#: of the absent placeholder, and PRESENT() then answers TRUE for a dummy the
#: caller never supplied.
PRESENCE_IN_OBJECT_ABIS: FrozenSet[str] = frozenset({
    "poly_descriptor",
    "class_descriptor",
    "class_descriptor_tagged",
})


def is_known_arg_abi(name: str) -> bool:
    """True when *name* is a class this vocabulary defines."""
    return name in ARG_ABI_CLASSES


class UnknownArgAbiClass(Exception):
    """An ``arg_abi`` value outside ``ARG_ABI_CLASSES`` reached a dispatcher.

    A dispatcher must raise this rather than fall through to a plausible
    default: the default produced a wrapper without the hidden CHARACTER
    length, so an unclassified character actual silently lost a parameter
    slot the callee then read.
    """


def require_arg_abi(name: str) -> str:
    """Return *name* if it is a known class, else raise ``UnknownArgAbiClass``."""
    if name not in ARG_ABI_CLASSES:
        raise UnknownArgAbiClass(
            f"{name!r} is not an argument-ABI class; known classes: "
            f"{sorted(ARG_ABI_CLASSES)}")
    return name
