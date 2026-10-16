"""Binding a structure constructor's actual arguments to its components.

A structure constructor (F2018 7.5.10) is written
``type-name ( actual-arg-spec-list )``: each actual is either POSITIONAL — it
initializes the next component that no earlier actual initialized — or KEYWORD
(``component = expr``), which initializes that named component wherever it sits
in the constructor.  The result is therefore one value per COMPONENT, in the
type's COMPONENT-DECLARATION order — the order an aggregate initializer can be
written in (CppCoreGuidelines C.47: define and initialize data members in
declaration order).

Two consumers need that binding, and they must not answer it differently:

* the HIR→CppIR lowering of a structure constructor used as an expression
  (``lowering/expr_hir._lower_struct_constructor``), which emits a C++ braced
  initializer list;
* the constant-expression fold (``src/param_expr``), which renders one used as
  a named constant's value.  A structure constructor all of whose
  subexpressions are constants IS a constant expression (F2018 10.1.12), so a
  derived-type ``PARAMETER`` — ``TYPE(t), PARAMETER :: P = t(a=1)`` — is
  exactly that case.

The COMPONENT ORDER and the components' own default values are not decided
here: both belong to the type definition, and the caller supplies them from
that authority (``struct_type_map`` over ``ctx.struct_defs``, which
``TypeDeclPass`` builds from the HIR structure definitions) rather than this
module re-deriving them.
"""

from __future__ import annotations
from typing import Any, List, Optional, Sequence, Tuple, Union

from src.hir.nodes import HirCallArg, HirExpr

# One component of a derived type: its (lower-case) name and its DECLARED
# default value, already rendered as C++ text — or ``None`` when the component
# declares no default.  The rendered text comes from the struct definition
# (``CppStructMember.init``), which is where the default is materialized; it is
# C++ text rather than an HIR expression, which is why
# :func:`ordered_component_values` may answer text.
Component = Tuple[str, Any]


def struct_type_map(struct_defs: Any) -> dict:
    """``{struct_name: [Component, ...]}`` from the type-definition table.

    ``struct_defs`` is the file-keyed derived-type authority (``ctx.struct_defs``,
    produced by ``TypeDeclPass`` from the HIR structure definitions).  Key
    presence means "this name is a derived type of this program", which is how
    the two consumers tell a structure constructor apart from a function call —
    a type with no components still answers an empty component list and must
    not be mistaken for an unknown name.
    """
    result: dict = {}
    for file_defs in (struct_defs or {}).values():
        for sd in file_defs:
            result[sd.name] = [(m.name, m.init) for m in sd.members]
    return result


# The rendered form of "initialize this component the default way": an empty
# braced list.  A component that declares no default of its own is
# value-initialized by C++ (zero for a fundamental, the default constructor
# for a class), which is exactly what Fortran does for a component with no
# default initialization.
DEFAULT_INIT_TEXT = "{}"


def ordered_component_values(args: Sequence[Any],
                             components: Sequence[Component],
                             keyword_pairs: Sequence[Any] = ()
                             ) -> List[Union[HirExpr, str]]:
    """One value per component of *components*, in declaration order.

    *args* are the constructor's actuals in source order — bare ``HirExpr``
    nodes, or the ``HirCallArg`` wrappers a classified call carries (the
    lowering path unwraps its arguments before calling and the fold does not,
    so both spellings are accepted here rather than at each call site).
    *keyword_pairs* is the constructor's recorded ``(component_name,
    actual_index)`` association (``HirFunctionCall.keyword_args``, F2018
    R1520) — the parser carries it by NAME, and reading it here is what keeps
    the association out of the operand's SHAPE (a positional actual spelled
    ``a = b`` used to be indistinguishable from a keyword one).

    A component named by a keyword actual takes that actual's value; failing
    that it takes the next positional actual no earlier component consumed
    (F2018 7.5.10.2: a positional actual cannot follow a keyword one, so the
    leading run of positional actuals is exactly the leading run of
    components).

    An element of the result is either an ``HirExpr`` to be lowered/folded, or
    a ``str`` of already-rendered C++ text — the meaning a component that no
    actual initialized must carry:

    * a TRAILING run of such components is dropped, so the struct's own
      default member initializers apply, exactly as they do for a Fortran
      component the constructor omitted (and the shortest, most Fortran-like
      spelling falls out of the same rule);
    * a component in the MIDDLE cannot be dropped — the braced list is
      positional, and omitting the element would shift every later value into
      the wrong slot — so it carries its own declared default, or the empty
      braced list when it declares none.
    """
    assigned = _bind_actuals(args, components, keyword_pairs)
    # Dropping the trailing unassigned run is what lets a component's declared
    # default apply: a C++ braced list that stops early leaves the remaining
    # members to their default member initializers, while an element written
    # for them would override that default with the element's own value.
    end = len(assigned)
    while end and assigned[end - 1] is None:
        end -= 1

    ordered: List[Union[HirExpr, str]] = []
    for i in range(end):
        value = assigned[i]
        if value is not None:
            ordered.append(value)
        else:
            ordered.append(components[i][1] or DEFAULT_INIT_TEXT)
    return ordered


