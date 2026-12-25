"""Structural guarded Boolean domain used by the source-condition pipeline."""

from __future__ import annotations

import ast
import hashlib
import operator
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import TypeVar

from alforce.hir.semantic_values import GuardExpressionPart, GuardedValue, GuardID
from alforce.hir.source_model import (
    GuardAtomRecord, GuardDomainSnapshot, GuardGroupRecord,
)


class Proof(Enum):
    YES = "yes"
    NO = "no"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class GuardAtom:
    key: str
    source_key: tuple[str | int, ...]
    epoch_key: tuple[str | int, ...]
    tokens: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GuardGroup:
    key: str
    arm_guards: tuple[GuardID, ...]
    complete: bool


def guard_domain_from_data(data: Mapping[str, object]) -> GuardDomainSnapshot:
    """Restore a guard snapshot serialized with source-event records."""
    def tuple_tree(value: object) -> object:
        if isinstance(value, list):
            return tuple(tuple_tree(item) for item in value)
        return value

    def guard(value: object) -> GuardID:
        if isinstance(value, Mapping):
            value = value["expression_key"]
        tree = tuple_tree(value)
        if not isinstance(tree, tuple):
            raise ValueError("serialized GuardID expression_key must be a tuple")
        return GuardID(tree)

    max_atoms = data["max_atoms"]
    atoms_data = data["atoms"]
    groups_data = data["groups"]
    constraints_data = data["constraints"]
    unknowns_data = data["unknowns"]
    if (not isinstance(max_atoms, int) or not isinstance(atoms_data, list)
            or not isinstance(groups_data, list)
            or not isinstance(constraints_data, list)
            or not isinstance(unknowns_data, list)):
        raise ValueError("malformed serialized GuardDomainSnapshot")
    atoms = tuple(GuardAtomRecord(
        str(item["key"]), tuple(item["source_key"]),
        tuple(item["epoch_key"]), tuple(item["tokens"]))
        for item in atoms_data if isinstance(item, Mapping))
    groups = tuple(GuardGroupRecord(
        str(item["key"]), tuple(guard(value) for value in item["arm_guards"]),
        bool(item["complete"]))
        for item in groups_data if isinstance(item, Mapping))
    if len(atoms) != len(atoms_data) or len(groups) != len(groups_data):
        raise ValueError("malformed guard atom/group record")
    return GuardDomainSnapshot(
        max_atoms, atoms, groups,
        tuple(guard(value) for value in constraints_data),
        tuple(str(value) for value in unknowns_data))


_TRUE = GuardID(("bool", 1))
_FALSE = GuardID(("bool", 0))
#: Namespace prefix separating an ``unknown`` atom's solver variable from an
#: ordinary atom's. Both are keyed by a digest of the atom's identity, so the
#: two key spaces must stay apart in an assignment.
_UNKNOWN_VAR_PREFIX = "unknown:"
_GUARD_SORT_KEY = operator.attrgetter("digest")
_MAX_TRUTH_TABLE_ATOMS = 8
_TT_FULL_MASKS: tuple[int, ...] = tuple(
    (1 << (1 << k)) - 1 for k in range(_MAX_TRUTH_TABLE_ATOMS + 1)
)


def _build_tt_var_masks() -> tuple[tuple[int, ...], ...]:
    tables: list[tuple[int, ...]] = [()]
    for k in range(1, _MAX_TRUTH_TABLE_ATOMS + 1):
        n_bits = 1 << k
        var_masks: list[int] = []
        for i in range(k):
            period = 1 << (i + 1)
            half = 1 << i
            block = ((1 << half) - 1) << half
            mask = 0
            for shift in range(0, n_bits, period):
                mask |= block << shift
            var_masks.append(mask)
        tables.append(tuple(var_masks))
    return tuple(tables)


_TT_VAR_MASKS: tuple[tuple[int, ...], ...] = _build_tt_var_masks()


def _is_literal(guard: GuardID) -> bool:
    tag = guard.tag
    if tag == "atom" or tag == "unknown":
        return True
    if tag == "not" and len(guard.children) == 1:
        ctag = guard.children[0].tag
        return ctag == "atom" or ctag == "unknown"
    return False


def _is_trivially_falsifiable(guard: GuardID) -> bool:
    """True when *guard* definitely has a falsifying assignment (not a tautology)."""
    if _is_literal(guard):
        return True
    if guard.tag == "and":
        return any(_is_literal(c) for c in guard.children)
    return False


@dataclass(slots=True)
class _ConstraintComponent:
    mask: int
    guards: list[GuardID]
    extra_clauses: list[GuardID]
    sat: Proof | None
    version: int


def _unwrap_neg_lit(guard: GuardID) -> tuple[GuardID, bool]:
    if guard._tag == "not" and len(guard._children) == 1:
        return guard._children[0], False
    return guard, True


def _is_unknown_lit(guard: GuardID) -> bool:
    return guard.tag == "unknown" or (
        guard.tag == "not" and len(guard.children) == 1
        and guard.children[0].tag == "unknown"
    )


def _digest(value: object) -> str:
    return hashlib.sha256(repr(value).encode("utf-8")).hexdigest()


