"""Structural guarded Boolean domain used by the source-condition pipeline."""

from __future__ import annotations

import ast
import hashlib
import itertools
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
#: Expression tags whose guard is a single opaque literal: ``and_``/``or_``
#: flattening and the post-flatten complement scan already treat them
#: correctly, so the pre-flatten complement scan skips them.
_ATOMIC_TAGS = frozenset({"atom", "bool", "unknown"})
_GUARD_SORT_KEY = operator.attrgetter("digest")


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
        self._sat_cache: dict[GuardID, Proof] = {}
        self._sat_cache_n: int = 0
        self._constraints_sat: Proof | None = None
        self._not_cache: dict[GuardID, GuardID] = {}
        self._and_nodes: dict[tuple[GuardID, ...], GuardID] = {}
        self._or_nodes: dict[tuple[GuardID, ...], GuardID] = {}
        self._atoms_cache: dict[GuardID, frozenset[str]] = {}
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
                self._constraints.append(self.not_(self.and_(left, right)))
        if require_cover:
            if not selectors:
                raise ValueError("a complete selector universe needs an explicit empty-set arm")
            self._constraints.append(self.or_(*selectors))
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
        self._constraints.append(self.or_(self.not_(nonzero), defined))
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
        self._constraints.append(self.or_(self.not_(positive), nonzero))
        defined = self.macro_defined(epoch_key, name)
        self._constraints.append(self.or_(self.not_(positive), defined))
        return positive

    def macro_negative(self, epoch_key: tuple[str | int, ...],
                       name: str) -> GuardID:
        negative = self.atom(("macro-value-negative", name), epoch_key,
                             ("value", name, "<", "0"))
        nonzero = self.macro_nonzero(epoch_key, name)
        self._constraints.append(self.or_(self.not_(negative), nonzero))
        defined = self.macro_defined(epoch_key, name)
        self._constraints.append(self.or_(self.not_(negative), defined))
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
        one side of a complement pair is always non-atomic (its tag is
        ``not``), so the scan only needs the non-atomic operands and an
        all-atom call pays no set allocation.
        """
        non_atomic = [g for g in guards if g.tag not in _ATOMIC_TAGS]
        if not non_atomic:
            return False
        present = set(guards)
        return any(self.not_(g) in present for g in non_atomic)

    def and_(self, *guards: GuardID) -> GuardID:
        n = len(guards)
        if n == 0:
            return _TRUE
        if n == 1:
            return guards[0]
        if self._contains_complement_pair(guards):
            return _FALSE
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
            pair = (a, b)
            cached = self._and2_cache.get(pair)
            if cached is not None:
                return cached
        elif all(g is _TRUE or g == _TRUE for g in guards):
            return _TRUE
        items: set[GuardID] = set()
        for guard in guards:
            if guard == _FALSE:
                return _FALSE
            if guard == _TRUE:
                continue
            if guard.tag == "and":
                items.update(guard.children)
            else:
                items.add(guard)
        if not items:
            return _TRUE
        for item in items:
            if self.not_(item) in items:
                return _FALSE

        # A selected arm already implies a union containing that arm.
        # Conjunctions were flattened above, so match all factors of an arm:
        # A & B & ((A & B) | C) -> A & B.
        unions = [g for g in items if g.tag == "or"]
        if unions and len(items) > 1:
            for union in unions:
                for arm in union.children:
                    if arm in items or (
                        arm.tag == "and"
                        and all(part in items for part in arm.children)
                    ):
                        items.remove(union)
                        break

        # Simplify negated conjunctions: A & !(A & B) -> A & !B, !A & !(A & B) -> !A.
        if any(
            g.tag == "not" and g.children and g.children[0].tag == "and"
            for g in items
        ):
            changed = True
            while changed:
                changed = False
                next_items: set[GuardID] = set()
                for g in items:
                    if g.tag == "not" and g.children and g.children[0].tag == "and":
                        sub = g.children[0].children
                        if any(self.not_(s) in items for s in sub):
                            changed = True
                            continue
                        rem = [s for s in sub if s not in items]
                        if not rem:
                            return _FALSE
                        if len(rem) == 1:
                            ng = self.not_(rem[0])
                            if self.not_(ng) in next_items or self.not_(ng) in items:
                                return _FALSE
                            next_items.add(ng)
                            changed = True
                            continue
                        if len(rem) < len(sub):
                            next_items.add(self.not_(self._make_and(rem)))
                            changed = True
                            continue
                    next_items.add(g)
                items = next_items
                if not items:
                    return _TRUE
                for item in items:
                    if self.not_(item) in items:
                        return _FALSE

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

    def _atoms_in(self, guard: GuardID) -> frozenset[str]:
        cached = self._atoms_cache.get(guard)
        if cached is not None:
            return cached
        stack: list[tuple[GuardID, bool]] = [(guard, False)]
        while stack:
            node, ready = stack.pop()
            if node in self._atoms_cache:
                continue
            tag = node.tag
            if tag == "atom":
                self._atoms_cache[node] = frozenset((str(node.expression_key[1]),))
                continue
            if tag == "unknown":
                self._atoms_cache[node] = frozenset(
                    (_UNKNOWN_VAR_PREFIX + str(node.expression_key[1]),)
                )
                continue
            if tag not in ("not", "and", "or"):
                self._atoms_cache[node] = frozenset()
                continue
            if not ready:
                stack.append((node, True))
                for child in node.children:
                    if child not in self._atoms_cache:
                        stack.append((child, False))
                continue
            if tag == "not":
                self._atoms_cache[node] = self._atoms_cache[node.children[0]]
            else:
                merged_atoms: set[str] = set()
                for child in node.children:
                    merged_atoms.update(self._atoms_cache[child])
                self._atoms_cache[node] = frozenset(merged_atoms)
        return self._atoms_cache[guard]

    def _contains_unknown(self, guard: GuardID) -> bool:
        return guard.has_unknown

    def _evaluate(self, guard: GuardID, assignment: Mapping[str, bool]) -> bool:
        memo: dict[GuardID, bool] = {}
        stack: list[tuple[GuardID, bool]] = [(guard, False)]
        while stack:
            node, ready = stack.pop()
            if node in memo:
                continue
            tag = node.tag
            if tag == "bool":
                memo[node] = bool(node.expression_key[1])
                continue
            if tag == "atom":
                memo[node] = assignment[str(node.expression_key[1])]
                continue
            if tag == "unknown":
                memo[node] = assignment[_UNKNOWN_VAR_PREFIX + str(node.expression_key[1])]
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
                memo[node] = not memo[node.children[0]]
            elif tag == "and":
                memo[node] = all(memo[c] for c in node.children)
            else:
                memo[node] = any(memo[c] for c in node.children)
        return memo[guard]

    def _dpll_satisfiable(self, guard: GuardID, atoms: list[str], *, max_branches: int = 8192) -> Proof:
        atom_var = {atom: idx + 1 for idx, atom in enumerate(atoms)}
        next_var = len(atoms) + 2  # 1..len(atoms) are atoms; len(atoms)+1 is TRUE const
        true_lit = len(atoms) + 1
        clauses: list[list[int]] = [[true_lit]]
        memo: dict[GuardID, int] = {}

        stack: list[tuple[GuardID, bool]] = [(guard, False)]
        while stack:
            node, ready = stack.pop()
            if node in memo:
                continue
            tag = node.tag
            if tag == "bool":
                memo[node] = true_lit if node.expression_key[1] else -true_lit
                continue
            if tag == "atom":
                memo[node] = atom_var[str(node.expression_key[1])]
                continue
            if tag == "unknown":
                memo[node] = atom_var[_UNKNOWN_VAR_PREFIX + str(node.expression_key[1])]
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
                memo[node] = -memo[node.children[0]]
            elif tag == "and":
                subs = [memo[c] for c in node.children]
                if not subs:
                    lit = true_lit
                elif len(subs) == 1:
                    lit = subs[0]
                else:
                    lit = next_var
                    next_var += 1
                    for c in subs:
                        clauses.append([-lit, c])
                    clauses.append([lit, *(-c for c in subs)])
                memo[node] = lit
            else:
                subs = [memo[c] for c in node.children]
                if not subs:
                    lit = -true_lit
                elif len(subs) == 1:
                    lit = subs[0]
                else:
                    lit = next_var
                    next_var += 1
                    for c in subs:
                        clauses.append([lit, -c])
                    clauses.append([-lit, *subs])
                memo[node] = lit

        root_lit = memo[guard]
        clauses.append([root_lit])

        n_vars = next_var - 1
        budget = [max_branches]

        class _BudgetExceeded(Exception):
            pass

        def solve(assign: list[int | None]) -> bool:
            trail: list[int] = []
            try:
                while True:
                    propagated = False
                    all_sat = True
                    occurrences = [0] * (n_vars + 1)
                    for cl in clauses:
                        sat = False
                        unassigned: list[int] = []
                        for lit in cl:
                            val = assign[abs(lit)]
                            if val is None:
                                unassigned.append(lit)
                            elif (val == 1 and lit > 0) or (val == 0 and lit < 0):
                                sat = True
                                break
                        if sat:
                            continue
                        if not unassigned:
                            return False
                        all_sat = False
                        if len(unassigned) == 1:
                            ulit = unassigned[0]
                            assign[abs(ulit)] = 1 if ulit > 0 else 0
                            trail.append(abs(ulit))
                            propagated = True
                            continue
                        for pending in unassigned:
                            occurrences[abs(pending)] += 1
                    if all_sat:
                        return True
                    if not propagated:
                        break
                # Split on the variable shared by the most unresolved clauses.
                # Independent macro tests otherwise consume the branch budget
                # before the common precision selector is considered.
                var = max(range(1, n_vars + 1), key=occurrences.__getitem__)
                if budget[0] <= 0:
                    raise _BudgetExceeded()
                budget[0] -= 1
                for val in (1, 0):
                    assign[var] = val
                    if solve(assign):
                        return True
                assign[var] = None
                return False
            finally:
                for v in trail:
                    assign[v] = None

        try:
            init_assign: list[int | None] = [None] * (n_vars + 1)
            return Proof.YES if solve(init_assign) else Proof.NO
        except _BudgetExceeded:
            return Proof.UNKNOWN

    def _solve_propositional(self, formula: GuardID, *, want_sat: bool = True) -> Proof:
        """Exact propositional satisfiability of *formula*.

        ``unknown`` atoms are ordinary propositional variables here (their
        digest is namespaced by :data:`_UNKNOWN_VAR_PREFIX`; see
        :meth:`_atoms_in`). Solving with them free answers the *unsatisfiable*
        side soundly: a formula with no model for any value of the unknown atoms
        has no model for the build-supplied values either. ``want_sat=False``
        asks the dual question, "is *formula* unsat" — used to recognise a
        tautology, which holds regardless of the unknown atoms' values.

        A budget-exhausted proof returns UNKNOWN; it never guesses.
        """
        if formula == _TRUE:
            return Proof.YES if want_sat else Proof.NO
        if formula == _FALSE:
            return Proof.NO if want_sat else Proof.YES
        atoms = sorted(self._atoms_in(formula))
        if len(atoms) > self.max_atoms:
            return Proof.UNKNOWN
        if len(atoms) <= 8:
            for values in itertools.product((False, True), repeat=len(atoms)):
                if self._evaluate(formula, dict(zip(atoms, values))):
                    return Proof.YES if want_sat else Proof.NO
            return Proof.NO if want_sat else Proof.YES
        sat = self._dpll_satisfiable(formula, atoms)
        if sat is Proof.UNKNOWN:
            return Proof.UNKNOWN
        return sat if want_sat else {Proof.YES: Proof.NO, Proof.NO: Proof.YES}[sat]

    def _solve_formula(self, formula: GuardID) -> Proof:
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
        sat = self._solve_propositional(formula)
        if sat is not Proof.YES:
            return sat
        if not self._contains_unknown(formula):
            return Proof.YES
        # Satisfiable with the unknown atoms free, but only provable true if no
        # resolution falsifies it: ask whether its negation is unsatisfiable.
        # YES there → tautology → YES here; anything else → UNKNOWN.
        negated_unsat = self._solve_propositional(self.not_(formula), want_sat=False)
        return Proof.YES if negated_unsat is Proof.YES else Proof.UNKNOWN

    def satisfiable(self, guard: GuardID) -> Proof:
        if guard is _FALSE or guard == _FALSE:
            return Proof.NO
        n_constraints = len(self._constraints)
        if n_constraints == 0 and (guard is _TRUE or guard == _TRUE):
            return Proof.YES
        if n_constraints != self._sat_cache_n:
            self._sat_cache.clear()
            self._sat_cache_n = n_constraints
            self._constraints_sat = None
        cached = self._sat_cache.get(guard)
        if cached is not None:
            return cached
        if n_constraints > 0 and self._constraints_sat is None:
            # Check each connected component of constraints independently
            comp_sat = Proof.YES
            remaining = list(self._constraints)
            while remaining:
                seed = remaining.pop()
                comp_atoms = set(self._atoms_in(seed))
                comp_list = [seed]
                changed = True
                while changed:
                    changed = False
                    nxt_rem = []
                    for c in remaining:
                        c_atoms = self._atoms_in(c)
                        if c_atoms & comp_atoms:
                            comp_atoms |= c_atoms
                            comp_list.append(c)
                            changed = True
                        else:
                            nxt_rem.append(c)
                    remaining = nxt_rem
                c_res = self._solve_formula(self.and_(*comp_list))
                if c_res is Proof.NO:
                    comp_sat = Proof.NO
                    break
                if c_res is Proof.UNKNOWN:
                    comp_sat = Proof.UNKNOWN
            self._constraints_sat = comp_sat
        if n_constraints > 0 and self._constraints_sat is Proof.NO:
            self._sat_cache[guard] = Proof.NO
            return Proof.NO
        if n_constraints == 0:
            res = self._solve_formula(guard)
        else:
            relevant_atoms = set(self._atoms_in(guard))
            relevant_constraints: list[GuardID] = []
            remaining = list(self._constraints)
            changed = True
            while changed:
                changed = False
                nxt_rem = []
                for c in remaining:
                    c_atoms = self._atoms_in(c)
                    if not c_atoms or (c_atoms & relevant_atoms):
                        relevant_atoms |= c_atoms
                        relevant_constraints.append(c)
                        changed = True
                    else:
                        nxt_rem.append(c)
                remaining = nxt_rem
            constrained = self.and_(guard, *relevant_constraints) if relevant_constraints else guard
            res = self._solve_formula(constrained)
            if res is Proof.YES and self._constraints_sat is Proof.UNKNOWN:
                res = Proof.UNKNOWN
        self._sat_cache[guard] = res
        return res

    def implies(self, left: GuardID, right: GuardID) -> Proof:
        if left == _FALSE or right == _TRUE or left == right:
            return Proof.YES
        counterexample = self.satisfiable(self.and_(left, self.not_(right)))
        return {Proof.YES: Proof.NO, Proof.NO: Proof.YES,
                Proof.UNKNOWN: Proof.UNKNOWN}[counterexample]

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
        if arena.satisfiable(combined) is not Proof.NO:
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