def component_value(member: str, args: Sequence[Any],
                    components: Sequence[Component],
                    keyword_pairs: Sequence[Any] = ()
                    ) -> Optional[Union[HirExpr, str]]:
    """The value component *member* has in the constructor ``T(...)``, or None.

    The same binding as :func:`ordered_component_values`, read as a VALUE
    query instead of as an aggregate initializer — the answer a constant
    expression ``T(...)%member`` needs (F2018 7.5.10.2):

    * a component an actual initialized takes that actual's value;
    * a component no actual initialized takes its own declared default
      (R742 ``component-init``), which the type definition already carries as
      rendered C++ text — reported as that text, since a default IS a
      constant and needs no folding;
    * a component with NEITHER has an UNDEFINED value in the constructor's
      result, which is not a constant, so nothing is answered for it and the
      caller keeps its loud fallback rather than inventing a zero.

    ``None`` for a name that is not a component of the type: the constructor
    bindings are the only thing this module knows about a type, and a
    reference to something that is not among them cannot be answered here.
    """
    idx = next((i for i, (name, _d) in enumerate(components)
                if name == (member or "").lower()), None)
    if idx is None:
        return None
    bound = _bind_actuals(args, components, keyword_pairs)
    if bound[idx] is not None:
        return bound[idx]
    return components[idx][1] or None


def _bind_actuals(args: Sequence[Any], components: Sequence[Component],
                  keyword_pairs: Sequence[Any] = ()
                  ) -> List[Optional[HirExpr]]:
    """One entry per COMPONENT, in declaration order: the actual that
    initializes it, or ``None`` when no actual did.

    The association rule, stated once (F2018 7.5.10.2/7.5.10.3): a KEYWORD
    actual (``component = expr``) initializes the component it names wherever
    it sits, and each POSITIONAL actual initializes the next component no
    earlier actual consumed.  Which actuals are keywords, and which component
    each one names, is the call's recorded binding
    (``HirFunctionCall.keyword_args``; ``src/hir/keyword_args.py`` is the
    association RULE and the parser states the binding for one call).  Reading
    the binding rather than the operand's SHAPE is what keeps a positional
    actual spelled ``a = b`` out of it — the shape test cannot tell the two
    apart, and the parser can.
    """
    kw_values: dict = {}
    positional: List[Any] = []
    by_index = {i: str(n).lower() for (n, i) in (keyword_pairs or [])}
    for i, arg in enumerate(args or []):
        arg = arg.expr if isinstance(arg, HirCallArg) else arg
        kw_name = by_index.get(i)
        if kw_name is not None:
            kw_values[kw_name] = arg
        else:
            positional.append(arg)

    bound: List[Optional[HirExpr]] = []
    pos_idx = 0
    for name, _default in components:
        if name in kw_values:
            bound.append(kw_values[name])
        elif pos_idx < len(positional):
            bound.append(positional[pos_idx])
            pos_idx += 1
        else:
            bound.append(None)
    return bound