class GuardArena:
    """Canonical Boolean expressions with bounded exact propositional proof.

    CPP integer expressions with no unresolved identifiers are folded exactly.
    Other conditions remain source/epoch-keyed atoms. Exhausting the proof
    budget returns UNKNOWN; it never chooses a build's macro configuration.
    """

    def __init__(self, max_atoms: int = 64) -> None:
        if max_atoms < 0:
            raise ValueError("max_atoms must be non-negative")
        self.max_atoms = max_atoms
        self._atoms: dict[str, GuardAtom] = {}
        self._groups: dict[str, GuardGroup] = {}
        self._constraints: list[GuardID] = []
        self._unknowns: set[str] = set()
        self._var_to_idx: dict[str, int] = {}
        self._atom_mask_cache: dict[GuardID, int] = {}
        self._indexed_constraints: int = 0
        self._indexed_constraint_set: set[GuardID] = set()
        self._all_constraints_mask: int = 0
        self._has_false_constraint: bool = False
        self._bit_to_comp: dict[int, int] = {}
        self._comp_parent: dict[int, int] = {}
        self._comps: dict[int, _ConstraintComponent] = {}
        self._bin_imp_pos: dict[GuardID, list[tuple[GuardID, bool]]] = {}
        self._bin_imp_neg: dict[GuardID, list[tuple[GuardID, bool]]] = {}
        self._next_comp_id: int = 0
        self._next_comp_version: int = 0
        self._unchecked_comps: set[int] = set()
        self._constraints_sat: Proof | None = Proof.YES
        self._unconstrained_sat_cache: dict[GuardID, Proof] = {}
        self._unconstrained_may_sat: set[GuardID] = set()
        self._constrained_sat_cache: dict[
            GuardID, tuple[int | tuple[int, ...], Proof]
        ] = {}
        self._constrained_may_sat: dict[GuardID, int | tuple[int, ...]] = {}
        self._prop_comp_cache: dict[GuardID | frozenset[GuardID], Proof] = {}
        self._not_cache: dict[GuardID, GuardID] = {}
        self._and_nodes: dict[tuple[GuardID, ...], GuardID] = {}
        self._or_nodes: dict[tuple[GuardID, ...], GuardID] = {}
        self._and2_cache: dict[tuple[GuardID, GuardID], GuardID] = {}
        self._or2_cache: dict[tuple[GuardID, GuardID], GuardID] = {}

    def _make_and(self, items: Iterable[GuardID]) -> GuardID:
        ordered = tuple(sorted(items, key=_GUARD_SORT_KEY))
        cached = self._and_nodes.get(ordered)
        if cached is not None:
            return cached
        ek: tuple[GuardExpressionPart, ...] = ("and", *(g.expression_key for g in ordered))
        node = GuardID.make("and", ordered, ek)
        self._and_nodes[ordered] = node
        return node

    def _make_or(self, items: Iterable[GuardID]) -> GuardID:
        ordered = tuple(sorted(items, key=_GUARD_SORT_KEY))
        cached = self._or_nodes.get(ordered)
        if cached is not None:
            return cached
        ek: tuple[GuardExpressionPart, ...] = ("or", *(g.expression_key for g in ordered))
        node = GuardID.make("or", ordered, ek)
        self._or_nodes[ordered] = node
        return node

    @classmethod
    def from_snapshot(cls, snapshot: GuardDomainSnapshot) -> GuardArena:
        """Create an independent mutable proof arena from an immutable domain."""
        arena = cls(snapshot.max_atoms)
        arena._atoms = {
            atom.key: GuardAtom(atom.key, atom.source_key, atom.epoch_key, atom.tokens)
            for atom in snapshot.atoms
        }
        arena._groups = {
            group.key: GuardGroup(group.key, group.arm_guards, group.complete)
            for group in snapshot.groups
        }
        arena._constraints = list(snapshot.constraints)
        arena._unknowns = set(snapshot.unknowns)
        return arena

    def snapshot(self) -> GuardDomainSnapshot:
        """Export all proof state as immutable, deterministic source data."""
        return GuardDomainSnapshot(
            self.max_atoms,
            tuple(GuardAtomRecord(atom.key, atom.source_key, atom.epoch_key, atom.tokens)
                  for _key, atom in sorted(self._atoms.items())),
            tuple(GuardGroupRecord(group.key, group.arm_guards, group.complete)
                  for _key, group in sorted(self._groups.items())),
            tuple(sorted(set(self._constraints), key=_GUARD_SORT_KEY)),
            tuple(sorted(self._unknowns)),
        )

    @staticmethod
    def true() -> GuardID:
        return _TRUE

    @staticmethod
    def false() -> GuardID:
        return _FALSE

    def atom(self, source_key: tuple[str | int, ...],
             epoch_key: tuple[str | int, ...],
             tokens: tuple[str, ...]) -> GuardID:
        atom_key = _digest((source_key, epoch_key, tokens))
        self._atoms.setdefault(
            atom_key, GuardAtom(atom_key, source_key, epoch_key, tokens))
        return GuardID.make("atom", (), ("atom", atom_key))

    def exclusive_selectors(
        self, source_key: tuple[str | int, ...],
        epoch_key: tuple[str | int, ...], labels: tuple[str, ...],
        *, require_cover: bool = False,
    ) -> tuple[GuardID, ...]:
        """Create exclusive configuration guards, optionally covering the domain."""
        selectors = tuple(self.atom(
            ("selector", *source_key, label), epoch_key,
            ("candidate", label)) for label in labels)
        for index, left in enumerate(selectors):
            for right in selectors[index + 1:]:
                self._add_constraint(self.not_(self.and_(left, right)))
        if require_cover:
            if not selectors:
                raise ValueError("a complete selector universe needs an explicit empty-set arm")
            self._add_constraint(self.or_(*selectors))
        return selectors

    def condition(self, source_key: tuple[str | int, ...],
                  epoch_key: tuple[str | int, ...],
                  tokens: tuple[str, ...],
                  macros: Mapping[str, int | None] | None = None) -> GuardID:
        if macros is None:
            text = "".join(tokens).strip()
            defined_match = re.fullmatch(
                r"defined\s*(?:\(\s*([A-Za-z_]\w*)\s*\)|([A-Za-z_]\w*))",
                text,
            )
            if defined_match:
                return self.macro_defined(
                    epoch_key, defined_match.group(1) or defined_match.group(2))
            identifier_match = re.fullmatch(r"[A-Za-z_]\w*", text)
            if identifier_match:
                return self.macro_truth(epoch_key, identifier_match.group(0))
            comparison = re.fullmatch(
                r"\(?\s*([A-Za-z_]\w*)\s*\)?\s*(==|!=)\s*0", text)
            if comparison:
                truth = self.macro_truth(epoch_key, comparison.group(1))
                return truth if comparison.group(2) == "!=" else self.not_(truth)
            comparison = re.fullmatch(
                r"0\s*(==|!=)\s*\(?\s*([A-Za-z_]\w*)\s*\)?", text)
            if comparison:
                truth = self.macro_truth(epoch_key, comparison.group(2))
                return truth if comparison.group(1) == "!=" else self.not_(truth)
            ordered = re.fullmatch(
                r"\(?\s*([A-Za-z_]\w*)\s*\)?\s*(>=|<=|>|<)\s*0", text)
            if ordered:
                name, op = ordered.groups()
                positive = self.macro_positive(epoch_key, name)
                negative = self.macro_negative(epoch_key, name)
                if op == ">":
                    return positive
                if op == "<":
                    return negative
                if op == ">=":
                    return self.not_(negative)
                return self.not_(positive)
        folded = _fold_cpp_condition(tokens, macros)
        if folded is not None:
            return self.true() if folded else self.false()
        text = "".join(tokens)
        if macros is not None:
            identifier_match = re.fullmatch(r"\s*([A-Za-z_]\w*)\s*", text)
            if (identifier_match
                    and macros.get(identifier_match.group(1), 0) is None):
                return self.macro_nonzero(epoch_key, identifier_match.group(1))
            comparison = re.fullmatch(
                r"\s*([A-Za-z_]\w*)\s*(==|!=)\s*0\s*", text)
            if comparison and macros.get(comparison.group(1), 0) is None:
                value = self.macro_nonzero(epoch_key, comparison.group(1))
                return value if comparison.group(2) == "!=" else self.not_(value)
            comparison = re.fullmatch(
                r"\s*0\s*(==|!=)\s*([A-Za-z_]\w*)\s*", text)
            if comparison and macros.get(comparison.group(2), 0) is None:
                value = self.macro_nonzero(epoch_key, comparison.group(2))
                return value if comparison.group(1) == "!=" else self.not_(value)
            ordered = re.fullmatch(
                r"\s*([A-Za-z_]\w*)\s*(>=|<=|>|<)\s*0\s*", text)
            if ordered and macros.get(ordered.group(1), 0) is None:
                name, op = ordered.groups()
                positive = self.macro_positive(epoch_key, name)
                negative = self.macro_negative(epoch_key, name)
                if op == ">":
                    return positive
                if op == "<":
                    return negative
                if op == ">=":
                    return self.not_(negative)
                return self.not_(positive)
        unresolved_macro_value = macros is not None and any(
            value is None and re.search(rf"\b{re.escape(name)}\b", text)
            for name, value in macros.items())
        if ((macros is None and re.search(r"\b[A-Za-z_]\w*\b", text))
                or unresolved_macro_value):
            return self.unknown(source_key, epoch_key, tokens)
        return self.atom(source_key, epoch_key, tokens)

    def unknown(self, source_key: tuple[str | int, ...],
                epoch_key: tuple[str | int, ...],
                tokens: tuple[str, ...]) -> GuardID:
        """Return the opaque proposition spelled by *tokens* in *epoch_key*.

        A condition's truth is a function of the macro environment it is
        evaluated in, not of the line that spells it.  Two ``#if`` directives
        with the same residual tokens in the same environment denote the SAME
        proposition, so an import guarded by one and a declaration guarded by
        the other must share one unknown variable; keying by ``source_key``
        instead makes them independent and every cross-site coverage proof
        collapses to PROOF_UNKNOWN.  ``source_key`` is therefore not part of
        the identity — consumers pass the directive site only as provenance.
        """
        del source_key
        key = _digest(("unknown", epoch_key, tokens))
        self._unknowns.add(key)
        return GuardID.make("unknown", (), ("unknown", key))

    def defined(self, source_key: tuple[str | int, ...],
                epoch_key: tuple[str | int, ...], name: str,
                macros: Mapping[str, int | None] | None) -> GuardID:
        if macros is not None:
            return self.true() if name in macros else self.false()
        del source_key
        return self.macro_defined(epoch_key, name)

    def macro_defined(self, epoch_key: tuple[str | int, ...], name: str) -> GuardID:
        return self.atom(("macro-defined", name), epoch_key, ("defined", name))

    def macro_truth(self, epoch_key: tuple[str | int, ...], name: str) -> GuardID:
        defined = self.macro_defined(epoch_key, name)
        nonzero = self.macro_nonzero(epoch_key, name)
        # Undefined identifiers have value zero, so nonzero implies defined.
        self._add_constraint(self.or_(self.not_(nonzero), defined))
        return self.and_(defined, nonzero)

    def macro_nonzero(self, epoch_key: tuple[str | int, ...],
                      name: str) -> GuardID:
        return self.atom(("macro-nonzero", name), epoch_key,
                         ("nonzero", name))

    def macro_positive(self, epoch_key: tuple[str | int, ...],
                       name: str) -> GuardID:
        positive = self.atom(("macro-value-positive", name), epoch_key,
                             ("value", name, ">", "0"))
        nonzero = self.macro_nonzero(epoch_key, name)
        self._add_constraint(self.or_(self.not_(positive), nonzero))
        defined = self.macro_defined(epoch_key, name)
        self._add_constraint(self.or_(self.not_(positive), defined))
        return positive

    def macro_negative(self, epoch_key: tuple[str | int, ...],
                       name: str) -> GuardID:
        negative = self.atom(("macro-value-negative", name), epoch_key,
                             ("value", name, "<", "0"))
        nonzero = self.macro_nonzero(epoch_key, name)
        self._add_constraint(self.or_(self.not_(negative), nonzero))
        defined = self.macro_defined(epoch_key, name)
        self._add_constraint(self.or_(self.not_(negative), defined))
        return negative

    def choice(self, source_key: tuple[str | int, ...],
               epoch_key: tuple[str | int, ...],
               conditions: tuple[tuple[str, ...] | None, ...],
               macros: Mapping[str, int | None] | None = None) -> tuple[GuardID, ...]:
        """Return disjoint guards for ordered if/elif/else conditions.

        A `None` condition denotes the final else arm. The caller must pass
        source order and declare whether the group is complete.
        """
        if not conditions:
            raise ValueError("conditional group must contain at least one arm")
        if any(cond is None for cond in conditions[:-1]):
            raise ValueError("else arm must be last")
        arms: list[GuardID] = []
        preceding = self.false()
        for index, condition_tokens in enumerate(conditions):
            if condition_tokens is None:
                arm_guard = self.not_(preceding)
            else:
                cond = self.condition(
                    (*source_key, index), epoch_key, condition_tokens, macros)
                arm_guard = self.and_(self.not_(preceding), cond)
                preceding = self.or_(preceding, cond)
            arms.append(arm_guard)
        group_key = _digest((source_key, epoch_key, conditions))
        self._groups[group_key] = GuardGroup(
            group_key, tuple(arms), conditions[-1] is None)
        return tuple(arms)

    def _contains_complement_pair(self, guards: tuple[GuardID, ...]) -> bool:
        """Whether *guards* holds a guard together with its exact complement.

        The pairing is checked on the operands as given, BEFORE ``and_``/``or_``
        flatten a compound guard into its parts.  After flattening, ``not_(X)``
        stays one opaque operand while X's parts are separate operands, so an
        exact complement can no longer be recognised by key.  Detecting it here
        collapses the term at construction time instead of leaving the
        contradiction for the solver to rediscover on every query.  At least
        one side of a complement pair is always a ``not`` node, so checking
        ``g.children[0] in present`` avoids allocating negated guards.
        """
        negated = [g.children[0] for g in guards if g.tag == "not" and g.children]
        if not negated:
            return False
        present = set(guards)
        return any(inner in present for inner in negated)

    def and_(self, *guards: GuardID) -> GuardID:
        n = len(guards)
        if n == 0:
            return _TRUE
        if n == 1:
            return guards[0]
        if n == 2:
            a, b = guards
            if a is _FALSE or b is _FALSE:
                return _FALSE
            if a is _TRUE:
                return b
            if b is _TRUE or a is b:
                return a
            if a == _FALSE or b == _FALSE:
                return _FALSE
            if a == _TRUE:
                return b
            if b == _TRUE or a == b:
                return a
            if (
                (a.tag == "not" and a.children and a.children[0] == b)
                or (b.tag == "not" and b.children and b.children[0] == a)
            ):
                return _FALSE
            pair = (a, b)
            cached = self._and2_cache.get(pair)
            if cached is not None:
                return cached
        else:
            if self._contains_complement_pair(guards):
                return _FALSE
            if all(g is _TRUE or g == _TRUE for g in guards):
                return _TRUE
        items: set[GuardID] = set()
        for guard in guards:
            if guard is _FALSE or guard == _FALSE:
                return _FALSE
            if guard is _TRUE or guard == _TRUE:
                continue
            if guard._tag == "and":
                items.update(guard._children)
            else:
                items.add(guard)
        if not items:
            return _TRUE
        if len(items) == 1:
            res = next(iter(items))
            if n == 2:
                self._and2_cache[(guards[0], guards[1])] = res
            return res

        negated_in_items: set[GuardID] = set()
        neg_ands: list[tuple[GuardID | None, tuple[GuardID, ...]]] | None = None
        neg_ors: list[tuple[GuardID, tuple[GuardID, ...]]] | None = None
        unions: list[tuple[GuardID, tuple[GuardID, ...]]] | None = None
        for item in items:
            tag = item._tag
            if tag == "not" and item._children:
                inner = item._children[0]
                if inner in items:
                    return _FALSE
                negated_in_items.add(inner)
                inner_tag = inner._tag
                if inner_tag == "and":
                    if neg_ands is None:
                        neg_ands = [(item, inner._children)]
                    else:
                        neg_ands.append((item, inner._children))
                elif inner_tag == "or":
                    if neg_ors is None:
                        neg_ors = [(item, inner._children)]
                    else:
                        neg_ors.append((item, inner._children))
            elif tag == "or":
                if unions is None:
                    unions = [(item, item._children)]
                else:
                    unions.append((item, item._children))

        # Joint unit-propagation fixpoint over disjunctions, negated
        # disjunctions, and negated conjunctions:
        #   - A & ((A & B) | (!A & C)) -> A & B (drops subsumed unions,
        #     propagates when <=1 live arm remains, and avoids allocating new
        #     fragmented multi-arm or() nodes when >=2 arms remain live)
        #   - A & B & !((A & B) | C) -> FALSE; A & !((!A & B) | C) -> A & !C
        #     (keeps unrelated not(or(...)) compact instead of shattering it
        #     into K separate not(and(...)) conjuncts)
        #   - A & !(A & B) -> A & !B, !A & !(A & B) -> !A
        if unions is not None or neg_ors is not None or neg_ands is not None:
            neg_isdisjoint = negated_in_items.isdisjoint
            derived: list[GuardID] | None = None

            while True:
                added_fact = False

                if unions:
                    w = 0
                    for entry_u in unions:
                        orig_u, arms = entry_u
                        if orig_u not in items:
                            continue
                        satisfied = False
                        live_arm: GuardID | None = None
                        live_count = 0
                        for arm in arms:
                            if arm in items:
                                satisfied = True
                                break
                            if live_count >= 2:
                                if arm._tag == "and":
                                    for part in arm._children:
                                        if part not in items:
                                            break
                                    else:
                                        satisfied = True
                                        break
                                continue
                            if arm in negated_in_items or (
                                arm._tag == "not"
                                and arm._children
                                and arm._children[0] in items
                            ):
                                continue
                            if arm._tag == "and":
                                all_true = True
                                arm_false = False
                                for part in arm._children:
                                    if part in items:
                                        continue
                                    if part in negated_in_items or (
                                        part._tag == "not"
                                        and part._children
                                        and part._children[0] in items
                                    ):
                                        arm_false = True
                                        break
                                    all_true = False
                                if arm_false:
                                    continue
                                if all_true:
                                    satisfied = True
                                    break
                            live_count += 1
                            live_arm = arm
                        if satisfied:
                            items.discard(orig_u)
                            continue
                        if live_count == 0:
                            return _FALSE
                        if live_count == 1 and live_arm is not None:
                            items.discard(orig_u)
                            if derived is None:
                                derived = [live_arm]
                            else:
                                derived.append(live_arm)
                            continue
                        unions[w] = entry_u
                        w += 1
                    del unions[w:]

                if neg_ors:
                    w = 0
                    for entry_no in neg_ors:
                        orig_no, arms = entry_no
                        if orig_no not in items:
                            continue
                        live_arm_no: GuardID | None = None
                        live_count_no = 0
                        for arm in arms:
                            if arm in items:
                                return _FALSE
                            if live_count_no >= 2:
                                if arm._tag == "and":
                                    for part in arm._children:
                                        if part not in items:
                                            break
                                    else:
                                        return _FALSE
                                continue
                            if arm in negated_in_items or (
                                arm._tag == "not"
                                and arm._children
                                and arm._children[0] in items
                            ):
                                continue
                            if arm._tag == "and":
                                all_true = True
                                arm_false = False
                                for part in arm._children:
                                    if part in items:
                                        continue
                                    if part in negated_in_items or (
                                        part._tag == "not"
                                        and part._children
                                        and part._children[0] in items
                                    ):
                                        arm_false = True
                                        break
                                    all_true = False
                                if arm_false:
                                    continue
                                if all_true:
                                    return _FALSE
                            live_count_no += 1
                            live_arm_no = arm
                        if live_count_no == 0:
                            items.discard(orig_no)
                            negated_in_items.discard(orig_no._children[0])
                            continue
                        if live_count_no == 1 and live_arm_no is not None:
                            items.discard(orig_no)
                            negated_in_items.discard(orig_no._children[0])
                            ng = self.not_(live_arm_no)
                            if derived is None:
                                derived = [ng]
                            else:
                                derived.append(ng)
                            continue
                        neg_ors[w] = entry_no
                        w += 1
                    del neg_ors[w:]

                if neg_ands:
                    w = 0
                    for entry_na in neg_ands:
                        orig_g, sub = entry_na
                        if orig_g is not None and orig_g not in items:
                            continue
                        if not neg_isdisjoint(sub):
                            if orig_g is not None:
                                items.discard(orig_g)
                                negated_in_items.discard(orig_g._children[0])
                            continue
                        falsified = False
                        has_present = False
                        for s in sub:
                            if s in items:
                                has_present = True
                            elif s._tag == "not" and s._children and s._children[0] in items:
                                falsified = True
                                break
                        if falsified:
                            if orig_g is not None:
                                items.discard(orig_g)
                                negated_in_items.discard(orig_g._children[0])
                            continue
                        if not has_present:
                            neg_ands[w] = entry_na
                            w += 1
                            continue
                        rem = tuple(s for s in sub if s not in items)
                        if not rem:
                            return _FALSE
                        if orig_g is not None:
                            items.discard(orig_g)
                            negated_in_items.discard(orig_g._children[0])
                        if len(rem) == 1:
                            ng_na = self.not_(rem[0])
                            if derived is None:
                                derived = [ng_na]
                            else:
                                derived.append(ng_na)
                            continue
                        neg_ands[w] = (None, rem)
                        w += 1
                    del neg_ands[w:]

                if derived:
                    while derived:
                        f = derived.pop()
                        if f is _FALSE or f == _FALSE:
                            return _FALSE
                        if f is _TRUE or f == _TRUE:
                            continue
                        ftag = f._tag
                        if ftag == "and":
                            derived.extend(f._children)
                            continue
                        if ftag == "not" and f._children:
                            finner = f._children[0]
                            if finner in items:
                                return _FALSE
                            if f not in items:
                                items.add(f)
                                negated_in_items.add(finner)
                                added_fact = True
                                finner_tag = finner._tag
                                if finner_tag == "and":
                                    if neg_ands is None:
                                        neg_ands = [(f, finner._children)]
                                    else:
                                        neg_ands.append((f, finner._children))
                                elif finner_tag == "or":
                                    if neg_ors is None:
                                        neg_ors = [(f, finner._children)]
                                    else:
                                        neg_ors.append((f, finner._children))
                        else:
                            if f in negated_in_items:
                                return _FALSE
                            if f not in items:
                                items.add(f)
                                added_fact = True
                                if ftag == "or":
                                    if unions is None:
                                        unions = [(f, f._children)]
                                    else:
                                        unions.append((f, f._children))

                if not added_fact:
                    break

            if neg_ands:
                for orig_g, sub in neg_ands:
                    if orig_g is None:
                        mat = self.not_(self._make_and(sub))
                        if mat._children[0] in items:
                            return _FALSE
                        items.add(mat)
            if not items:
                return _TRUE

        if len(items) == 1:
            res = next(iter(items))
        else:
            res = self._make_and(items)
        if n == 2:
            self._and2_cache[(guards[0], guards[1])] = res
        return res

    def or_(self, *guards: GuardID) -> GuardID:
        n = len(guards)
        if n == 0:
            return _FALSE
        if n == 1:
            return guards[0]
        # Dual of the pre-flatten complement test in ``and_``.
        if self._contains_complement_pair(guards):
            return _TRUE
        if n == 2:
            a, b = guards
            if a is _TRUE or b is _TRUE:
                return _TRUE
            if a is _FALSE:
                return b
            if b is _FALSE or a is b:
                return a
            if a == _TRUE or b == _TRUE:
                return _TRUE
            if a == _FALSE:
                return b
            if b == _FALSE or a == b:
                return a
            pair = (a, b)
            cached = self._or2_cache.get(pair)
            if cached is not None:
                return cached
        elif all(g is _FALSE or g == _FALSE for g in guards):
            return _FALSE
        items: set[GuardID] = set()
        for guard in guards:
            if guard == _TRUE:
                return _TRUE
            if guard == _FALSE:
                continue
            if guard.tag == "or":
                items.update(guard.children)
            else:
                items.add(guard)
        if not items:
            return _FALSE
        for item in items:
            if self.not_(item) in items:
                return _TRUE
        if len(items) == 1:
            return next(iter(items))
        if 2 <= len(items) <= 32:
            clauses: list[frozenset[GuardID]] = []
            seen_clauses: set[frozenset[GuardID]] = set()
            for g in items:
                cl = frozenset(g.children if g.tag == "and" else (g,))
                if cl not in seen_clauses:
                    seen_clauses.add(cl)
                    clauses.append(cl)

            changed = True
            while changed:
                changed = False
                # Absorption: drop strict supersets of another clause.
                filtered = [
                    c for i, c in enumerate(clauses)
                    if not any(i != j and other < c for j, other in enumerate(clauses))
                ]
                if len(filtered) != len(clauses):
                    clauses = filtered
                    changed = True
                    continue
                # Unit complement reduction: A | (!A & X) -> A | X.
                n_cl = len(clauses)
                for i in range(n_cl):
                    ci = clauses[i]
                    if len(ci) != 1:
                        continue
                    lit = next(iter(ci))
                    if _is_unknown_lit(lit):
                        continue
                    neg_lit = self.not_(lit)
                    for j in range(n_cl):
                        if j == i or neg_lit not in clauses[j]:
                            continue
                        reduced = clauses[j] - {neg_lit}
                        if not reduced:
                            return _TRUE
                        next_clauses = [
                            c for idx, c in enumerate(clauses) if idx != j
                        ]
                        if reduced not in next_clauses:
                            next_clauses.append(reduced)
                        clauses = next_clauses
                        changed = True
                        break
                    if changed:
                        break
                if changed:
                    continue
                # Complementary pair resolution: (X & A) | (X & !A) -> X.
                for i in range(n_cl):
                    ci = clauses[i]
                    for j in range(i + 1, n_cl):
                        cj = clauses[j]
                        if len(ci) != len(cj):
                            continue
                        d1 = ci - cj
                        d2 = cj - ci
                        if len(d1) == 1 and len(d2) == 1:
                            k1 = next(iter(d1))
                            k2 = next(iter(d2))
                            if not _is_unknown_lit(k1) and self.not_(k1) == k2:
                                merged = ci & cj
                                if not merged:
                                    return _TRUE
                                next_clauses = [
                                    c for idx, c in enumerate(clauses)
                                    if idx != i and idx != j
                                ]
                                if merged not in next_clauses:
                                    next_clauses.append(merged)
                                clauses = next_clauses
                                changed = True
                                break
                    if changed:
                        break

            simplified: list[GuardID] = []
            for cl in clauses:
                if len(cl) == 1:
                    simplified.append(next(iter(cl)))
                else:
                    simplified.append(self.and_(*cl))
            if len(simplified) == 1:
                res = simplified[0]
            else:
                res = self._make_or(simplified)
            if n == 2:
                self._or2_cache[(guards[0], guards[1])] = res
            return res
        res = self._make_or(items)
        if n == 2:
            self._or2_cache[(guards[0], guards[1])] = res
        return res

    def not_(self, guard: GuardID) -> GuardID:
        if guard is _TRUE or guard == _TRUE:
            return _FALSE
        if guard is _FALSE or guard == _FALSE:
            return _TRUE
        if guard.tag == "not" and guard.children:
            return guard.children[0]
        cached = self._not_cache.get(guard)
        if cached is not None:
            return cached
        res = GuardID.make("not", (guard,), ("not", guard.expression_key))
        self._not_cache[guard] = res
        self._not_cache[res] = guard
        return res

    def restrict(self, guard: GuardID,
                 assignments: Mapping[GuardID, bool]) -> GuardID:
        memo: dict[GuardID, GuardID] = {}
        stack: list[tuple[GuardID, bool]] = [(guard, False)]
        while stack:
            node, ready = stack.pop()
            if node in memo:
                continue
            if node in assignments:
                memo[node] = _TRUE if assignments[node] else _FALSE
                continue
            tag = node.tag
            if tag not in ("not", "and", "or"):
                memo[node] = node
                continue
            if not ready:
                stack.append((node, True))
                for child in node.children:
                    if child not in memo:
                        stack.append((child, False))
                continue
            if tag == "not":
                memo[node] = self.not_(memo[node.children[0]])
            elif tag == "and":
                memo[node] = self.and_(*(memo[c] for c in node.children))
            else:
                memo[node] = self.or_(*(memo[c] for c in node.children))
        return memo[guard]

    def _var_bit(self, key: str) -> int:
        idx = self._var_to_idx.get(key)
        if idx is None:
            idx = len(self._var_to_idx)
            self._var_to_idx[key] = idx
        return 1 << idx

    def _atom_mask(self, guard: GuardID) -> int:
        while guard.tag == "not" and guard.children:
            guard = guard.children[0]
        cached = self._atom_mask_cache.get(guard)
        if cached is not None:
            return cached
        cache = self._atom_mask_cache
        stack: list[tuple[GuardID, bool]] = [(guard, False)]
        while stack:
            node, ready = stack.pop()
            while node.tag == "not" and node.children:
                node = node.children[0]
            if node in cache:
                continue
            tag = node.tag
            if tag == "atom":
                cache[node] = self._var_bit(str(node.expression_key[1]))
                continue
            if tag == "unknown":
                cache[node] = self._var_bit(
                    _UNKNOWN_VAR_PREFIX + str(node.expression_key[1])
                )
                continue
            if tag not in ("and", "or"):
                cache[node] = 0
                continue
            if not ready:
                stack.append((node, True))
                for child in node.children:
                    while child.tag == "not" and child.children:
                        child = child.children[0]
                    if child not in cache:
                        stack.append((child, False))
                continue
            mask = 0
            for child in node.children:
                while child.tag == "not" and child.children:
                    child = child.children[0]
                mask |= cache[child]
            cache[node] = mask
        return cache[guard]

    def _contains_unknown(self, guard: GuardID) -> bool:
        return guard.has_unknown

    def _add_constraint(self, constraint: GuardID) -> None:
        if self._indexed_constraints != len(self._constraints):
            self._sync_constraints()
        if constraint in self._indexed_constraint_set:
            return
        self._constraints.append(constraint)
        self._indexed_constraints = len(self._constraints)
        self._index_constraint(constraint)

    def _sync_constraints(self) -> None:
        constraints = self._constraints
        n = len(constraints)
        while self._indexed_constraints < n:
            c = constraints[self._indexed_constraints]
            self._indexed_constraints += 1
            self._index_constraint(c)

    def _find_comp(self, cid: int) -> int:
        parent = self._comp_parent
        root = cid
        while parent[root] != root:
            root = parent[root]
        cur = cid
        while parent[cur] != root:
            nxt = parent[cur]
            parent[cur] = root
            cur = nxt
        return root

    def _index_constraint(self, constraint: GuardID) -> None:
        if constraint in self._indexed_constraint_set:
            return
        self._indexed_constraint_set.add(constraint)
        if constraint is _TRUE or constraint == _TRUE:
            return
        if constraint is _FALSE or constraint == _FALSE:
            self._has_false_constraint = True
            self._constraints_sat = Proof.NO
            return
        c_mask = self._atom_mask(constraint)
        if c_mask == 0:
            if self._solve_formula(constraint, mask=0) is Proof.NO:
                self._has_false_constraint = True
                self._constraints_sat = Proof.NO
            return
        is_binary = self._index_binary_implication(constraint)
        overlap = c_mask & self._all_constraints_mask
        if overlap == 0:
            cid = self._next_comp_id
            self._next_comp_id += 1
            self._next_comp_version += 1
            self._comp_parent[cid] = cid
            self._comps[cid] = _ConstraintComponent(
                c_mask,
                [constraint],
                [] if is_binary else [constraint],
                None,
                self._next_comp_version,
            )
            m = c_mask
            while m:
                lsb = m & -m
                self._bit_to_comp[lsb.bit_length() - 1] = cid
                m ^= lsb
            self._all_constraints_mask |= c_mask
            self._unchecked_comps.add(cid)
            if self._constraints_sat is not Proof.NO:
                self._constraints_sat = None
            return
        roots: list[int] = []
        seen_roots: set[int] = set()
        m = overlap
        while m:
            lsb = m & -m
            root = self._find_comp(self._bit_to_comp[lsb.bit_length() - 1])
            if root not in seen_roots:
                seen_roots.add(root)
                roots.append(root)
            m ^= lsb
        target = max(roots, key=lambda r: len(self._comps[r].guards))
        target_comp = self._comps[target]
        for r in roots:
            if r == target:
                continue
            other = self._comps.pop(r)
            self._comp_parent[r] = target
            self._unchecked_comps.discard(r)
            target_comp.mask |= other.mask
            target_comp.guards.extend(other.guards)
            if other.extra_clauses:
                target_comp.extra_clauses.extend(other.extra_clauses)
        new_bits = c_mask & ~self._all_constraints_mask
        m = new_bits
        while m:
            lsb = m & -m
            self._bit_to_comp[lsb.bit_length() - 1] = target
            m ^= lsb
        target_comp.mask |= c_mask
        target_comp.guards.append(constraint)
        if not is_binary:
            target_comp.extra_clauses.append(constraint)
        target_comp.sat = None
        self._next_comp_version += 1
        target_comp.version = self._next_comp_version
        self._all_constraints_mask |= c_mask
        self._unchecked_comps.add(target)
        if self._constraints_sat is not Proof.NO:
            self._constraints_sat = None

    def _add_bin_imp(
        self, src: GuardID, src_pol: bool, dst: GuardID, dst_pol: bool
    ) -> None:
        table = self._bin_imp_pos if src_pol else self._bin_imp_neg
        edges = table.get(src)
        if edges is None:
            table[src] = [(dst, dst_pol)]
        else:
            edges.append((dst, dst_pol))

    def _index_binary_implication(self, constraint: GuardID) -> bool:
        """Index binary ``or(a, b)`` or ``not(and(a, b))`` into implication maps."""
        tag = constraint._tag
        ch = constraint._children
        if tag == "or" and len(ch) == 2:
            g1, p1 = _unwrap_neg_lit(ch[0])
            g2, p2 = _unwrap_neg_lit(ch[1])
            self._add_bin_imp(g1, not p1, g2, p2)
            self._add_bin_imp(g2, not p2, g1, p1)
            return True
        if (
            tag == "not"
            and len(ch) == 1
            and ch[0]._tag == "and"
            and len(ch[0]._children) == 2
        ):
            sub = ch[0]._children
            g1, p1 = _unwrap_neg_lit(sub[0])
            g2, p2 = _unwrap_neg_lit(sub[1])
            self._add_bin_imp(g1, p1, g2, not p2)
            self._add_bin_imp(g2, p2, g1, not p1)
            return True
        return False

    def _ensure_constraints_checked(self) -> Proof:
        if self._indexed_constraints != len(self._constraints):
            self._sync_constraints()
        if self._has_false_constraint:
            self._constraints_sat = Proof.NO
            return Proof.NO
        if self._constraints_sat is not None and not self._unchecked_comps:
            return self._constraints_sat
        if self._unchecked_comps:
            for cid in list(self._unchecked_comps):
                comp = self._comps.get(cid)
                if comp is None:
                    continue
                comp.sat = self._solve_formula_conj(
                    tuple(comp.guards),
                    comp.mask,
                    any(g.has_unknown for g in comp.guards),
                )
            self._unchecked_comps.clear()
        overall = Proof.YES
        for comp in self._comps.values():
            if comp.sat is Proof.NO:
                overall = Proof.NO
                break
            if comp.sat is Proof.UNKNOWN:
                overall = Proof.UNKNOWN
        self._constraints_sat = overall
        return overall

    def _overlapping_components(
        self, overlap: int
    ) -> tuple[list[int], int | tuple[int, ...]]:
        roots: list[int] = []
        seen: set[int] = set()
        m = overlap
        while m:
            lsb = m & -m
            root = self._find_comp(self._bit_to_comp[lsb.bit_length() - 1])
            if root not in seen:
                seen.add(root)
                roots.append(root)
            m ^= lsb
        if len(roots) == 1:
            return roots, self._comps[roots[0]].version
        versions = [self._comps[r].version for r in roots]
        versions.sort()
        return roots, tuple(versions)

    def _eval_truth_table_conj(
        self, conjuncts: tuple[GuardID, ...], mask: int
    ) -> tuple[int, int]:
        """Evaluate conjunction of *conjuncts* over all 2**k truth assignments."""
        k = mask.bit_count()
        full_mask = _TT_FULL_MASKS[k]
        var_tt: dict[int, int] = {}
        if k > 0:
            tt_table = _TT_VAR_MASKS[k]
            m = mask
            local_idx = 0
            while m:
                lsb = m & -m
                var_tt[lsb] = tt_table[local_idx]
                local_idx += 1
                m ^= lsb
        memo: dict[GuardID, int] = {}
        total_tt = full_mask
        for root in conjuncts:
            if root not in memo:
                stack: list[tuple[GuardID, bool]] = [(root, False)]
                while stack:
                    node, ready = stack.pop()
                    if node in memo:
                        continue
                    tag = node.tag
                    if tag == "bool":
                        memo[node] = full_mask if node.expression_key[1] else 0
                        continue
                    if tag == "atom" or tag == "unknown":
                        memo[node] = var_tt[self._atom_mask(node)]
                        continue
                    if tag not in ("not", "and", "or"):
                        raise ValueError(f"unknown guard expression tag: {tag!r}")
                    if not ready:
                        stack.append((node, True))
                        for child in node.children:
                            if child not in memo:
                                stack.append((child, False))
                        continue
                    if tag == "not":
                        memo[node] = full_mask ^ memo[node.children[0]]
                    elif tag == "and":
                        acc = full_mask
                        for c in node.children:
                            acc &= memo[c]
                        memo[node] = acc
                    else:
                        acc = 0
                        for c in node.children:
                            acc |= memo[c]
                        memo[node] = acc
            total_tt &= memo[root]
            if total_tt == 0:
                return 0, full_mask
        return total_tt, full_mask

    def _dpll_satisfiable_conj(
        self, conjuncts: tuple[GuardID, ...], mask: int, *, max_branches: int = 8192
    ) -> Proof:
        bit_to_lit: dict[int, int] = {}
        m = mask
        next_var = 1
        while m:
            lsb = m & -m
            bit_to_lit[lsb] = next_var << 1
            next_var += 1
            m ^= lsb

        unit_lits: list[int] = []
        bin_flat: list[int] = []
        long_raw: list[list[int]] = []
        memo: dict[GuardID, int] = {}
        atom_mask = self._atom_mask

        def encode_node(target: GuardID) -> int:
            nonlocal next_var
            cached = memo.get(target)
            if cached is not None:
                return cached
            st_node: list[GuardID] = [target]
            st_ready: list[bool] = [False]
            while st_node:
                node = st_node.pop()
                ready = st_ready.pop()
                if node in memo:
                    continue
                tag = node.tag
                if tag == "bool":
                    memo[node] = 1 if node.expression_key[1] else 0
                    continue
                if tag == "atom" or tag == "unknown":
                    memo[node] = bit_to_lit[atom_mask(node)]
                    continue
                if tag not in ("not", "and", "or"):
                    raise ValueError(f"unknown guard expression tag: {tag!r}")
                if not ready:
                    st_node.append(node)
                    st_ready.append(True)
                    for child in node.children:
                        if child not in memo:
                            st_node.append(child)
                            st_ready.append(False)
                    continue
                if tag == "not":
                    memo[node] = memo[node.children[0]] ^ 1
                elif tag == "and":
                    subs = [memo[c] for c in node.children]
                    if not subs:
                        lit = 1
                    elif len(subs) == 1:
                        lit = subs[0]
                    else:
                        lit = next_var << 1
                        next_var += 1
                        neg_lit = lit ^ 1
                        for c in subs:
                            bin_flat.append(neg_lit)
                            bin_flat.append(c)
                        long_raw.append([lit, *(c ^ 1 for c in subs)])
                    memo[node] = lit
                else:
                    subs = [memo[c] for c in node.children]
                    if not subs:
                        lit = 0
                    elif len(subs) == 1:
                        lit = subs[0]
                    else:
                        lit = next_var << 1
                        next_var += 1
                        neg_lit = lit ^ 1
                        for c in subs:
                            bin_flat.append(lit)
                            bin_flat.append(c ^ 1)
                        long_raw.append([neg_lit, *subs])
                    memo[node] = lit
            return memo[target]

        req_node: list[GuardID] = list(conjuncts)
        req_pos: list[bool] = [True] * len(conjuncts)
        while req_node:
            node = req_node.pop()
            pos = req_pos.pop()
            tag = node.tag
            if tag == "not" and len(node.children) == 1:
                req_node.append(node.children[0])
                req_pos.append(not pos)
                continue
            if pos and tag == "and":
                for child in node.children:
                    req_node.append(child)
                    req_pos.append(True)
                continue
            if not pos and tag == "or":
                for child in node.children:
                    req_node.append(child)
                    req_pos.append(False)
                continue
            if pos and tag == "or":
                children = node.children
                n_ch = len(children)
                if n_ch == 0:
                    return Proof.NO
                if n_ch == 1:
                    unit_lits.append(encode_node(children[0]))
                elif n_ch == 2:
                    # Encode both operands before appending: encode_node also
                    # appends Tseitin binary-clause pairs into bin_flat.
                    l0 = encode_node(children[0])
                    l1 = encode_node(children[1])
                    bin_flat.append(l0)
                    bin_flat.append(l1)
                else:
                    long_raw.append([encode_node(c) for c in children])
                continue
            if not pos and tag == "and":
                children = node.children
                n_ch = len(children)
                if n_ch == 0:
                    return Proof.NO
                if n_ch == 1:
                    unit_lits.append(encode_node(children[0]) ^ 1)
                elif n_ch == 2:
                    l0 = encode_node(children[0]) ^ 1
                    l1 = encode_node(children[1]) ^ 1
                    bin_flat.append(l0)
                    bin_flat.append(l1)
                else:
                    long_raw.append([encode_node(c) ^ 1 for c in children])
                continue
            lit = encode_node(node)
            unit_lits.append(lit if pos else (lit ^ 1))

        n_vars = next_var - 1
        n_lits = (n_vars + 1) << 1
        val: list[int] = [0] * n_lits
        trail: list[int] = []
        bin_implies: dict[int, list[int]] = {}
        watches: dict[int, list[list[int]]] = {}
        activity: list[float] = [0.0] * (n_vars + 1)

        for u in unit_lits:
            if u == 0:
                return Proof.NO
            if u == 1:
                continue
            vu = val[u]
            if vu == -1:
                return Proof.NO
            if vu == 0:
                val[u] = 1
                val[u ^ 1] = -1
                trail.append(u)

        for idx in range(0, len(bin_flat), 2):
            a = bin_flat[idx]
            b = bin_flat[idx + 1]
            if a == 1 or b == 1 or a == (b ^ 1):
                continue
            if a == 0:
                if b == 0:
                    return Proof.NO
                vb = val[b]
                if vb == -1:
                    return Proof.NO
                if vb == 0:
                    val[b] = 1
                    val[b ^ 1] = -1
                    trail.append(b)
                continue
            if b == 0 or a == b:
                va = val[a]
                if va == -1:
                    return Proof.NO
                if va == 0:
                    val[a] = 1
                    val[a ^ 1] = -1
                    trail.append(a)
                continue
            na = a ^ 1
            nb = b ^ 1
            lst = bin_implies.get(na)
            if lst is None:
                bin_implies[na] = [b]
            else:
                lst.append(b)
            lst = bin_implies.get(nb)
            if lst is None:
                bin_implies[nb] = [a]
            else:
                lst.append(a)
            activity[a >> 1] += 2.0
            activity[b >> 1] += 2.0

        for cl in long_raw:
            taut = False
            dedup: list[int] = []
            seen_lits: set[int] = set()
            for lit in cl:
                if lit == 1:
                    taut = True
                    break
                if lit == 0:
                    continue
                if (lit ^ 1) in seen_lits:
                    taut = True
                    break
                if lit not in seen_lits:
                    seen_lits.add(lit)
                    dedup.append(lit)
            if taut:
                continue
            cl_len = len(dedup)
            if cl_len == 0:
                return Proof.NO
            if cl_len == 1:
                u = dedup[0]
                vu = val[u]
                if vu == -1:
                    return Proof.NO
                if vu == 0:
                    val[u] = 1
                    val[u ^ 1] = -1
                    trail.append(u)
            elif cl_len == 2:
                a, b = dedup[0], dedup[1]
                na = a ^ 1
                nb = b ^ 1
                lst = bin_implies.get(na)
                if lst is None:
                    bin_implies[na] = [b]
                else:
                    lst.append(b)
                lst = bin_implies.get(nb)
                if lst is None:
                    bin_implies[nb] = [a]
                else:
                    lst.append(a)
                activity[a >> 1] += 2.0
                activity[b >> 1] += 2.0
            else:
                w0, w1 = dedup[0], dedup[1]
                wl = watches.get(w0)
                if wl is None:
                    watches[w0] = [dedup]
                else:
                    wl.append(dedup)
                wl = watches.get(w1)
                if wl is None:
                    watches[w1] = [dedup]
                else:
                    wl.append(dedup)
                for lit in dedup:
                    activity[lit >> 1] += 1.0

        bump = 1.0
        activity_dirty = False

        def propagate(qhead: int) -> bool:
            nonlocal bump, activity_dirty
            while qhead < len(trail):
                p = trail[qhead]
                qhead += 1
                imp = bin_implies.get(p)
                if imp is not None:
                    for q in imp:
                        vq = val[q]
                        if vq == -1:
                            activity[p >> 1] += bump
                            activity[q >> 1] += bump
                            bump *= 1.05
                            activity_dirty = True
                            if bump > 1e100:
                                for idx in range(1, n_vars + 1):
                                    activity[idx] *= 1e-100
                                bump *= 1e-100
                            return False
                        if vq == 0:
                            val[q] = 1
                            val[q ^ 1] = -1
                            trail.append(q)
                neg_p = p ^ 1
                wlist = watches.get(neg_p)
                if wlist is None:
                    continue
                i = 0
                wlen = len(wlist)
                while i < wlen:
                    cl = wlist[i]
                    if cl[0] == neg_p:
                        cl[0], cl[1] = cl[1], cl[0]
                    first = cl[0]
                    if val[first] == 1:
                        i += 1
                        continue
                    found = False
                    for k in range(2, len(cl)):
                        lit = cl[k]
                        if val[lit] != -1:
                            cl[1], cl[k] = lit, neg_p
                            wl_lit = watches.get(lit)
                            if wl_lit is None:
                                watches[lit] = [cl]
                            else:
                                wl_lit.append(cl)
                            wlen -= 1
                            wlist[i] = wlist[wlen]
                            wlist.pop()
                            found = True
                            break
                    if found:
                        continue
                    if val[first] == -1:
                        for lit in cl:
                            activity[lit >> 1] += bump
                        bump *= 1.05
                        activity_dirty = True
                        if bump > 1e100:
                            for idx in range(1, n_vars + 1):
                                activity[idx] *= 1e-100
                            bump *= 1e-100
                        return False
                    val[first] = 1
                    val[first ^ 1] = -1
                    trail.append(first)
                    i += 1
            return True

        if not propagate(0):
            return Proof.NO

        # Branch on all constrained variables (both original atoms and Tseitin
        # gate variables): branching on shared Tseitin subformulas avoids
        # exponential truth-table enumeration over independent multi-atom
        # subguards.
        active_vars = sorted(
            (v for v in range(1, n_vars + 1) if activity[v] > 0.0),
            key=activity.__getitem__,
            reverse=True,
        )
        n_active = len(active_vars)
        order_pos = 0
        dec_var: list[int] = []
        dec_saved: list[int] = []
        dec_tried: list[bool] = []
        budget = max_branches

        while True:
            best_var = 0
            if not activity_dirty:
                while order_pos < n_active:
                    v = active_vars[order_pos]
                    order_pos += 1
                    if val[v << 1] == 0:
                        best_var = v
                        break
            else:
                best_act = -1.0
                for v in active_vars:
                    if val[v << 1] == 0:
                        act = activity[v]
                        if act > best_act:
                            best_act = act
                            best_var = v
            if best_var == 0:
                return Proof.YES

            if budget <= 0:
                return Proof.UNKNOWN
            budget -= 1

            saved = len(trail)
            lit = best_var << 1
            val[lit] = 1
            val[lit ^ 1] = -1
            trail.append(lit)
            dec_var.append(best_var)
            dec_saved.append(saved)
            dec_tried.append(False)

            while not propagate(saved):
                while dec_var:
                    d_var = dec_var.pop()
                    d_saved = dec_saved.pop()
                    tried_second = dec_tried.pop()
                    while len(trail) > d_saved:
                        u = trail.pop()
                        val[u] = 0
                        val[u ^ 1] = 0
                    if not tried_second:
                        neg_lit = (d_var << 1) | 1
                        val[neg_lit] = 1
                        val[neg_lit ^ 1] = -1
                        trail.append(neg_lit)
                        dec_var.append(d_var)
                        dec_saved.append(d_saved)
                        dec_tried.append(True)
                        saved = d_saved
                        break
                else:
                    return Proof.NO

    @staticmethod
    def _has_structural_contradiction(conjuncts: tuple[GuardID, ...]) -> bool:
        """Zero-allocation unit-propagation check for over-budget conjunctions.

        Detects structural contradictions such as ``A & B & !(A & B)`` or
        ``A & !B & (B | !A)`` without allocating any new ``GuardID`` nodes or
        touching ``GuardArena`` intern caches. Sound: returns ``True`` only
        when *conjuncts* is provably unsatisfiable (``Proof.NO``).
        """
        pos: set[GuardID] = set()
        neg: set[GuardID] = set()
        pending_true: list[GuardID] = list(conjuncts)
        pending_false: list[GuardID] = []
        neg_and_clauses: list[tuple[GuardID, ...]] = []
        or_clauses: list[tuple[GuardID, ...]] = []

        while True:
            while pending_true or pending_false:
                while pending_true:
                    g = pending_true.pop()
                    if g is _TRUE:
                        continue
                    if g is _FALSE:
                        return True
                    tag = g._tag
                    if tag == "and":
                        pending_true.extend(g._children)
                        continue
                    if tag == "not" and g._children:
                        pending_false.append(g._children[0])
                        continue
                    if tag == "bool":
                        if g.expression_key[1]:
                            continue
                        return True
                    if g in neg:
                        return True
                    if g not in pos:
                        pos.add(g)
                        if tag == "or":
                            or_clauses.append(g._children)
                while pending_false:
                    g = pending_false.pop()
                    if g is _FALSE:
                        continue
                    if g is _TRUE:
                        return True
                    tag = g._tag
                    if tag == "not" and g._children:
                        pending_true.append(g._children[0])
                        continue
                    if tag == "or":
                        pending_false.extend(g._children)
                        continue
                    if tag == "bool":
                        if not g.expression_key[1]:
                            continue
                        return True
                    if g in pos:
                        return True
                    if g not in neg:
                        neg.add(g)
                        if tag == "and":
                            neg_and_clauses.append(g._children)

            changed = False
            if neg_and_clauses:
                w = 0
                for sub in neg_and_clauses:
                    unknown_lit: GuardID | None = None
                    unknown_count = 0
                    satisfied = False
                    for s in sub:
                        if s in pos:
                            continue
                        if s in neg or s is _FALSE:
                            satisfied = True
                            break
                        if s._tag == "not" and s._children:
                            inner = s._children[0]
                            if inner in pos:
                                satisfied = True
                                break
                            if inner in neg:
                                continue
                        elif s is _TRUE:
                            continue
                        unknown_count += 1
                        if unknown_count == 1:
                            unknown_lit = s
                        else:
                            break
                    if satisfied:
                        continue
                    if unknown_count == 0:
                        return True
                    if unknown_count == 1 and unknown_lit is not None:
                        pending_false.append(unknown_lit)
                        changed = True
                    else:
                        neg_and_clauses[w] = sub
                        w += 1
                del neg_and_clauses[w:]

            if or_clauses:
                w = 0
                for sub in or_clauses:
                    unknown_lit = None
                    unknown_count = 0
                    satisfied = False
                    for s in sub:
                        if s in pos or s is _TRUE:
                            satisfied = True
                            break
                        if s in neg or s is _FALSE:
                            continue
                        if s._tag == "not" and s._children:
                            inner = s._children[0]
                            if inner in neg:
                                satisfied = True
                                break
                            if inner in pos:
                                continue
                        unknown_count += 1
                        if unknown_count == 1:
                            unknown_lit = s
                        else:
                            break
                    if satisfied:
                        continue
                    if unknown_count == 0:
                        return True
                    if unknown_count == 1 and unknown_lit is not None:
                        pending_true.append(unknown_lit)
                        changed = True
                    else:
                        or_clauses[w] = sub
                        w += 1
                del or_clauses[w:]

            if not changed:
                return False

    def _has_structural_contradiction_indexed(
        self, guard: GuardID, roots: list[int] | None
    ) -> bool:
        """Unit-propagation over *guard* plus indexed binary constraint edges.

        Avoids copying and scanning all O(C) binary constraints in overlapping
        components on every over-budget query; only binary constraints adjacent
        to assigned literals and non-binary ``extra_clauses`` are visited.
        """
        pos: set[GuardID] = set()
        neg: set[GuardID] = set()
        pending_true: list[GuardID] = [guard]
        if roots is not None:
            for r in roots:
                extra = self._comps[r].extra_clauses
                if extra:
                    pending_true.extend(extra)
        pending_false: list[GuardID] = []
        neg_and_clauses: list[tuple[GuardID, ...]] = []
        or_clauses: list[tuple[GuardID, ...]] = []
        imp_pos = self._bin_imp_pos if roots is not None else None
        imp_neg = self._bin_imp_neg if roots is not None else None

        while True:
            while pending_true or pending_false:
                while pending_true:
                    g = pending_true.pop()
                    if g is _TRUE:
                        continue
                    if g is _FALSE:
                        return True
                    tag = g._tag
                    if tag == "and":
                        pending_true.extend(g._children)
                        continue
                    if tag == "not" and g._children:
                        pending_false.append(g._children[0])
                        continue
                    if tag == "bool":
                        if g.expression_key[1]:
                            continue
                        return True
                    if g in neg:
                        return True
                    if g not in pos:
                        pos.add(g)
                        if tag == "or":
                            or_clauses.append(g._children)
                        if imp_pos is not None:
                            imps = imp_pos.get(g)
                            if imps is not None:
                                for tgt, pol in imps:
                                    if pol:
                                        pending_true.append(tgt)
                                    else:
                                        pending_false.append(tgt)
                while pending_false:
                    g = pending_false.pop()
                    if g is _FALSE:
                        continue
                    if g is _TRUE:
                        return True
                    tag = g._tag
                    if tag == "not" and g._children:
                        pending_true.append(g._children[0])
                        continue
                    if tag == "or":
                        pending_false.extend(g._children)
                        continue
                    if tag == "bool":
                        if not g.expression_key[1]:
                            continue
                        return True
                    if g in pos:
                        return True
                    if g not in neg:
                        neg.add(g)
                        if tag == "and":
                            neg_and_clauses.append(g._children)
                        if imp_neg is not None:
                            imps = imp_neg.get(g)
                            if imps is not None:
                                for tgt, pol in imps:
                                    if pol:
                                        pending_true.append(tgt)
                                    else:
                                        pending_false.append(tgt)

            changed = False
            if neg_and_clauses:
                w = 0
                for sub in neg_and_clauses:
                    unknown_lit: GuardID | None = None
                    unknown_count = 0
                    satisfied = False
                    for s in sub:
                        if s in pos:
                            continue
                        if s in neg or s is _FALSE:
                            satisfied = True
                            break
                        if s._tag == "not" and s._children:
                            inner = s._children[0]
                            if inner in pos:
                                satisfied = True
                                break
                            if inner in neg:
                                continue
                        elif s is _TRUE:
                            continue
                        unknown_count += 1
                        if unknown_count == 1:
                            unknown_lit = s
                        else:
                            break
                    if satisfied:
                        continue
                    if unknown_count == 0:
                        return True
                    if unknown_count == 1 and unknown_lit is not None:
                        pending_false.append(unknown_lit)
                        changed = True
                    else:
                        neg_and_clauses[w] = sub
                        w += 1
                del neg_and_clauses[w:]

            if or_clauses:
                w = 0
                for sub in or_clauses:
                    unknown_lit = None
                    unknown_count = 0
                    satisfied = False
                    for s in sub:
                        if s in pos or s is _TRUE:
                            satisfied = True
                            break
                        if s in neg or s is _FALSE:
                            continue
                        if s._tag == "not" and s._children:
                            inner = s._children[0]
                            if inner in neg:
                                satisfied = True
                                break
                            if inner in pos:
                                continue
                        unknown_count += 1
                        if unknown_count == 1:
                            unknown_lit = s
                        else:
                            break
                    if satisfied:
                        continue
                    if unknown_count == 0:
                        return True
                    if unknown_count == 1 and unknown_lit is not None:
                        pending_true.append(unknown_lit)
                        changed = True
                    else:
                        or_clauses[w] = sub
                        w += 1
                del or_clauses[w:]

            if not changed:
                return False

    def _solve_propositional_conj(
        self, conjuncts: tuple[GuardID, ...], mask: int
    ) -> Proof:
        n_atoms = mask.bit_count()
        if n_atoms > self.max_atoms:
            return (
                Proof.NO
                if self._has_structural_contradiction(conjuncts)
                else Proof.UNKNOWN
            )
        if n_atoms <= _MAX_TRUTH_TABLE_ATOMS:
            tt, _full = self._eval_truth_table_conj(conjuncts, mask)
            return Proof.YES if tt != 0 else Proof.NO
        # Decompose top-level conjunctions into atom-disjoint components so
        # independent sub-guards solve via O(1) literals / <=8-atom truth tables
        # instead of running DPLL over the combined formula.
        comp_masks: list[int] = []
        comp_items: list[list[GuardID]] = []
        atom_mask = self._atom_mask
        stack: list[GuardID] = list(conjuncts)
        while stack:
            item = stack.pop()
            if item.tag == "and":
                stack.extend(item.children)
                continue
            imask = atom_mask(item)
            if imask == 0:
                if item is _FALSE or item == _FALSE:
                    return Proof.NO
                if item is _TRUE or item == _TRUE:
                    continue
                tt0, _ = self._eval_truth_table_conj((item,), 0)
                if tt0 == 0:
                    return Proof.NO
                continue
            hit = -1
            i = 0
            while i < len(comp_masks):
                if comp_masks[i] & imask:
                    if hit == -1:
                        comp_masks[i] |= imask
                        comp_items[i].append(item)
                        hit = i
                        i += 1
                    else:
                        comp_masks[hit] |= comp_masks[i]
                        comp_items[hit].extend(comp_items[i])
                        comp_masks[i] = comp_masks[-1]
                        comp_masks.pop()
                        comp_items[i] = comp_items[-1]
                        comp_items.pop()
                else:
                    i += 1
            if hit == -1:
                comp_masks.append(imask)
                comp_items.append([item])
        overall = Proof.YES
        prop_cache = self._prop_comp_cache
        for cmask, citems in zip(comp_masks, comp_items, strict=True):
            if len(citems) == 1 and _is_literal(citems[0]):
                continue
            comp_key: GuardID | frozenset[GuardID] = (
                citems[0] if len(citems) == 1 else frozenset(citems)
            )
            cached_res = prop_cache.get(comp_key)
            if cached_res is None:
                c_atoms = cmask.bit_count()
                if c_atoms <= _MAX_TRUTH_TABLE_ATOMS:
                    tt, _full = self._eval_truth_table_conj(tuple(citems), cmask)
                    cached_res = Proof.YES if tt != 0 else Proof.NO
                else:
                    cached_res = self._dpll_satisfiable_conj(tuple(citems), cmask)
                prop_cache[comp_key] = cached_res
            if cached_res is Proof.NO:
                return Proof.NO
            if cached_res is Proof.UNKNOWN:
                overall = Proof.UNKNOWN
        return overall

    def _solve_formula_conj(
        self, conjuncts: tuple[GuardID, ...], mask: int, has_unknown: bool
    ) -> Proof:
        n_atoms = mask.bit_count()
        if n_atoms > self.max_atoms:
            return (
                Proof.NO
                if self._has_structural_contradiction(conjuncts)
                else Proof.UNKNOWN
            )
        if n_atoms <= _MAX_TRUTH_TABLE_ATOMS:
            tt, full_mask = self._eval_truth_table_conj(conjuncts, mask)
            if tt == 0:
                return Proof.NO
            if not has_unknown or tt == full_mask:
                return Proof.YES
            return Proof.UNKNOWN
        sat = self._solve_propositional_conj(conjuncts, mask)
        if sat is not Proof.YES:
            return sat
        if not has_unknown:
            return Proof.YES
        if any(_is_trivially_falsifiable(g) for g in conjuncts):
            return Proof.UNKNOWN
        formula = conjuncts[0] if len(conjuncts) == 1 else self.and_(*conjuncts)
        negated_sat = self._solve_propositional_conj((self.not_(formula),), mask)
        return Proof.YES if negated_sat is Proof.NO else Proof.UNKNOWN

    def _solve_formula(self, formula: GuardID, *, mask: int | None = None) -> Proof:
        """Satisfiability with ``unknown`` atoms held to their build value.

        An ``unknown`` atom is one whose macro value the build supplies and the
        source layer cannot resolve. Two answers are provable from the source
        alone and neither guesses that value:

        * NO — *formula* has no model even when the unknown atoms range freely,
          so it cannot hold in any build.
        * YES — *formula* has no counter-model even when the unknown atoms range
          freely, i.e. it is a tautology and holds in every build. This is what
          lets a coverage question such as ``(A & U) | (A & !U) | ...`` close as
          ``A``: the arms together are a tautology, so the unknown's value is
          irrelevant to whether they cover the domain.

        Any other formula is satisfiable for some values of the unknown atoms
        and not others, so the source cannot decide it: UNKNOWN. A standalone
        ``unknown`` atom is exactly that case, which is why it stays UNKNOWN
        rather than being guessed true.
        """
        if formula is _TRUE or formula == _TRUE:
            return Proof.YES
        if formula is _FALSE or formula == _FALSE:
            return Proof.NO
        f_mask = self._atom_mask(formula) if mask is None else mask
        return self._solve_formula_conj((formula,), f_mask, self._contains_unknown(formula))

    def satisfiable(self, guard: GuardID) -> Proof:
        if guard is _FALSE or guard == _FALSE:
            return Proof.NO
        if self._indexed_constraints != len(self._constraints):
            self._sync_constraints()
        has_constraints = bool(self._comps) or self._has_false_constraint
        if not has_constraints and (guard is _TRUE or guard == _TRUE):
            return Proof.YES
        constraints_sat = (
            self._ensure_constraints_checked() if has_constraints else Proof.YES
        )
        if constraints_sat is Proof.NO:
            return Proof.NO
        g_mask = self._atom_mask(guard)
        overlap = g_mask & self._all_constraints_mask
        if overlap == 0:
            res = self._unconstrained_sat_cache.get(guard)
            if res is None:
                if g_mask.bit_count() > self.max_atoms:
                    res = (
                        Proof.NO
                        if self._has_structural_contradiction_indexed(guard, None)
                        else Proof.UNKNOWN
                    )
                else:
                    res = self._solve_formula_conj((guard,), g_mask, guard.has_unknown)
                self._unconstrained_sat_cache[guard] = res
        else:
            roots, sig = self._overlapping_components(overlap)
            cached_entry = self._constrained_sat_cache.get(guard)
            if cached_entry is not None and cached_entry[0] == sig:
                res = cached_entry[1]
            else:
                total_mask = g_mask
                for r in roots:
                    total_mask |= self._comps[r].mask
                if total_mask.bit_count() > self.max_atoms:
                    res = (
                        Proof.NO
                        if self._has_structural_contradiction_indexed(guard, roots)
                        else Proof.UNKNOWN
                    )
                else:
                    conjuncts_list: list[GuardID] = [guard]
                    has_unk = guard.has_unknown
                    for r in roots:
                        for cg in self._comps[r].guards:
                            conjuncts_list.append(cg)
                            if cg.has_unknown:
                                has_unk = True
                    res = self._solve_formula_conj(
                        tuple(conjuncts_list), total_mask, has_unk
                    )
                self._constrained_sat_cache[guard] = (sig, res)
        if res is Proof.YES and constraints_sat is Proof.UNKNOWN:
            return Proof.UNKNOWN
        return res

    def may_be_satisfiable(self, guard: GuardID) -> bool:
        """True iff ``self.satisfiable(guard) is not Proof.NO``.

        For >8-atom formulas containing ``unknown`` atoms, avoids the second
        DPLL tautology solve on ``not_(formula)`` that ``satisfiable()`` only
        needs to distinguish ``Proof.YES`` from ``Proof.UNKNOWN``.
        """
        if guard is _FALSE or guard == _FALSE:
            return False
        if self._indexed_constraints != len(self._constraints):
            self._sync_constraints()
        has_constraints = bool(self._comps) or self._has_false_constraint
        if not has_constraints and (guard is _TRUE or guard == _TRUE):
            return True
        if has_constraints and self._ensure_constraints_checked() is Proof.NO:
            return False
        g_mask = self._atom_mask(guard)
        overlap = g_mask & self._all_constraints_mask
        if overlap == 0:
            cached = self._unconstrained_sat_cache.get(guard)
            if cached is not None:
                return cached is not Proof.NO
            if guard in self._unconstrained_may_sat:
                return True
            if g_mask.bit_count() > self.max_atoms:
                if self._has_structural_contradiction_indexed(guard, None):
                    self._unconstrained_sat_cache[guard] = Proof.NO
                    return False
                self._unconstrained_may_sat.add(guard)
                return True
            if (
                not guard.has_unknown
                or g_mask.bit_count() <= _MAX_TRUTH_TABLE_ATOMS
            ):
                res = self._solve_formula_conj((guard,), g_mask, guard.has_unknown)
                self._unconstrained_sat_cache[guard] = res
                return res is not Proof.NO
            sat = self._solve_propositional_conj((guard,), g_mask)
            if sat is Proof.NO:
                self._unconstrained_sat_cache[guard] = Proof.NO
                return False
            self._unconstrained_may_sat.add(guard)
            return True
        roots, sig = self._overlapping_components(overlap)
        cached_entry = self._constrained_sat_cache.get(guard)
        if cached_entry is not None and cached_entry[0] == sig:
            return cached_entry[1] is not Proof.NO
        if self._constrained_may_sat.get(guard) == sig:
            return True
        total_mask = g_mask
        for r in roots:
            total_mask |= self._comps[r].mask
        if total_mask.bit_count() > self.max_atoms:
            if self._has_structural_contradiction_indexed(guard, roots):
                self._constrained_sat_cache[guard] = (sig, Proof.NO)
                return False
            self._constrained_may_sat[guard] = sig
            return True
        conjuncts_list: list[GuardID] = [guard]
        has_unk = guard.has_unknown
        for r in roots:
            for cg in self._comps[r].guards:
                conjuncts_list.append(cg)
                if cg.has_unknown:
                    has_unk = True
        conjuncts = tuple(conjuncts_list)
        if not has_unk or total_mask.bit_count() <= _MAX_TRUTH_TABLE_ATOMS:
            res = self._solve_formula_conj(conjuncts, total_mask, has_unk)
            self._constrained_sat_cache[guard] = (sig, res)
            return res is not Proof.NO
        sat = self._solve_propositional_conj(conjuncts, total_mask)
        if sat is Proof.NO:
            self._constrained_sat_cache[guard] = (sig, Proof.NO)
            return False
        self._constrained_may_sat[guard] = sig
        return True

    def implies(self, left: GuardID, right: GuardID) -> Proof:
        if left == _FALSE or right == _TRUE or left == right:
            return Proof.YES
        counterexample = self.satisfiable(self.and_(left, self.not_(right)))
        return {Proof.YES: Proof.NO, Proof.NO: Proof.YES,
                Proof.UNKNOWN: Proof.UNKNOWN}[counterexample]

    def provably_implies(self, left: GuardID, right: GuardID) -> bool:
        """True iff ``self.implies(left, right) is Proof.YES``.

        Avoids the second DPLL tautology solve on >8-atom formulas containing
        ``unknown`` atoms because implication holds iff ``left & !right`` is
        unsatisfiable.
        """
        if left == _FALSE or right == _TRUE or left == right:
            return True
        return not self.may_be_satisfiable(self.and_(left, self.not_(right)))

    def disjoint(self, left: GuardID, right: GuardID) -> Proof:
        if left == self.not_(right):
            return Proof.YES
        return {Proof.YES: Proof.NO, Proof.NO: Proof.YES,
                Proof.UNKNOWN: Proof.UNKNOWN}[
                    self.satisfiable(self.and_(left, right))]

    def equivalent(self, left: GuardID, right: GuardID) -> Proof:
        if left == right:
            return Proof.YES
        left_right = self.implies(left, right)
        right_left = self.implies(right, left)
        if left_right is Proof.YES and right_left is Proof.YES:
            return Proof.YES
        if left_right is Proof.NO or right_left is Proof.NO:
            return Proof.NO
        return Proof.UNKNOWN

    def implies_macro_defined(self, guard: GuardID, name: str) -> bool:
        """True if *guard* strictly implies ``defined(name)`` in this arena."""
        if guard == _TRUE or guard == _FALSE:
            return False
        for key, atom in self._atoms.items():
            if (atom.source_key == ("macro-defined", name)
                    and self.implies(guard, GuardID(("atom", key))) is Proof.YES):
                return True
        return False


_CPP_BINOPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
    ast.LShift: operator.lshift, ast.RShift: operator.rshift,
    ast.BitAnd: operator.and_, ast.BitOr: operator.or_, ast.BitXor: operator.xor,
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
    ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
}


def _fold_cpp_condition(tokens: tuple[str, ...],
                        macros: Mapping[str, int | None] | None) -> bool | None:
    text = "".join(tokens).strip()
    if not text:
        return None
    import re
    if macros is not None:
        text = re_sub_defined(text, macros)
        for name, value in macros.items():
            if value is not None:
                text = re_sub_identifier(text, name, str(value))
        # A supplied mapping is a complete environment: absent identifiers
        # are CPP zero. A None value means defined with unknown replacement.
        known_names = {name for name, value in macros.items() if value is None}
    else:
        known_names = set()
    text = re.sub(
        r"\b[A-Za-z_]\w*\b",
        lambda match: match.group(0) if macros is None
        or match.group(0) in known_names
        or match.group(0) in {"and", "or", "not"} else "0",
        text,
    )
    text = text.replace("&&", " and ").replace("||", " or ")
    text = re.sub(r"!(?!=)", " not ", text)
    # Translate C octal integer literals (e.g. ``07``, ``010``) to Python's
    # ``0o`` prefix without touching bare ``0``, hex/binary/octal prefixes,
    # or fractional digits.
    text = re.sub(r"(?<![.\w])0([0-7]+)\b", r"0o\1", text)
    try:
        tree = ast.parse(text, mode="eval")
        value = _eval_cpp_ast(tree.body)
    except (SyntaxError, ValueError, TypeError, ZeroDivisionError, OverflowError):
        return None
    return bool(value)


def re_sub_identifier(text: str, name: str, replacement: str) -> str:
    import re
    return re.sub(rf"\b{re.escape(name)}\b", replacement, text)


def re_sub_defined(text: str, macros: Mapping[str, int | None]) -> str:
    import re
    def replace(match: re.Match[str]) -> str:
        name = match.group(1) or match.group(2)
        return "1" if name in macros else "0"
    return re.sub(r"\bdefined\s*(?:\(\s*([A-Za-z_]\w*)\s*\)|([A-Za-z_]\w*))",
                  replace, text)


def _eval_cpp_ast(node: ast.AST) -> int | bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, bool)):
        if isinstance(node.value, int) and not isinstance(node.value, bool):
            if not -(1 << 15) <= node.value <= (1 << 15) - 1:
                raise OverflowError("outside universally safe CPP int range")
        return node.value
    if isinstance(node, ast.Name):
        raise ValueError("unresolved preprocessor identifier")
    if isinstance(node, ast.UnaryOp):
        value = _eval_cpp_ast(node.operand)
        if isinstance(node.op, ast.Not):
            return not value
        if isinstance(node.op, ast.Invert):
            result = ~int(value)
            if not -(1 << 15) <= result <= (1 << 15) - 1:
                raise OverflowError("outside universally safe CPP int range")
            return result
        if isinstance(node.op, ast.UAdd):
            return +int(value)
        if isinstance(node.op, ast.USub):
            result = -int(value)
            if not -(1 << 15) <= result <= (1 << 15) - 1:
                raise OverflowError("outside universally safe CPP int range")
            return result
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            for child in node.values:
                if not _eval_cpp_ast(child):
                    return False
            return True
        for child in node.values:
            if _eval_cpp_ast(child):
                return True
        return False
    if isinstance(node, ast.BinOp):
        left = _eval_cpp_ast(node.left)
        right = _eval_cpp_ast(node.right)
        if isinstance(node.op, (ast.Div, ast.FloorDiv)):
            if int(right) == 0:
                raise ZeroDivisionError
            quotient = abs(int(left)) // abs(int(right))
            return -quotient if (int(left) < 0) != (int(right) < 0) else quotient
        if isinstance(node.op, ast.Mod):
            if int(right) == 0:
                raise ZeroDivisionError
            quotient = abs(int(left)) // abs(int(right))
            if (int(left) < 0) != (int(right) < 0):
                quotient = -quotient
            return int(left) - quotient * int(right)
        if type(node.op) in _CPP_BINOPS:
            value = _CPP_BINOPS[type(node.op)](left, right)
            # Without the target's exact preprocessing integer model, only
            # fold the range guaranteed representable by every supported C
            # `int`. Wider/overflow-sensitive cases remain unproved.
            if isinstance(value, int) and not isinstance(value, bool):
                if not -(1 << 15) <= value <= (1 << 15) - 1:
                    raise OverflowError("outside universally safe CPP int range")
            return value
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _CPP_BINOPS:
        return bool(_CPP_BINOPS[type(node.ops[0])](
            _eval_cpp_ast(node.left), _eval_cpp_ast(node.comparators[0])))
    raise ValueError("unsupported CPP integer expression")


_T = TypeVar("_T")


def iter_guarded_cases(
    gv: GuardedValue[_T],
    active_guard: GuardID,
    arena: GuardArena,
) -> Iterator[tuple[GuardID, _T]]:
    """Yield (intersected_guard, value) for every case satisfiable under *active_guard*."""
    for case in gv.cases:
        combined = arena.and_(case.guard, active_guard)
        if arena.may_be_satisfiable(combined):
            yield combined, case.value


def select_guarded_case(
    gv: GuardedValue[_T],
    active_guard: GuardID,
    arena: GuardArena,
) -> _T:
    """Return the unique value of *gv* active under *active_guard*, or raise ValueError."""
    matched: list[_T] = []
    for _g, val in iter_guarded_cases(gv, active_guard, arena):
        if val not in matched:
            matched.append(val)
    if len(matched) != 1:
        raise ValueError(
            f"expected 1 active guarded case under {active_guard}, found {len(matched)}"
        )
    return matched[0]


def evaluate_guard_in_build(
    guard: GuardID,
    arena: GuardArena,
    active_macros: Mapping[str, str | None],
    file_defined_macros: frozenset[str] = frozenset(),
) -> bool | None:
    """Evaluate *guard* under a build's active macro table, or return None if unknown.

    Used for dead-branch storage pruning (e.g. COMMON blocks) without stripping
    conditional compilation branches from general codegen.
    """
    memo: dict[GuardID, bool | None] = {}

    def _eval(g: GuardID) -> bool | None:
        if g in memo:
            return memo[g]
        tag = g.tag
        key = g.expression_key
        res: bool | None = None
        if tag == "bool":
            res = bool(key[1])
        elif tag == "not" and g.children:
            sub = _eval(g.children[0])
            res = None if sub is None else (not sub)
        elif tag == "and":
            all_true = True
            for child in g.children:
                sub = _eval(child)
                if sub is False:
                    res = False
                    all_true = False
                    break
                if sub is None:
                    all_true = False
            else:
                res = True if all_true else None
        elif tag == "or":
            all_false = True
            for child in g.children:
                sub = _eval(child)
                if sub is True:
                    res = True
                    all_false = False
                    break
                if sub is None:
                    all_false = False
            else:
                res = False if all_false else None
        elif tag == "atom" and len(key) == 2 and isinstance(key[1], str):
            atom = arena._atoms.get(key[1])
            if atom is not None and len(atom.source_key) == 2 and isinstance(atom.source_key[1], str):
                kind, name = atom.source_key[0], atom.source_key[1]
                if kind in ("macro-defined", "macro-nonzero", "macro-value-positive", "macro-value-negative"):
                    if name in file_defined_macros:
                        res = None
                    elif name not in active_macros:
                        res = False
                    elif kind == "macro-defined":
                        res = True
                    else:
                        val_str = active_macros[name]
                        if val_str is None:
                            # `-DNAME` with no `=val` defaults to 1 in C preprocessor.
                            res = True if kind in ("macro-nonzero", "macro-value-positive") else False
                        else:
                            try:
                                ival = int(val_str, 0)
                            except ValueError:
                                res = None
                            else:
                                if kind == "macro-nonzero":
                                    res = ival != 0
                                elif kind == "macro-value-positive":
                                    res = ival > 0
                                else:
                                    res = ival < 0
        memo[g] = res
        return res

    return _eval(guard)
