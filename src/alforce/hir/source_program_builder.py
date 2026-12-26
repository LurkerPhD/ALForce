"""Build the typed source syntax graph from guarded parser output."""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass, replace
from enum import Enum
from typing import Any, Iterable, Mapping, cast

from alforce.ast_nodes import ArrayRef, ASTNode, Identifier, InterfaceBlock, IoStatement, Literal, Stop, TypeBoundProcedure, TypeMember, UnaryOp, ast_node_to_dict
from alforce.hir.semantic_values import FileID, GuardID, NodeID, OriginID
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.source_macro_provenance import (
    macro_invocation_key, origin_matches_epoch, validate_macro_invocations,
    canonical_normalized_dag, validate_token_dag_sequence,
)
from alforce.hir.source_model import (
    ActualKeywordToken, ExpressionActual, GuardedExpressionActual, NoActualKeyword,
    ArmID, GuardDomainSnapshot, MacroExpansionArmID, PercentValueActual,
    SourceActual, SourceAlternative, SourceAlternativeID, SourceChild, SourceChoice,
    SourceConditionalArmEvent, SourceConditionalEndEvent, SourceEventBundle, SourceField, SourceFieldName,
    SourceDummyArgument, SourceSyntaxDiagnostic,
    SourceFieldValueAlternative, SourceFieldValueChoice,
    SourceFile, SourceMappingEntry,
    SourceMappingValue, SourceNode, SourceNodeKind, SourceProgram,
    NoSourceDiagnostic, NoSourceValue, SourceRootItem, SourceScalarValue,
    SourceSequenceValue, SourceSyntaxClass,
    SourceNameSyntax, SourceLiteralKindSyntax, SourceLiteralKindSite,
    SourceLiteralKindForm, SourceTypeSelectorSyntax,
    SourceTypeSelectorKind, SourceTypeSelectorSiteSyntax, SourceTokenSlice,
    SourceTypeParameterSyntax, SourceTypeParameterKeywordSyntax,
    SourceTypeParameterMarkerSyntax,
    SourceGuardedOrdinal, SourceGuardedOrdinalTerm,
    SourceActualValue,
    source_field_value_choice_path, macro_expansion_choice_key,
    source_dummy_argument_path,
    SourceUnitBodyAlternativePhase, SourceUnitBodyItem,
    SourceUnitBodyPhase, SourceUnitBodySyntax,
    SourceSyntaxValue, SourceToken, SourceTokenDAG, SOURCE_AST_FIELD_REGISTRY,
    SOURCE_AST_DYNAMIC_FIELD_REGISTRY, intern_source_field,
    intern_source_scalar_value, validate_source_node_schema,
)
from alforce.parser.production_values import (
    ActualArgumentProductionResult, ExpressionProductionResult,
    NamedCharacterKindPrefix, NamedKindSuffix, NoKindSuffix,
    NumericCharacterKindPrefix, NumericKindSuffix, ProductionPortValue,
    SelectorProductionResult, SyntaxAbsent, SyntaxChoice,
    SyntaxActualArgumentSequence,
    SyntaxNameSyntax, SyntaxNode, SyntaxScalar, SyntaxSequence,
    SyntaxTokenValue,
    SyntaxTypeParameter, SyntaxTypeParameterKeyword, SyntaxMissingTypeParameterValue,
    SyntaxMapping, NativeSyntaxProgram,
)
from alforce.parser.syntax_projection import _EXPRESSION_SYNTAX_CLASSES
from alforce.parser.production_cursor import SourceArmPathEntry
from alforce.parser.guarded import (
    GuardedNativeExpressionListSlot, GuardedNativeExpressionSlot, GuardedNativeTypeSelectorSlot, GuardedSyntaxChoice, GuardedSyntaxItem,
    GuardedSyntaxProgram,
)


_UNIT_CLASSES = frozenset({"Program", "Subroutine", "Function", "BlockData", "Module", "Submodule"})
_NO_SOURCE_VALUE = NoSourceValue()
_EMPTY_SOURCE_SEQ = SourceSequenceValue(())
_TYPE_CLASSES = frozenset({"FortranType", "ScalarType", "CharacterType", "ArrayType", "DerivedType", "TypeDeclaration", "StructureDeclaration", "TypeMember", "TypeBoundProcedure"})
_EXPR_CLASSES = frozenset({"BinaryOp", "UnaryOp", "Literal", "Identifier", "ArrayRef", "SubstringRef", "MemberAccess", "MemberArrayRef", "FunctionCall", "ArrayConstructor", "ImpliedDo"})
_CONSTRUCT_CLASSES = frozenset({"IfBlock", "BlockConstruct", "AssociateConstruct", "DoLoop", "SelectCase", "SelectType", "WhereConstruct", "ForallConstruct"})
_SPECIFICATION_CLASSES = frozenset({
    "Declaration", "UseStmt", "AccessibilityStmt", "ImportStmt",
    "DataStmt", "TypeDeclaration",
    "StructureDeclaration", "InterfaceBlock", "Equivalence", "PointerStmt",
})
_SOURCE_DIRECTIVE_CLASSES = frozenset({"CppDirective", "OmpDirective"})
_EXECUTION_CLASSES = frozenset({
    "ASTNode", "Assignment", "PointerAssignment", "Call", "IfBlock",
    "BlockConstruct", "Association", "AssociateConstruct", "DoLoop",
    "Goto", "ComputedGoto", "ArithmeticIf", "Return", "Stop",
    "IoStatement", "Format", "SelectCase", "SelectType",
    "WhereConstruct", "ForallConstruct", "Allocate", "Deallocate",
    "NullifyStmt",
})
_UNIT_SYNTAX_CLASSES = frozenset({
    "Program", "Subroutine", "Function", "BlockData", "Module", "Submodule",
})


def _same_guard(arena: GuardArena, left: GuardID, right: GuardID) -> bool:
    return left == right or arena.equivalent(left, right) is Proof.YES


def _symbolically_equivalent_guards(
    arena: GuardArena, left: GuardID, right: GuardID,
) -> bool:
    """Prove Boolean identity while treating opaque predicates as variables.

    GuardArena intentionally returns UNKNOWN for satisfiability queries that
    contain unresolved CPP conditions. For projection matching, the same
    opaque condition may still appear positively and negatively across
    duplicated source-choice contexts; Boolean equivalence can be proven
    without deciding that condition's value.
    """
    symbolic_arena = GuardArena(max_atoms=arena.max_atoms)
    memo: dict[GuardID, GuardID] = {}

    def abstract(guard: GuardID) -> GuardID:
        stack: list[tuple[GuardID, bool]] = [(guard, False)]
        while stack:
            node, ready = stack.pop()
            if node in memo:
                continue
            tag = node.tag
            if tag == "bool":
                memo[node] = symbolic_arena.true() if node.expression_key[1] else symbolic_arena.false()
                continue
            if tag == "atom":
                memo[node] = GuardID.make("atom", (), ("atom", node.expression_key[1]))
                continue
            if tag == "unknown":
                memo[node] = GuardID.make("atom", (), ("atom", f"opaque:{node.expression_key[1]}"))
                continue
            if tag not in ("not", "and", "or"):
                raise ValueError(f"unsupported guard expression tag {tag!r}")
            if not ready:
                stack.append((node, True))
                for child in node.children:
                    if child not in memo:
                        stack.append((child, False))
                continue
            if tag == "not":
                memo[node] = symbolic_arena.not_(memo[node.children[0]])
            elif tag == "and":
                memo[node] = symbolic_arena.and_(*(memo[c] for c in node.children))
            else:
                memo[node] = symbolic_arena.or_(*(memo[c] for c in node.children))
        return memo[guard]

    return symbolic_arena.equivalent(abstract(left), abstract(right)) is Proof.YES


# These parser-owned expressions are sometimes carried as lightweight tagged
# dictionaries rather than AST dataclasses. Their SourceProgram bridge keeps
# only semantic fields; the legacy dictionary's omitted AST base fields do
# not change the parser output and are not source syntax dependencies.
_SOURCE_AST_DICTIONARY_FIELD_REGISTRY = {
    SourceSyntaxClass.DATAREPEATCOUNT: ("count_name", "value"),
    SourceSyntaxClass.EQUIVALENCE: ("groups",),
    SourceSyntaxClass.POINTERSTMT: ("pairs",),
    SourceSyntaxClass.LITERAL: ("value", "lit_type"),
    SourceSyntaxClass.IDENTIFIER: ("name",),
    SourceSyntaxClass.ARRAYREF: ("name", "indices"),
    SourceSyntaxClass.SUBSTRINGREF: ("target", "start", "end"),
    SourceSyntaxClass.MEMBERARRAYREF: (
        "target", "member", "indices", "keyword_args"),
}
_SOURCE_AST_DICTIONARY_BASE_FIELDS = frozenset({
    "node_type", "line", "col", "source_file", "label",
})


def _node_kind(syntax_class: SourceSyntaxClass) -> SourceNodeKind:
    name = syntax_class.value
    if name in _UNIT_CLASSES:
        return SourceNodeKind.PROGRAM_UNIT
    if name in {"Declaration", "AccessibilityStmt", "ImportStmt"}:
        return SourceNodeKind.DECLARATION
    if name in _TYPE_CLASSES:
        return SourceNodeKind.TYPE_SPECIFICATION
    if name == "UseStmt":
        return SourceNodeKind.USE_STATEMENT
    if name == "IoStatement":
        return SourceNodeKind.IO_STATEMENT
    if name in {"CppDirective", "OmpDirective"}:
        return SourceNodeKind.DIRECTIVE
    if name in _EXPR_CLASSES:
        return SourceNodeKind.DESIGNATOR if name in {
            "Identifier", "ArrayRef", "SubstringRef", "MemberAccess",
            "MemberArrayRef"} else SourceNodeKind.EXPRESSION
    if name in _CONSTRUCT_CLASSES:
        return SourceNodeKind.CONSTRUCT
    return SourceNodeKind.STATEMENT


_FIELD_NAMES: dict[str, SourceFieldName] = {
    "body": SourceFieldName.UNIT_BODY,
    "contains": SourceFieldName.CONTAINED_UNITS,
    "name": SourceFieldName.BASE_NAME,
    "target": SourceFieldName.DESIGNATOR,
    "value": SourceFieldName.LITERAL,
    "message": SourceFieldName.LITERAL,
    "kind_selector": SourceFieldName.KIND_SELECTOR,
    "return_kind_selector": SourceFieldName.RETURN_KIND_SELECTOR,
    "length_selector": SourceFieldName.LENGTH_SELECTOR,
    "derived_name": SourceFieldName.DERIVED_NAME,
    "type_parameters": SourceFieldName.TYPE_PARAMETERS,
    "return_length_selector": SourceFieldName.RETURN_LENGTH_SELECTOR,
    "left": SourceFieldName.OPERANDS,
    "right": SourceFieldName.OPERANDS,
    "operand": SourceFieldName.OPERANDS,
    "args": SourceFieldName.ACTUALS,
    "actuals": SourceFieldName.ACTUALS,
    "params": SourceFieldName.HEADER,
    "condition": SourceFieldName.CONDITION,
    "branches": SourceFieldName.BRANCHES,
    "members": SourceFieldName.COMPONENTS,
    "indices": SourceFieldName.SUBSCRIPTS,
    "dimension": SourceFieldName.DIMENSION,
    "module_name": SourceFieldName.MODULE_NAME,
    "procedures": SourceFieldName.PROCEDURES,
    "items": SourceFieldName.ITEMS,
    "io_type": SourceFieldName.IO_KIND,
    "label": SourceFieldName.LABEL,
}


def _field_name(name: str) -> SourceFieldName:
    return _FIELD_NAMES.get(name, SourceFieldName.TOKENS)


def _unit_body_phase_for_class_name(name: str) -> SourceUnitBodyPhase:
    if name in _SPECIFICATION_CLASSES:
        return SourceUnitBodyPhase.SPECIFICATION
    if name in _SOURCE_DIRECTIVE_CLASSES:
        return SourceUnitBodyPhase.SOURCE_DIRECTIVE
    if name in _UNIT_CLASSES:
        return SourceUnitBodyPhase.CONTAINED_UNIT
    if name in _EXECUTION_CLASSES:
        return SourceUnitBodyPhase.EXECUTION
    raise ValueError(f"unit body syntax has no grammar phase: {name}")


def _unit_body_phase_for_root(
    item: SourceRootItem, node_map: Mapping[NodeID, SourceNode],
) -> SourceUnitBodyPhase:
    phases: list[SourceUnitBodyPhase] = []
    pending: list[SourceRootItem] = [item]
    while pending:
        current = pending.pop()
        if isinstance(current, SourceChild):
            node = node_map.get(current.node_id)
            if node is None:
                raise ValueError("SourceUnitBody references a missing child node")
            phases.append(_unit_body_phase_for_class_name(node.syntax_class.value))
            continue
        for alternative in reversed(current.alternatives):
            for child in reversed(alternative.items):
                if isinstance(child, (SourceChild, SourceChoice)):
                    pending.append(child)
    if not phases:
        return SourceUnitBodyPhase.GUARDED
    if len(set(phases)) == 1:
        return phases[0]
    return SourceUnitBodyPhase.GUARDED


_HEADER_KEYWORDS: frozenset[str] = frozenset({"subroutine", "function", "entry", "procedure"})


@dataclass(frozen=True, slots=True)
class _DagProjectionIndex:
    original_tokens: tuple[SourceToken, ...]
    original_ids: frozenset[int]
    original_order: dict[int, int]
    duplicate_ids: frozenset[int]
    choice_index: dict[tuple[str | int, ...], list[SourceChoice]]
    header_locations: dict[OriginID, list[tuple[tuple[object, ...], int, SourceToken]]]


def _build_dag_projection_index(items: tuple[object, ...]) -> _DagProjectionIndex:
    original_tokens = tuple(_tokens(items))
    original_order: dict[int, int] = {}
    duplicate_ids: set[int] = set()
    for index, token in enumerate(original_tokens):
        tok_id = id(token)
        if tok_id in original_order:
            duplicate_ids.add(tok_id)
        else:
            original_order[tok_id] = index
    header_locations: dict[OriginID, list[tuple[tuple[object, ...], int, SourceToken]]] = {}
    hdr_stack: list[tuple[object, ...]] = [items]
    while hdr_stack:
        seq = hdr_stack.pop()
        for idx, item in enumerate(seq):
            if isinstance(item, SourceToken):
                if item.spelling.casefold() in _HEADER_KEYWORDS:
                    header_locations.setdefault(item.origin, []).append(
                        (seq, idx, item))
            elif isinstance(item, SourceChoice):
                for alternative in item.alternatives:
                    hdr_stack.append(alternative.items)
    return _DagProjectionIndex(
        original_tokens=original_tokens,
        original_ids=frozenset(original_order),
        original_order=original_order,
        duplicate_ids=frozenset(duplicate_ids),
        choice_index=_choice_index(items),
        header_locations=header_locations,
    )


def _selector_slice_parts(
    value: ProductionPortValue, dag: SourceTokenDAG, original_ids: set[int] | frozenset[int],
    *, dag_index: _DagProjectionIndex | None = None,
) -> tuple[SourceTokenSlice, ...]:
    found: list[SourceTokenSlice] = []
    original_order = (
        dag_index.original_order
        if dag_index is not None
        else {id(token): index for index, token in enumerate(_tokens(dag.items))}
    )
    pending: list[ProductionPortValue] = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, SyntaxTokenValue):
            if item.source_id != dag.source_id or not item.source_slices:
                raise ValueError("selector token lacks canonical source lineage")
            for part in item.source_slices:
                if (id(part.token) not in original_ids
                        or part.end > len(part.token.spelling)):
                    raise ValueError(
                        "selector token slice is outside the supplied SourceTokenDAG")
            found.extend(item.source_slices)
        elif isinstance(item, SyntaxNameSyntax):
            pending.append(item.token)
        elif isinstance(item, SyntaxSequence):
            pending.extend(reversed(item.items))
        elif isinstance(item, SyntaxMapping):
            for _k, val in reversed(item.entries):
                pending.append(val)
        elif isinstance(item, SyntaxNode):
            for token in reversed(item.source_tokens):
                if token.spelling in {"(", ")", ","}:
                    found.append(SourceTokenSlice(token, 0, len(token.spelling)))
            for child in reversed(item.fields):
                pending.append(child.value)
        elif isinstance(item, SyntaxChoice):
            for arm in reversed(item.alternatives):
                pending.append(arm.value)
        elif isinstance(item, SyntaxActualArgumentSequence):
            for actual in reversed(item.items):
                pending.append(actual.keyword)
                pending.append(actual.expression)
        elif isinstance(item, SelectorProductionResult):
            pending.append(item.syntax)
        elif isinstance(item, (NumericKindSuffix, NumericCharacterKindPrefix)):
            pending.append(item.token)
        elif isinstance(item, (NamedKindSuffix, NamedCharacterKindPrefix)):
            pending.append(item.name)
        elif isinstance(item, (NoKindSuffix, SyntaxScalar, SyntaxAbsent)):
            continue
        else:
            raise TypeError(
                f"unregistered selector token syntax {type(item).__name__}")

    unique: dict[tuple[int, int, int], SourceTokenSlice] = {}
    for part in found:
        unique[(id(part.token), part.start, part.end)] = part
    return tuple(sorted(
        unique.values(),
        key=lambda part: (original_order[id(part.token)], part.start, part.end)))


def _native_syntax_values(
    values: tuple[ProductionPortValue, ...], dag: SourceTokenDAG,
    source_guard: GuardID, arena: GuardArena,
    *, root_paths: tuple[tuple[str | int, ...], ...] | None = None,
    dag_index: _DagProjectionIndex | None = None,
) -> tuple[tuple[SourceSyntaxValue, ...], tuple[SourceNode, ...]]:
    """Project native production records through their exact DAG token lineage.

    This is deliberately separate from the temporary AST based builder path:
    it never searches by spelling or source coordinates and never chooses an
    arm from a guarded choice.
    """
    index_obj = dag_index if dag_index is not None else _build_dag_projection_index(dag.items)
    original_tokens = index_obj.original_tokens
    original_ids = index_obj.original_ids
    original_order = index_obj.original_order
    duplicate_ids = index_obj.duplicate_ids
    nodes: dict[NodeID, SourceNode] = {}
    choice_index = index_obj.choice_index

    def check_slice(part: SourceTokenSlice) -> None:
        if id(part.token) not in original_ids:
            raise ValueError("native syntax slice references a token outside the supplied SourceTokenDAG")
        if part.end > len(part.token.spelling):
            raise ValueError("native syntax slice exceeds its original source token")

    def slices(token: SyntaxTokenValue) -> tuple[SourceTokenSlice, ...]:
        if token.source_id != dag.source_id or not token.source_slices:
            raise ValueError("native syntax token lacks canonical source lineage")
        for part in token.source_slices:
            check_slice(part)
        return token.source_slices

    def widen(parts: tuple[SourceTokenSlice, ...], *, before: bool) -> tuple[SourceTokenSlice, ...]:
        first = parts[0]
        last = parts[-1]
        if before:
            if first.start == 0 or first.token.spelling[first.start - 1] != "_":
                raise ValueError("literal kind suffix has no source underscore")
            edge = SourceTokenSlice(first.token, first.start - 1, first.start)
            return (edge, *parts)
        if last.end < len(last.token.spelling) and last.token.spelling[last.end] == "_":
            edge = SourceTokenSlice(last.token, last.end, last.end + 1)
            return (*parts, edge)
        tok_id = id(last.token)
        pos = original_order.get(tok_id)
        if pos is None or tok_id in duplicate_ids or pos + 1 >= len(original_tokens):
            raise ValueError("character kind prefix has no unique following source token")
        underscore = original_tokens[pos + 1]
        if underscore.spelling != "_":
            raise ValueError("character kind prefix is not followed by its source underscore")
        edge = SourceTokenSlice(underscore, 0, len(underscore.spelling))
        return (*parts, edge)

    def name_value(value: SyntaxNameSyntax) -> SourceNameSyntax:
        parts = slices(value.token)
        source_spelling = "".join(part.spelling for part in parts)
        if source_spelling.casefold() != value.token.value.casefold():
            raise ValueError("native name token value differs from its source slices")
        return SourceNameSyntax(source_spelling, parts)

    def kind_value(
        value: NoKindSuffix | NumericKindSuffix | NamedKindSuffix
        | NumericCharacterKindPrefix | NamedCharacterKindPrefix,
        guard: GuardID,
    ) -> SourceLiteralKindSyntax:
        if isinstance(value, NoKindSuffix):
            return SourceLiteralKindSyntax(
                SourceLiteralKindSite.NONE, SourceLiteralKindForm.NONE, "",
                (), NoSourceValue(), guard)
        if isinstance(value, NumericKindSuffix):
            parts = widen(slices(value.token), before=True)
            return SourceLiteralKindSyntax(
                SourceLiteralKindSite.SUFFIX, SourceLiteralKindForm.NUMERIC,
                "".join(part.spelling for part in parts), parts,
                NoSourceValue(), guard)
        if isinstance(value, NamedKindSuffix):
            named = name_value(value.name)
            parts = widen(named.source_slices, before=True)
            return SourceLiteralKindSyntax(
                SourceLiteralKindSite.SUFFIX, SourceLiteralKindForm.NAMED,
                "".join(part.spelling for part in parts), parts, named, guard)
        if isinstance(value, NumericCharacterKindPrefix):
            parts = widen(slices(value.token), before=False)
            return SourceLiteralKindSyntax(
                SourceLiteralKindSite.CHARACTER_PREFIX,
                SourceLiteralKindForm.NUMERIC,
                "".join(part.spelling for part in parts), parts,
                NoSourceValue(), guard)
        if isinstance(value, NamedCharacterKindPrefix):
            named = name_value(value.name)
            parts = widen(named.source_slices, before=False)
            return SourceLiteralKindSyntax(
                SourceLiteralKindSite.CHARACTER_PREFIX,
                SourceLiteralKindForm.NAMED,
                "".join(part.spelling for part in parts), parts, named, guard)
        raise TypeError(f"unregistered native literal kind value {type(value).__name__}")

    def actual_sequence(
        sequence: SyntaxActualArgumentSequence,
        guard: GuardID,
        path: tuple[str | int, ...],
    ) -> SourceSequenceValue:
        actuals: list[SourceSyntaxValue] = []
        for ordinal, actual in enumerate(sequence.items):
            if not isinstance(actual, ActualArgumentProductionResult):
                raise TypeError(
                    "native actual sequence must retain ActualArgumentProductionResult")
            expression = convert(
                actual.expression, guard,
                (*path, ordinal, "expression"))
            if not isinstance(expression, SourceChild):
                raise TypeError("native actual expression must project to a source node")
            expression_origin = nodes[expression.node_id].origin
            if isinstance(actual.keyword, SyntaxNameSyntax):
                keyword_syntax = name_value(actual.keyword)
                keyword_origin = keyword_syntax.source_slices[0].token.origin
                keyword: ActualKeywordToken | NoActualKeyword = ActualKeywordToken(
                    keyword_syntax.spelling, keyword_origin)
            else:
                keyword = NoActualKeyword()
            actual_id = NodeID(
                expression_origin,
                ("source-actual", "native", *path, ordinal))
            actuals.append(SourceActual(
                actual_id, ordinal, keyword,
                ExpressionActual(expression.node_id), actual.parenthesized))
        return SourceSequenceValue(tuple(actuals))

    def syntax_value_tokens(value: ProductionPortValue) -> tuple[SourceToken, ...]:
        """Collect exact native token owners in traversal order, without spelling lookup."""
        found: list[SourceToken] = []
        pending: list[ProductionPortValue] = [value]
        while pending:
            item = pending.pop()
            if isinstance(item, SyntaxNode):
                found.extend(item.source_tokens)
                for field in reversed(item.fields):
                    pending.append(field.value)
            elif isinstance(item, SyntaxTokenValue):
                for part in item.source_slices:
                    found.append(part.token)
            elif isinstance(item, SyntaxNameSyntax):
                pending.append(item.token)
            elif isinstance(item, SyntaxTypeParameter):
                pending.append(item.value)
                pending.append(item.keyword_clause)
            elif isinstance(item, SyntaxTypeParameterKeyword):
                pending.append(item.equals)
                pending.append(item.name)
            elif isinstance(item, SyntaxSequence):
                pending.extend(reversed(item.items))
            elif isinstance(item, SyntaxMapping):
                for _k, val in reversed(item.entries):
                    pending.append(val)
            elif isinstance(item, SyntaxActualArgumentSequence):
                pending.extend(reversed(item.items))
            elif isinstance(item, ActualArgumentProductionResult):
                if isinstance(item.keyword, SyntaxNameSyntax):
                    pending.append(item.keyword)
                pending.append(item.expression)
            elif isinstance(item, ExpressionProductionResult):
                pending.append(item.expression)
            elif isinstance(item, SelectorProductionResult):
                pending.append(item.expression)
                pending.append(item.syntax)
            elif isinstance(item, SyntaxChoice):
                for arm in reversed(item.alternatives):
                    pending.append(arm.value)
            elif isinstance(item, (NumericKindSuffix, NamedKindSuffix,
                                   NumericCharacterKindPrefix,
                                   NamedCharacterKindPrefix)):
                pending.append(item.token if isinstance(item, (NumericKindSuffix,
                                                               NumericCharacterKindPrefix))
                               else item.name)
        unique: list[SourceToken] = []
        seen: set[int] = set()
        for token in found:
            if id(token) not in original_ids:
                raise ValueError(
                    "native syntax choice references a token outside the supplied SourceTokenDAG")
            if id(token) not in seen:
                seen.add(id(token))
                unique.append(token)
        return tuple(unique)

    def source_choice_for(value: SyntaxChoice) -> SourceChoice:
        candidates = choice_index.get(value.continuation_key, ())
        matches: list[SourceChoice] = []
        native_token_sets = tuple(
            {id(token) for token in syntax_value_tokens(arm.value)}
            for arm in value.alternatives)
        common_native_ids = (set.intersection(*native_token_sets)
                             if native_token_sets else set())
        for candidate in candidates:
            cand_alts = candidate.alternatives
            cand_guard = candidate.source_guard
            extra_implicit: SourceAlternative | None = None
            if (len(cand_alts) + 1 == len(value.alternatives)
                    and cand_alts
                    and isinstance(cand_alts[0].arm_id, ArmID)):
                imp_arm = ArmID.implicit_else(cand_alts[0].arm_id.conditional_origin)
                if value.alternatives[-1].arm_id == imp_arm:
                    imp_guard = arena.not_(cand_guard)
                    if arena.satisfiable(imp_guard) is not Proof.NO:
                        extra_implicit = SourceAlternative(imp_arm, imp_guard, ())
                        cand_alts = (*cand_alts, extra_implicit)
                        cand_guard = arena.or_(cand_guard, imp_guard)
            if len(cand_alts) != len(value.alternatives):
                continue
            if arena.equivalent(value.source_guard, cand_guard) is not Proof.YES:
                continue
            aligned = True
            for native_arm, source_arm in zip(
                    value.alternatives, cand_alts):
                native_token_ids = {
                    id(token) for token in syntax_value_tokens(native_arm.value)}
                source_token_ids = {
                    id(token) for token in _tokens(source_arm.items)}
                branch_native_ids = native_token_ids - common_native_ids
                if (native_arm.arm_id != source_arm.arm_id
                        or arena.equivalent(
                            native_arm.guard, source_arm.guard) is not Proof.YES
                        or not branch_native_ids.issubset(source_token_ids)):
                    aligned = False
                    break
            if aligned:
                if extra_implicit is not None:
                    matches.append(SourceChoice(
                        cand_alts, candidate.continuation_key, cand_guard))
                else:
                    matches.append(candidate)
        if len(matches) != 1:
            raise ValueError(
                "native SyntaxChoice has no unique exact SourceTokenDAG choice owner")
        return matches[0]

    def root_items(value: SourceSyntaxValue) -> tuple[SourceRootItem, ...] | None:
        result: list[SourceRootItem] = []
        pending: list[SourceSyntaxValue] = [value]
        while pending:
            current = pending.pop()
            if isinstance(current, (SourceChild, SourceChoice)):
                result.append(current)
            elif isinstance(current, SourceSequenceValue):
                pending.extend(reversed(current.items))
            else:
                return None
        return tuple(result)

    def finish_choice(
        value: SyntaxChoice,
        source_choice: SourceChoice,
        converted: list[SourceSyntaxValue],
        inherited_guard: GuardID,
    ) -> SourceSyntaxValue:
        # A projected choice keeps every source arm, with each effective arm
        # guard narrowed by the enclosing syntax context so the choice domain
        # equals its live manifestation under that context.
        arm_guards = tuple(
            arena.and_(inherited_guard, source_arm.guard)
            for source_arm in source_choice.alternatives)
        choice_guard = arena.or_(*arm_guards)
        child_alternatives: list[tuple[SourceRootItem, ...]] = []
        all_child_values = True
        for arm_value in converted:
            items = root_items(arm_value)
            if items is None:
                all_child_values = False
                break
            child_alternatives.append(items)
        if all_child_values:
            alternatives = tuple(
                SourceAlternative(
                    source_arm.arm_id, arm_guard, child_items,
                    source_arm.diagnostic)
                for source_arm, arm_guard, child_items in zip(
                    source_choice.alternatives, arm_guards,
                    child_alternatives))
            return SourceChoice(
                alternatives, source_choice.continuation_key,
                choice_guard)

        arm_values: list[SourceFieldValueAlternative] = []
        for source_arm, arm_guard, syntax_arm, converted_value in zip(
                source_choice.alternatives, arm_guards,
                value.alternatives, converted):
            exact_tokens = syntax_value_tokens(syntax_arm.value)
            owner = (exact_tokens[0].origin if exact_tokens else
                     source_arm.arm_id.conditional_origin
                     if isinstance(source_arm.arm_id, ArmID) else
                     source_arm.arm_id.invocation_origin
                     if isinstance(source_arm.arm_id, MacroExpansionArmID) else None)
            if owner is None:
                raise ValueError("native SyntaxChoice arm has no source origin owner")
            diagnostic = source_arm.diagnostic
            if isinstance(syntax_arm.value, SyntaxMissingTypeParameterValue):
                following = syntax_arm.value.following
                if len(following.source_slices) != 1:
                    raise ValueError("missing parameter delimiter requires exact source")
                diagnostic = SourceSyntaxDiagnostic(
                    following.source_slices[0].token.origin,
                    "Derived type parameter list contains an empty item")
            if isinstance(converted_value, SourceTypeParameterMarkerSyntax):
                diagnostic = converted_value.diagnostic
                converted_value = NoSourceValue()
            arm_values.append(SourceFieldValueAlternative(
                source_arm.arm_id, arm_guard, owner, exact_tokens,
                converted_value, diagnostic))
        origin = (source_choice.alternatives[0].arm_id.conditional_origin
                  if isinstance(source_choice.alternatives[0].arm_id, ArmID) else
                  source_choice.alternatives[0].arm_id.invocation_origin
                  if isinstance(source_choice.alternatives[0].arm_id,
                                MacroExpansionArmID) else None)
        if origin is None:
            raise ValueError("native SyntaxChoice has no source origin owner")
        identity = NodeID(
            origin, source_field_value_choice_path(
                value.continuation_key, choice_guard))
        return SourceFieldValueChoice(
            identity, origin, value.continuation_key, choice_guard,
            tuple(arm_values))

    def convert(root_value: ProductionPortValue, root_guard: GuardID,
                root_path: tuple[str | int, ...]) -> SourceSyntaxValue:
        work: list[tuple[Any, ...]] = [("eval", root_value, root_guard, root_path)]
        results: list[SourceSyntaxValue] = []
        while work:
            entry = work.pop()
            step_kind = entry[0]
            if step_kind == "const":
                results.append(entry[1])
                continue
            if step_kind == "eval":
                _, value, guard, path = entry
                vt = type(value)
                if vt is ExpressionProductionResult:
                    work.append(("eval", value.expression, guard, (*path, "expression")))
                elif vt is SyntaxTokenValue:
                    parts = slices(value)
                    if "type_parameters" in path:
                        if len(parts) != 1:
                            raise ValueError("type parameter delimiter must have one exact source slice")
                        part = parts[0]
                        if part.spelling in ("*", ":"):
                            results.append(SourceTypeParameterMarkerSyntax(
                                part,
                                SourceSyntaxDiagnostic(
                                    part.token.origin,
                                    f"{part.spelling!r} is not allowed as an array-constructor type parameter",
                                ),
                            ))
                        else:
                            results.append(parts[0])
                    elif (len(parts) == 1 and parts[0].start == 0
                          and parts[0].end == len(parts[0].token.spelling)):
                        results.append(parts[0].token)
                    else:
                        results.append(SourceSequenceValue(tuple(parts)))
                elif vt is SyntaxNameSyntax:
                    results.append(name_value(value))
                elif vt is SyntaxSequence or vt is SyntaxActualArgumentSequence:
                    work.append(("finish_sequence", len(value.items)))
                    for index in range(len(value.items) - 1, -1, -1):
                        work.append(("eval", value.items[index], guard, (*path, index)))
                elif vt is SyntaxScalar:
                    results.append(SourceScalarValue(value.value))
                elif vt is SyntaxAbsent:
                    results.append(NoSourceValue())
                elif vt is ActualArgumentProductionResult:
                    keyword = (
                        name_value(value.keyword)
                        if isinstance(value.keyword, SyntaxNameSyntax)
                        else NoSourceValue())
                    work.append(("finish_actual_arg", keyword, value.parenthesized))
                    work.append(("eval", value.expression, guard, (*path, "expression")))
                elif vt is SelectorProductionResult:
                    work.append(("finish_selector_result", value.selector.value))
                    work.append(("eval", value.expression, guard, (*path, "expression")))
                    work.append(("eval", value.syntax, guard, (*path, "syntax")))
                elif vt is SyntaxTypeParameter:
                    tokens = syntax_value_tokens(value)
                    if not tokens:
                        raise ValueError("type parameter has no exact source token origin")
                    work.append(("finish_type_param", tokens[0].origin, guard))
                    work.append(("eval", value.value, guard, (*path, "value")))
                    work.append(("eval", value.keyword_clause, guard, (*path, "keyword")))
                elif vt is SyntaxTypeParameterKeyword:
                    equal_parts = slices(value.equals)
                    if len(equal_parts) != 1:
                        raise ValueError("type parameter equals must have one exact source slice")
                    results.append(SourceTypeParameterKeywordSyntax(
                        name_value(value.name), equal_parts[0]))
                elif vt is SyntaxMapping:
                    keys = tuple(k for k, _v in value.entries)
                    work.append(("finish_mapping", keys))
                    for index in range(len(value.entries) - 1, -1, -1):
                        k, val = value.entries[index]
                        work.append(("eval", val, guard, (*path, k)))
                elif vt is SyntaxChoice:
                    source_choice = source_choice_for(value)
                    work.append(("finish_choice", value, source_choice, guard))
                    for index in range(len(value.alternatives) - 1, -1, -1):
                        arm = value.alternatives[index]
                        if isinstance(arm.value, SyntaxMissingTypeParameterValue):
                            work.append(("const", NoSourceValue()))
                        else:
                            work.append(("eval", arm.value,
                                         arena.and_(guard, arm.guard),
                                         (*path, "choice", index)))
                elif vt in (NoKindSuffix, NumericKindSuffix, NamedKindSuffix,
                            NumericCharacterKindPrefix, NamedCharacterKindPrefix):
                    results.append(kind_value(value, guard))
                elif isinstance(value, ExpressionProductionResult):
                    work.append(("eval", value.expression, guard, (*path, "expression")))
                elif isinstance(value, SelectorProductionResult):
                    work.append(("finish_selector_result", value.selector.value))
                    work.append(("eval", value.expression, guard, (*path, "expression")))
                    work.append(("eval", value.syntax, guard, (*path, "syntax")))
                elif isinstance(value, ActualArgumentProductionResult):
                    keyword = (
                        name_value(value.keyword)
                        if isinstance(value.keyword, SyntaxNameSyntax)
                        else NoSourceValue())
                    work.append(("finish_actual_arg", keyword, value.parenthesized))
                    work.append(("eval", value.expression, guard, (*path, "expression")))
                elif isinstance(value, SyntaxAbsent):
                    results.append(NoSourceValue())
                elif isinstance(value, SyntaxScalar):
                    results.append(SourceScalarValue(value.value))
                elif isinstance(value, SyntaxTypeParameterKeyword):
                    equal_parts = slices(value.equals)
                    if len(equal_parts) != 1:
                        raise ValueError("type parameter equals must have one exact source slice")
                    results.append(SourceTypeParameterKeywordSyntax(
                        name_value(value.name), equal_parts[0]))
                elif isinstance(value, SyntaxTypeParameter):
                    tokens = syntax_value_tokens(value)
                    if not tokens:
                        raise ValueError("type parameter has no exact source token origin")
                    work.append(("finish_type_param", tokens[0].origin, guard))
                    work.append(("eval", value.value, guard, (*path, "value")))
                    work.append(("eval", value.keyword_clause, guard, (*path, "keyword")))
                elif isinstance(value, SyntaxMapping):
                    keys = tuple(k for k, _v in value.entries)
                    work.append(("finish_mapping", keys))
                    for index in range(len(value.entries) - 1, -1, -1):
                        k, val = value.entries[index]
                        work.append(("eval", val, guard, (*path, k)))
                elif isinstance(value, (SyntaxSequence, SyntaxActualArgumentSequence)):
                    work.append(("finish_sequence", len(value.items)))
                    for index in range(len(value.items) - 1, -1, -1):
                        work.append(("eval", value.items[index], guard, (*path, index)))
                elif isinstance(value, SyntaxChoice):
                    source_choice = source_choice_for(value)
                    work.append(("finish_choice", value, source_choice, guard))
                    for index in range(len(value.alternatives) - 1, -1, -1):
                        arm = value.alternatives[index]
                        if isinstance(arm.value, SyntaxMissingTypeParameterValue):
                            work.append(("const", NoSourceValue()))
                        else:
                            work.append(("eval", arm.value,
                                         arena.and_(guard, arm.guard),
                                         (*path, "choice", index)))
                elif isinstance(value, SyntaxTokenValue):
                    parts = slices(value)
                    if "type_parameters" in path:
                        if len(parts) != 1:
                            raise ValueError("type parameter delimiter must have one exact source slice")
                        part = parts[0]
                        if part.spelling in ("*", ":"):
                            results.append(SourceTypeParameterMarkerSyntax(
                                part,
                                SourceSyntaxDiagnostic(
                                    part.token.origin,
                                    f"{part.spelling!r} is not allowed as an array-constructor type parameter",
                                ),
                            ))
                        else:
                            results.append(parts[0])
                    elif (len(parts) == 1 and parts[0].start == 0
                          and parts[0].end == len(parts[0].token.spelling)):
                        results.append(parts[0].token)
                    else:
                        results.append(SourceSequenceValue(tuple(parts)))
                elif isinstance(value, SyntaxNameSyntax):
                    results.append(name_value(value))
                elif isinstance(value, (NoKindSuffix, NumericKindSuffix, NamedKindSuffix,
                                      NumericCharacterKindPrefix, NamedCharacterKindPrefix)):
                    results.append(kind_value(value, guard))
                elif isinstance(value, SyntaxNode):
                    if not value.source_tokens:
                        raise ValueError("native syntax node has no exact source token origin")
                    if any(id(token) not in original_ids for token in value.source_tokens):
                        raise ValueError("native syntax node references a token outside the supplied SourceTokenDAG")
                    origin_token = value.source_tokens[0]
                    if value.syntax_class in (
                            SourceSyntaxClass.ARRAYREF,
                            SourceSyntaxClass.FUNCTIONCALL):
                        name_field = next((field for field in value.fields
                                           if field.key == "name"), None)
                        if (name_field is None
                                or not isinstance(name_field.value, SyntaxNameSyntax)
                                or not name_field.value.token.source_slices):
                            raise ValueError(
                                "native named expression has no exact designator token")
                        origin_token = name_field.value.token.source_slices[0].token
                    origin = origin_token.origin
                    node_id = NodeID(origin, ("native", value.syntax_class.value, *path))
                    node_kind = _node_kind(value.syntax_class)
                    # The expression kernel encodes an array-constructor type-spec as
                    # a compact Declaration-tagged node; preserve its actual role.
                    if (value.syntax_class is SourceSyntaxClass.DECLARATION
                            and path[-1:] == ("type_spec",)
                            and tuple(field.key for field in value.fields[:3])
                            == ("var_type", "kind", "kind_name")):
                        node_kind = SourceNodeKind.TYPE_SPECIFICATION
                    field_plan: list[tuple[str, str, Any]] = []
                    subtasks: list[tuple[Any, ...]] = []
                    for field in value.fields:
                        if (field.key == "args" and value.syntax_class in (
                                SourceSyntaxClass.CALL, SourceSyntaxClass.FUNCTIONCALL)):
                            if not isinstance(field.value, SyntaxActualArgumentSequence):
                                raise TypeError(
                                    "native call actuals must use SyntaxActualArgumentSequence")
                            field_plan.append(("actuals", "actuals", None))
                            subtasks.append(("actual_seq", field.value, guard, (*path, "actuals")))
                            continue
                        if (value.syntax_class is SourceSyntaxClass.MEMBERARRAYREF
                                and field.key == "indices"):
                            if not isinstance(field.value, SyntaxSequence):
                                raise TypeError("native MemberArrayRef indices must retain SyntaxSequence")
                            field_plan.append(("indices", "indices", None))
                            subtasks.append(("eval", field.value, guard, (*path, "indices")))
                            continue
                        if (value.syntax_class is SourceSyntaxClass.MEMBERARRAYREF
                                and field.key == "keyword_args"):
                            if isinstance(field.value, SyntaxAbsent):
                                field_plan.append(("static", "keyword_args", NoSourceValue()))
                            elif isinstance(field.value, SyntaxActualArgumentSequence):
                                field_plan.append(("keyword_actuals", "keyword_args", None))
                                subtasks.append(("actual_seq", field.value, guard, (*path, "keyword_args")))
                            else:
                                raise TypeError(
                                    "native MemberArrayRef keyword_args must be typed actuals or absent")
                            continue
                        if isinstance(field.value, SelectorProductionResult):
                            if node_kind is not SourceNodeKind.TYPE_SPECIFICATION:
                                raise ValueError("nested selector requires a type-spec owner")
                            selector = field.value
                            exact_slices = _selector_slice_parts(
                                selector.syntax, dag, original_ids, dag_index=index_obj)
                            if not exact_slices:
                                raise ValueError("native selector has no exact source token slices")
                            field_plan.append(("selector", field.key, (
                                SourceTypeSelectorKind(selector.selector.value),
                                exact_slices,
                                guard,
                            )))
                            subtasks.append(("eval", selector.syntax, guard, (*path, field.key, "syntax")))
                            subtasks.append(("eval", selector.expression, guard, (*path, field.key, "expression")))
                        elif field.key in ("kind_syntax", "character_kind_prefix"):
                            if not isinstance(field.value, (
                                    NoKindSuffix, NumericKindSuffix, NamedKindSuffix,
                                    NumericCharacterKindPrefix, NamedCharacterKindPrefix)):
                                raise TypeError(
                                    f"unregistered native literal kind value {type(field.value).__name__}")
                            field_plan.append(("static", field.key, kind_value(field.value, guard)))
                        elif (value.syntax_class is SourceSyntaxClass.IDENTIFIER
                              and field.key == "name") or (
                                value.syntax_class in (SourceSyntaxClass.CALL,
                                                       SourceSyntaxClass.FUNCTIONCALL)
                                and field.key == "name"):
                            if not isinstance(field.value, SyntaxNameSyntax):
                                raise TypeError(
                                    "native name field must retain SyntaxNameSyntax token lineage")
                            field_plan.append(("static", field.key, name_value(field.value)))
                        else:
                            field_plan.append(("eval", field.key, None))
                            subtasks.append(("eval", field.value, guard, (*path, field.key)))
                    work.append(("finish_node", node_id, node_kind, origin, guard,
                                 value.syntax_class, tuple(field_plan)))
                    work.extend(reversed(subtasks))
                else:
                    raise TypeError(f"unregistered native production value {type(value).__name__}")
            elif step_kind == "actual_seq":
                _, sequence, guard, seq_path = entry
                work.append(("finish_actual_seq", sequence, seq_path))
                for ordinal in range(len(sequence.items) - 1, -1, -1):
                    actual = sequence.items[ordinal]
                    if not isinstance(actual, ActualArgumentProductionResult):
                        raise TypeError(
                            "native actual sequence must retain ActualArgumentProductionResult")
                    work.append(("eval", actual.expression, guard,
                                 (*seq_path, ordinal, "expression")))
            elif step_kind == "finish_actual_seq":
                _, sequence, seq_path = entry
                count = len(sequence.items)
                expr_values = results[-count:] if count else []
                if count:
                    del results[-count:]
                actuals_out: list[SourceSyntaxValue] = []
                for ordinal, (actual, expression) in enumerate(zip(sequence.items, expr_values)):
                    if isinstance(expression, SourceChild):
                        expression_origin = nodes[expression.node_id].origin
                    elif isinstance(expression, SourceChoice):
                        first_child = next(
                            (item for alt in expression.alternatives
                             for item in alt.items if isinstance(item, SourceChild)),
                            None)
                        if first_child is None:
                            raise ValueError("guarded actual has no expression source node")
                        expression_origin = nodes[first_child.node_id].origin
                    else:
                        raise TypeError("native actual expression must project to a source node")
                    if isinstance(actual.keyword, SyntaxNameSyntax):
                        keyword_syntax = name_value(actual.keyword)
                        keyword_origin = keyword_syntax.source_slices[0].token.origin
                        kw: ActualKeywordToken | NoActualKeyword = ActualKeywordToken(
                            keyword_syntax.spelling, keyword_origin)
                    else:
                        kw = NoActualKeyword()
                    if isinstance(actual.by_val, SyntaxTokenValue):
                        if not isinstance(expression, SourceChild):
                            raise ValueError("guarded %VAL actual is not supported")
                        introducer = actual.by_val.source_slices[0].token.origin
                        actual_id = NodeID(
                            introducer,
                            ("source-actual", "native", *seq_path, ordinal))
                        actual_val: SourceActualValue = PercentValueActual(
                            expression.node_id, introducer)
                    elif isinstance(expression, SourceChoice):
                        actual_id = NodeID(
                            expression_origin,
                            ("source-actual", "native", *seq_path, ordinal))
                        actual_val = GuardedExpressionActual(expression)
                    else:
                        actual_id = NodeID(
                            expression_origin,
                            ("source-actual", "native", *seq_path, ordinal))
                        actual_val = ExpressionActual(expression.node_id)
                    actuals_out.append(SourceActual(
                        actual_id, ordinal, kw,
                        actual_val, actual.parenthesized))
                results.append(SourceSequenceValue(tuple(actuals_out)))
            elif step_kind == "finish_selector_result":
                _, selector_val = entry
                expr_val = results.pop()
                syntax_val = results.pop()
                results.append(SourceMappingValue((
                    SourceMappingEntry("selector", SourceScalarValue(selector_val)),
                    SourceMappingEntry("syntax", syntax_val),
                    SourceMappingEntry("expression", expr_val),
                )))
            elif step_kind == "finish_actual_arg":
                _, kw_val, parenthesized = entry
                expr_val = results.pop()
                results.append(SourceMappingValue((
                    SourceMappingEntry("expression", expr_val),
                    SourceMappingEntry("keyword", kw_val),
                    SourceMappingEntry("parenthesized", SourceScalarValue(parenthesized)),
                )))
            elif step_kind == "finish_type_param":
                _, param_origin, param_guard = entry
                expr_val = results.pop()
                kw_val = results.pop()
                if not isinstance(kw_val, (SourceTypeParameterKeywordSyntax,
                                           SourceFieldValueChoice, NoSourceValue)):
                    raise TypeError("type parameter keyword clause is not source syntax")
                if not isinstance(expr_val, (SourceChild, SourceChoice,
                                             SourceFieldValueChoice,
                                             SourceTypeParameterMarkerSyntax)):
                    raise TypeError("type parameter value is not source syntax")
                results.append(SourceTypeParameterSyntax(
                    NodeID(param_origin, ("type-parameter",)), kw_val, expr_val, param_guard))
            elif step_kind == "finish_sequence":
                _, count = entry
                items = results[-count:] if count else []
                if count:
                    del results[-count:]
                results.append(SourceSequenceValue(tuple(items)))
            elif step_kind == "finish_choice":
                _, syntax_choice, source_choice, inherited_guard = entry
                count = len(syntax_choice.alternatives)
                converted = results[-count:] if count else []
                if count:
                    del results[-count:]
                results.append(finish_choice(
                    syntax_choice, source_choice, converted, inherited_guard))
            elif step_kind == "finish_node":
                _, node_id, node_kind, origin, guard, syntax_class, field_plan = entry
                needed = sum(2 if fkind == "selector" else 0 if fkind == "static" else 1
                             for fkind, _, _ in field_plan)
                consumed = results[-needed:] if needed else []
                if needed:
                    del results[-needed:]
                pos = 0
                fields_out: list[SourceField] = []
                for fkind, fkey, fmeta in field_plan:
                    if fkind == "actuals":
                        item = consumed[pos]
                        pos += 1
                        fields_out.append(SourceField(
                            ("actuals",), SourceFieldName.ACTUALS, (item,)))
                    elif fkind == "indices":
                        item = consumed[pos]
                        pos += 1
                        assert isinstance(item, SourceSequenceValue)
                        fields_out.append(SourceField(
                            ("indices",), _field_name("indices"), (item,)))
                    elif fkind == "keyword_actuals":
                        item = consumed[pos]
                        pos += 1
                        fields_out.append(SourceField(
                            ("keyword_args",), _field_name("keyword_args"), (item,)))
                    else:
                        if fkind == "static":
                            item = fmeta
                        elif fkind == "selector":
                            sel_syntax = consumed[pos]
                            sel_expr = consumed[pos + 1]
                            pos += 2
                            sel_kind, exact_slices, sel_guard = fmeta
                            item = SourceTypeSelectorSyntax(
                                sel_kind, exact_slices, sel_syntax, sel_expr, sel_guard)
                        else:
                            item = consumed[pos]
                            pos += 1
                        field_items: tuple[SourceSyntaxValue, ...] = (
                            item.items if isinstance(item, SourceSequenceValue)
                            and fkey != "type_parameters" else (item,)
                        )
                        field_name = _field_name(fkey)
                        if node_kind is SourceNodeKind.TYPE_SPECIFICATION:
                            field_name = {
                                "var_type": SourceFieldName.CATEGORY,
                                "kind": SourceFieldName.KIND_VALUE,
                                "kind_name": SourceFieldName.KIND_NAME,
                            }.get(fkey, field_name)
                        fields_out.append(SourceField((fkey,), field_name, field_items))
                node = SourceNode(node_id, node_kind, origin,
                                  guard, tuple(fields_out), syntax_class)
                if node_id in nodes:
                    raise ValueError("native syntax tree repeats a structural node identity")
                nodes[node_id] = node
                results.append(SourceChild(node_id))
        if len(results) != 1:
            raise RuntimeError("iterative native syntax conversion left unmatched results")
        return results[0]

    if root_paths is not None and len(root_paths) != len(values):
        raise ValueError("native syntax root paths do not match their result values")
    projected = tuple(convert(
        value, source_guard,
        root_paths[index] if root_paths is not None else (index,))
        for index, value in enumerate(values))
    return projected, tuple(nodes.values())


def _build_native_source_program(
    syntax: NativeSyntaxProgram, bundle: SourceEventBundle, dag: SourceTokenDAG,
) -> SourceProgram:
    if syntax.source_id != bundle.source_id or dag.source_id != bundle.source_id:
        raise ValueError("native syntax, events and token DAG have different SourceID")
    if dag.source_bundle != bundle:
        raise ValueError("source token DAG has a different canonical source-event owner")
    if dag.epoch_ids != tuple(epoch.epoch_id for epoch in bundle.macro_epochs):
        raise ValueError("source token DAG has a different canonical epoch registry")
    if syntax.guard_domain != bundle.guard_domain or syntax.guard_domain != dag.guard_domain:
        raise ValueError("native syntax and source events have different guard domains")
    if not any(syntax.source_path in source_file.file_id.key for source_file in bundle.files):
        raise ValueError("native syntax source path is absent from its source-event bundle")
    validate_token_dag_sequence(dag)
    arena = GuardArena.from_snapshot(bundle.guard_domain)
    roots, nodes = _native_syntax_values(
        syntax.items, dag, arena.true(), arena)
    node_map = {node.node_id: node for node in nodes}
    by_file: dict[FileID, list[SourceRootItem]] = {
        source_file.file_id: [] for source_file in bundle.files
    }
    for root in roots:
        if not isinstance(root, (SourceChild, SourceChoice)):
            raise TypeError(
                "native top-level production root must be a syntax node or source choice")
        owner = _root_item_owner(root, node_map, _conditional_arm_owners(bundle.files))
        if owner not in by_file:
            raise ValueError("native syntax root belongs to an unknown source file")
        by_file[owner].append(root)
    files = tuple(SourceFile(
        source_file.file_id, source_file.origins, tuple(by_file[source_file.file_id]),
        source_file.events, source_file.guard_domain, source_file.source_id,
        source_file.epoch_ids, source_file.expansion_entries)
        for source_file in bundle.files)
    program = SourceProgram(
        bundle.source_id, files, nodes, bundle.macro_epochs, bundle.diagnostics,
        bundle.guard_domain, dag.macro_invocations, dag.normalization)
    object.__setattr__(program, "_macro_candidate_diagnostics", dag.diagnostics)
    validate_source_program(program, syntax.guard_domain, _verified_canonical_dag=dag)
    return program


def build_source_program(
    syntax: GuardedSyntaxProgram | NativeSyntaxProgram,
    bundle: SourceEventBundle,
    dag: SourceTokenDAG,
    *,
    native_slot_sources: list[tuple[GuardedNativeExpressionSlot, SourceSyntaxValue]] | None = None,
    native_type_selector_sources: list[tuple[GuardedNativeTypeSelectorSlot, NodeID, SourceTypeSelectorSyntax]] | None = None,
    native_expression_list_sources: list[tuple[GuardedNativeExpressionListSlot, NodeID, SourceSyntaxValue]] | None = None,
) -> SourceProgram:
    """Convert parser syntax nodes into a closed, guard-preserving SourceProgram.

    The parser AST is used only to establish structural nodes. Raw spelling,
    source conditions, macro epochs and include provenance remain in the
    event bundle/token DAG attached to the same SourceProgram files.
    """
    if isinstance(syntax, NativeSyntaxProgram):
        return _build_native_source_program(syntax, bundle, dag)
    if native_slot_sources is not None and native_slot_sources:
        raise ValueError("native slot source output must be empty on entry")
    if native_type_selector_sources is not None and native_type_selector_sources:
        raise ValueError("native type selector source output must be empty on entry")
    if native_expression_list_sources is not None and native_expression_list_sources:
        raise ValueError("native expression-list source output must be empty on entry")
    if syntax.source_id != bundle.source_id or dag.source_id != bundle.source_id:
        raise ValueError("source syntax, events and token DAG have different SourceID")
    if dag.source_bundle != bundle:
        raise ValueError("source token DAG has a different canonical source-event owner")
    if dag.epoch_ids != tuple(epoch.epoch_id for epoch in bundle.macro_epochs):
        raise ValueError("source token DAG has a different canonical epoch registry")
    if syntax.guard_domain != bundle.guard_domain or syntax.guard_domain != dag.guard_domain:
        raise ValueError("source syntax and source events have different guard domains")
    validate_token_dag_sequence(dag)
    if not bundle.files:
        raise ValueError("SourceProgram requires at least one source file")

    all_origins = tuple(origin for source_file in bundle.files for origin in source_file.origins)
    dag_index = _build_dag_projection_index(dag.items)
    source_tokens = dag_index.original_tokens
    original_ids = dag_index.original_ids
    token_origins = tuple(token.origin for token in source_tokens)
    origins_by_line: dict[int, list[OriginID]] = {}
    for origin in token_origins:
        ln_k = origin.source_span.start_line
        lst_o = origins_by_line.get(ln_k)
        if lst_o is None:
            origins_by_line[ln_k] = [origin]
        else:
            lst_o.append(origin)
    all_origins_by_line: dict[int, list[OriginID]] = {}
    for origin in all_origins:
        ln_k = origin.source_span.start_line
        lst_ao = all_origins_by_line.get(ln_k)
        if lst_ao is None:
            all_origins_by_line[ln_k] = [origin]
        else:
            lst_ao.append(origin)
    token_indices_by_origin: dict[OriginID, list[int]] = {}
    token_indices_by_line: dict[int, list[int]] = {}
    for idx, tok in enumerate(source_tokens):
        orig_k = tok.origin
        lst_to = token_indices_by_origin.get(orig_k)
        if lst_to is None:
            token_indices_by_origin[orig_k] = [idx]
        else:
            lst_to.append(idx)
        ln_k = orig_k.source_span.start_line
        lst_tl = token_indices_by_line.get(ln_k)
        if lst_tl is None:
            token_indices_by_line[ln_k] = [idx]
        else:
            lst_tl.append(idx)
    proof_arena = GuardArena.from_snapshot(bundle.guard_domain)

    single_guard_domain = not bundle.guard_domain.atoms and not bundle.guard_domain.groups

    def same_guard(left: GuardID, right: GuardID) -> bool:
        return left == right if single_guard_domain else _same_guard(proof_arena, left, right)

    token_cursor = 0
    nodes: dict[NodeID, SourceNode] = {}
    # Some parser constructs intentionally expose one source statement through
    # more than one AST view. In particular, a parameterized ENTRY shares its
    # trailing body nodes with the containing procedure. Keep one SourceNode
    # identity for an exact reused parser object in the same guard context.
    ast_object_nodes: dict[
        int, list[tuple[GuardID, tuple[SourceArmPathEntry, ...], NodeID]]
    ] = {}
    choices = dag_index.choice_index
    # The candidate pool below consumes live source domains as each guarded
    # projection matches them. A projection that is wholly inert under its
    # inherited guard consumes nothing, so it still finds its source owner in
    # this immutable snapshot of every token-DAG choice.
    original_choices: dict[tuple[str | int, ...], tuple[SourceChoice, ...]] = {
        key: tuple(candidates) for key, candidates in choices.items()}
    # A guarded parser can retain the same parser-owned slot each time it
    # closes a nested branch continuation. Collapse only duplicate wrappers
    # around that exact immutable slot record, and only when their provenance
    # agrees. Equal AST projections or equal spellings are not sufficient:
    # separate activations may legitimately project similar values.
    unique_native_slots_by_slot: dict[int, GuardedNativeExpressionSlot] = {}
    for candidate in syntax.native_expression_slots:
        slot_id = id(candidate.slot)
        existing = unique_native_slots_by_slot.get(slot_id)
        if existing is None:
            unique_native_slots_by_slot[slot_id] = candidate
            continue
        if (existing.outer_guard != candidate.outer_guard
                or existing.outer_arm_path != candidate.outer_arm_path
                or existing.slot.activation != candidate.slot.activation
                or existing.slot.active_guard != candidate.slot.active_guard
                or existing.slot.source_paths != candidate.slot.source_paths
                or existing.slot.native_result != candidate.slot.native_result
                or existing.slot.projected is not candidate.slot.projected):
            raise ValueError(
                "repeated native expression slot has conflicting source provenance")
    native_slots = tuple(unique_native_slots_by_slot.values())
    native_selector_slots = syntax.native_type_selector_slots
    unique_native_list_slots_by_slot: dict[int, GuardedNativeExpressionListSlot] = {}
    for list_candidate in syntax.native_expression_list_slots:
        slot_id = id(list_candidate.slot)
        existing_list = unique_native_list_slots_by_slot.get(slot_id)
        if existing_list is None:
            unique_native_list_slots_by_slot[slot_id] = list_candidate
            continue
        if (existing_list.outer_guard != list_candidate.outer_guard
                or existing_list.outer_arm_path != list_candidate.outer_arm_path
                or existing_list.slot.activation != list_candidate.slot.activation
                or existing_list.slot.active_guard != list_candidate.slot.active_guard
                or existing_list.slot.source_paths != list_candidate.slot.source_paths
                or existing_list.slot.native_result != list_candidate.slot.native_result
                or existing_list.slot.projected is not list_candidate.slot.projected
                or existing_list.slot.owner is not candidate.slot.owner
                or existing_list.slot.field_key != candidate.slot.field_key):
            raise ValueError(
                "repeated native expression-list slot has conflicting source provenance")
    native_list_slots = tuple(unique_native_list_slots_by_slot.values())
    native_slots_by_projected: dict[int, list[GuardedNativeExpressionSlot]] = {}
    native_slots_by_owner_field: dict[tuple[int, str], list[GuardedNativeExpressionSlot]] = {}
    native_owned_fields_by_owner: dict[int, set[str]] = {}
    for _nslot in native_slots:
        native_slots_by_projected.setdefault(id(_nslot.slot.projected), []).append(_nslot)
        if _nslot.slot.owner is not None and _nslot.slot.field_key is not None:
            native_slots_by_owner_field.setdefault(
                (id(_nslot.slot.owner), _nslot.slot.field_key), []).append(_nslot)
            native_owned_fields_by_owner.setdefault(
                id(_nslot.slot.owner), set()).add(_nslot.slot.field_key)
    native_list_slots_by_owner_field: dict[tuple[int, str], list[GuardedNativeExpressionListSlot]] = {}
    native_list_slots_by_owner: dict[int, list[GuardedNativeExpressionListSlot]] = {}
    for _lslot in native_list_slots:
        if _lslot.slot.owner is not None:
            native_list_slots_by_owner.setdefault(id(_lslot.slot.owner), []).append(_lslot)
            if _lslot.slot.field_key is not None:
                native_list_slots_by_owner_field.setdefault(
                    (id(_lslot.slot.owner), _lslot.slot.field_key), []).append(_lslot)
    serialized_slots_by_type: dict[str, list[GuardedNativeExpressionSlot]] | None = None
    native_selector_slots_by_owner: dict[int, list[GuardedNativeTypeSelectorSlot]] = {}
    for _sslot in native_selector_slots:
        if _sslot.slot.owner is not None:
            native_selector_slots_by_owner.setdefault(
                id(_sslot.slot.owner), []).append(_sslot)
    consumed_native_slots: list[GuardedNativeExpressionSlot] = []
    consumed_native_slot_ids: set[int] = set()
    native_slot_values: dict[int, SourceSyntaxValue] = {}
    consumed_native_selector_slots: list[GuardedNativeTypeSelectorSlot] = []
    consumed_native_selector_slot_ids: set[int] = set()
    consumed_native_list_slots: list[GuardedNativeExpressionListSlot] = []
    consumed_native_list_slot_ids: set[int] = set()
    serialized_slot_ast_cache: dict[int, Any] = {}
    implicit_arm_guards, cond_end_guards = _conditional_implicit_else_guards(
        bundle.files, proof_arena)
    source_arm_path_guards: dict[SourceAlternativeID, set[GuardID]] = {}
    for candidates in choices.values():
        for choice in candidates:
            for alternative in choice.alternatives:
                source_arm_path_guards.setdefault(alternative.arm_id, set()).add(
                    alternative.guard)
            if choice.alternatives and isinstance(choice.alternatives[0].arm_id, ArmID):
                imp_id = ArmID.implicit_else(choice.alternatives[0].arm_id.conditional_origin)
                imp_g = proof_arena.not_(choice.source_guard)
                if proof_arena.satisfiable(imp_g) is not Proof.NO:
                    source_arm_path_guards.setdefault(imp_id, set()).add(imp_g)
                    if imp_id in implicit_arm_guards:
                        source_arm_path_guards[imp_id].add(implicit_arm_guards[imp_id])
    source_arm_guards: dict[ArmID, GuardID] = {
        event.payload.arm_id: event.guard
        for source_file in bundle.files
        for event in source_file.events
        if isinstance(event.payload, SourceConditionalArmEvent)
    }
    source_arm_guards.update(implicit_arm_guards)
    candidate_domains: dict[int, GuardID] = {}
    for candidates in choices.values():
        for choice in candidates:
            if (choice.alternatives
                    and isinstance(choice.alternatives[0].arm_id, ArmID)):
                cond_origin = choice.alternatives[0].arm_id.conditional_origin
                end_g = cond_end_guards.get(cond_origin)
                if end_g is not None and proof_arena.satisfiable(
                        proof_arena.and_(end_g, proof_arena.not_(choice.source_guard))) is not Proof.NO:
                    candidate_domains[id(choice)] = end_g

    def source_arm_path_is_owned(entry: SourceArmPathEntry) -> bool:
        owned_guards = source_arm_path_guards.get(entry.arm_id, ())
        if any(same_guard(source_guard, entry.guard) for source_guard in owned_guards):
            return True
        if len(owned_guards) > 1:
            # A suffix duplicated under several contexts is represented once;
            # its arm then owns the union of the duplicated arm guards.
            union = proof_arena.or_(*owned_guards)
            return (same_guard(union, entry.guard)
                    or _symbolically_equivalent_guards(proof_arena, union, entry.guard))
        return False

    def canonical_arm_path(
        path: tuple[SourceArmPathEntry, ...],
    ) -> tuple[SourceArmPathEntry, ...]:
        """Compare parser paths using each arm's source-event guard context."""
        return tuple(SourceArmPathEntry(
            entry.arm_id,
            source_arm_guards.get(entry.arm_id, entry.guard)
            if isinstance(entry.arm_id, ArmID) else entry.guard)
            for entry in path)

    def native_expression_value(
        value: object, guard: GuardID, structural_path: tuple[str | int, ...],
        arm_path: tuple[SourceArmPathEntry, ...],
    ) -> SourceSyntaxValue | None:
        nonlocal token_cursor
        raw_matches = native_slots_by_projected.get(id(value))
        matches = tuple(raw_matches) if raw_matches else ()
        serialized_descendants: tuple[GuardedNativeExpressionSlot, ...] = ()
        if not matches and (type(value) is dict or isinstance(value, Mapping)) and "__type__" in value:
            # I/O expressions are serialized into tagged dictionaries on the
            # legacy IoStatement AST. Recover their native slot by exact AST
            # serialization plus the syntax node's source-token identity.
            from alforce.ast_nodes import ast_node_to_dict

            def _slot_dict(s: GuardedNativeExpressionSlot) -> Any:
                sid = id(s)
                cached = serialized_slot_ast_cache.get(sid)
                if cached is None and sid not in serialized_slot_ast_cache:
                    cached = ast_node_to_dict(s.slot.projected)
                    serialized_slot_ast_cache[sid] = cached
                return cached

            nonlocal serialized_slots_by_type
            if serialized_slots_by_type is None:
                serialized_slots_by_type = {}
                for _s in native_slots:
                    _p = _s.slot.projected
                    _tkey = "__dict__" if (type(_p) is dict or isinstance(_p, Mapping)) else type(_p).__name__
                    serialized_slots_by_type.setdefault(_tkey, []).append(_s)
            _vtype = value.get("__type__")
            _cand_slots = (
                (*serialized_slots_by_type.get(str(_vtype), ()),
                 *serialized_slots_by_type.get("__dict__", ()))
                if isinstance(_vtype, str) else native_slots
            )
            serialized_matches = tuple(
                slot for slot in _cand_slots
                if _slot_dict(slot) == value)
            if serialized_matches:
                name = value.get("name")
                if isinstance(name, str):
                    origin = resolve_origin(value, None)
                    serialized_matches = tuple(
                        slot for slot in serialized_matches
                        if isinstance(slot.slot.native_result, ExpressionProductionResult)
                        and isinstance(slot.slot.native_result.expression, SyntaxNode)
                        and any(field.key == "name"
                                and isinstance(field.value, SyntaxNameSyntax)
                                and field.value.token.source_slices
                                and field.value.token.source_slices[0].token.origin == origin
                                for field in slot.slot.native_result.expression.fields))
                if len(serialized_matches) > 1:
                    dag_token_indices = dag_index.original_order

                    def source_start(candidate: GuardedNativeExpressionSlot) -> int:
                        if (canonical_arm_path(candidate.outer_arm_path) != arm_path
                                or proof_arena.equivalent(candidate.outer_guard, guard)
                                is not Proof.YES
                                or proof_arena.equivalent(candidate.slot.active_guard, guard)
                                is not Proof.YES
                                or not isinstance(candidate.slot.native_result,
                                                  ExpressionProductionResult)
                                or not isinstance(candidate.slot.native_result.expression,
                                                  SyntaxNode)):
                            return len(source_tokens) + 1
                        positions = [dag_token_indices[id(token)]
                                     for token in candidate.slot.native_result.expression.source_tokens
                                     if id(token) in dag_token_indices]
                        return min((position for position in positions
                                    if position >= token_cursor),
                                   default=len(source_tokens) + 1)

                    ordered_matches = sorted(serialized_matches, key=source_start)
                    if (not ordered_matches
                            or source_start(ordered_matches[0]) > len(source_tokens)
                            or (len(ordered_matches) > 1
                                and source_start(ordered_matches[0])
                                == source_start(ordered_matches[1]))):
                        raise ValueError(
                            "serialized I/O expression has no unique source-token slot")
                    serialized_matches = (ordered_matches[0],)
                matches = serialized_matches
                if matches:
                    parent = matches[0].slot.projected
                    descendants: set[int] = set()

                    pending_ast: list[object] = [parent]
                    while pending_ast:
                        item = pending_ast.pop()
                        if isinstance(item, ASTNode):
                            if id(item) in descendants:
                                continue
                            descendants.add(id(item))
                            for field in fields(item):
                                pending_ast.append(getattr(item, field.name))
                        elif isinstance(item, (list, tuple)):
                            pending_ast.extend(item)
                        elif type(item) is dict or isinstance(item, Mapping):
                            pending_ast.extend(item.values())
                    desc_slots: list[GuardedNativeExpressionSlot] = []
                    for desc_id in descendants:
                        for candidate in native_slots_by_projected.get(desc_id, ()):
                            if candidate is not matches[0]:
                                desc_slots.append(candidate)
                    serialized_descendants = tuple(desc_slots)
        if not matches:
            return None
        if len(matches) != 1:
            raise ValueError("native expression projection has multiple exact field slots")
        slot = matches[0]
        if canonical_arm_path(slot.outer_arm_path) != arm_path:
            raise ValueError("native expression field slot has a different inherited arm path")
        def _slot_guard_covers(slot_guard: GuardID) -> bool:
            return (
                same_guard(slot_guard, guard)
                or proof_arena.implies(guard, slot_guard) is Proof.YES
            )

        if (not _slot_guard_covers(slot.outer_guard)
                or not _slot_guard_covers(slot.slot.active_guard)):
            raise ValueError(
                "native expression field slot guard differs from its AST owner: "
                f"slot={slot.outer_guard.expression_key!r}/"
                f"{slot.slot.active_guard.expression_key!r}, "
                f"owner={guard.expression_key!r}")
        if slot.slot.activation.source_id != dag.source_id:
            raise ValueError("native expression activation belongs to a different SourceID")
        for path in slot.slot.source_paths:
            for entry in path:
                if not source_arm_path_is_owned(entry):
                    expected_guards = tuple(
                        value.expression_key for value in
                        source_arm_path_guards.get(entry.arm_id, ()))
                    raise ValueError(
                            "native expression field slot contains a foreign source arm path: "
                            f"{entry.arm_id!r} has {entry.guard.expression_key!r}, "
                        f"expected one of {expected_guards!r}")
        prior_value = native_slot_values.get(id(slot))
        if prior_value is not None:
            # Some legacy AST adapters reuse one exact expression object in
            # multiple compatibility fields (for example CASE value -> both
            # low and high). Keep that one canonical source node shared; only
            # a repeated reference to the same slot/projection may take this
            # path. Distinct activations or source tokens remain distinct.
            return prior_value
        if id(slot) in consumed_native_slot_ids:
            raise ValueError("native expression slot was consumed without a source value")
        projected, native_nodes = _native_syntax_values(
            (slot.slot.native_result,), dag, guard, proof_arena,
            root_paths=(structural_path,), dag_index=dag_index)
        for native_node in native_nodes:
            if native_node.node_id in nodes:
                raise ValueError("native expression field slot repeats a SourceNode identity")
            nodes[native_node.node_id] = native_node
        native_slot_values[id(slot)] = projected[0]
        consumed_native_slots.append(slot)
        consumed_native_slot_ids.add(id(slot))
        for descendant in serialized_descendants:
            if canonical_arm_path(descendant.outer_arm_path) != arm_path:
                raise ValueError(
                    "serialized I/O expression child slot has a different arm path")
            if (proof_arena.equivalent(descendant.outer_guard, guard) is not Proof.YES
                    or proof_arena.equivalent(descendant.slot.active_guard, guard)
                    is not Proof.YES):
                raise ValueError(
                    "serialized I/O expression child slot has a different guard")
            if id(descendant) in consumed_native_slot_ids:
                raise ValueError(
                    "serialized I/O expression child slot was consumed more than once")
            consumed_native_slots.append(descendant)
            consumed_native_slot_ids.add(id(descendant))
        if (type(value) is dict or isinstance(value, Mapping)) and "__type__" in value \
                and isinstance(slot.slot.native_result, ExpressionProductionResult):
            nested_tokens = getattr(slot.slot.native_result.expression, "source_tokens", ())
            dag_token_indices = dag_index.original_order
            covered_indices = [dag_token_indices[id(token)] for token in nested_tokens
                               if id(token) in dag_token_indices]
            if covered_indices:
                token_cursor = max(token_cursor, max(covered_indices) + 1)
        if native_slot_sources is not None:
            native_slot_sources.append((slot, projected[0]))
        return projected[0]

    def _visit_owned_expression(
        owner: object, field_name: str, owned_slots: tuple[GuardedNativeExpressionSlot, ...],
        item: object, path: tuple[str | int, ...], guard: GuardID,
        structural_path: tuple[str | int, ...], arm_path: tuple[SourceArmPathEntry, ...],
    ) -> SourceSyntaxValue:
        matches = tuple(slot for slot in owned_slots
                        if slot.slot.field_path == path)
        if matches:
            if len(matches) != 1:
                raise ValueError("dimension field path has multiple native expression slots")
            guarded_slot = matches[0]
            slot = guarded_slot.slot
            expected_value: object
            if (field_name == "dimension"
                    or field_name == "proc_param_dims"
                    and isinstance(owner, InterfaceBlock)):
                if isinstance(slot.projected, Literal) and slot.projected.lit_type == "INTEGER":
                    expected_value = int(slot.projected.value)
                elif isinstance(slot.projected, Identifier):
                    expected_value = slot.projected.name
                elif (isinstance(slot.projected, UnaryOp)
                      and slot.projected.op in ("-", "+")
                      and isinstance(slot.projected.operand, Literal)
                      and slot.projected.operand.lit_type == "INTEGER"):
                    operand = int(slot.projected.operand.value)
                    expected_value = -operand if slot.projected.op == "-" else operand
                else:
                    raise ValueError(
                        "dimension native slot has no scalar compatibility value")
            elif field_name == "message" and isinstance(owner, Stop):
                if not isinstance(slot.projected, Literal):
                    raise ValueError("STOP message native slot is not a literal")
                literal_type = (slot.projected.lit_type or "").upper()
                if literal_type == "INTEGER":
                    expected_value = str(slot.projected.value)
                elif literal_type in ("CHARACTER", "STRING"):
                    spelling = str(slot.projected.value)
                    quote_index = min((index for index, char in enumerate(spelling)
                                       if char in "'\""), default=-1)
                    if quote_index < 0 or len(spelling) <= quote_index + 1:
                        raise ValueError("STOP message literal has no quote delimiters")
                    quote = spelling[quote_index]
                    if spelling[-1] != quote:
                        raise ValueError("STOP message literal has mismatched delimiters")
                    expected_value = spelling[quote_index + 1:-1].replace(
                        quote + quote, quote)
                else:
                    raise ValueError("STOP message slot has an unsupported literal type")
            elif (isinstance(owner, IoStatement)
                  and field_name in owner.__dataclass_fields__
                  and isinstance(slot.projected, ASTNode)):
                expected_value = ast_node_to_dict(slot.projected)
            else:
                raise ValueError("native expression slot has an unregistered owner field")
            if item != expected_value:
                raise ValueError(
                    f"native expression differs from its exact AST field {field_name}")
            if id(guarded_slot) in consumed_native_slot_ids:
                raise ValueError("native expression field slot was consumed more than once")
            if canonical_arm_path(guarded_slot.outer_arm_path) != arm_path:
                raise ValueError(
                    "native expression field slot has a different inherited arm path")
            if (not (same_guard(guarded_slot.outer_guard, guard)
                     or proof_arena.implies(guard, guarded_slot.outer_guard) is Proof.YES)
                    or not (same_guard(slot.active_guard, guard)
                            or proof_arena.implies(guard, slot.active_guard) is Proof.YES)):
                raise ValueError("native expression field slot guard differs from its AST owner")
            if slot.activation.source_id != dag.source_id:
                raise ValueError(
                    "native expression activation belongs to a different SourceID")
            for source_path in slot.source_paths:
                for entry in source_path:
                    if not source_arm_path_is_owned(entry):
                        raise ValueError(
                            "native expression field slot contains a foreign source arm path")
            projected, native_nodes = _native_syntax_values(
                (slot.native_result,), dag, guard, proof_arena,
                root_paths=(structural_path,), dag_index=dag_index)
            for native_node in native_nodes:
                if native_node.node_id in nodes:
                    raise ValueError(
                        "native expression field slot repeats a SourceNode identity")
                nodes[native_node.node_id] = native_node
            consumed_native_slots.append(guarded_slot)
            consumed_native_slot_ids.add(id(guarded_slot))
            if native_slot_sources is not None:
                native_slot_sources.append((guarded_slot, projected[0]))
            if not isinstance(projected[0], SourceChild):
                raise TypeError("dimension bound must project to a SourceNode")
            return projected[0]
        if isinstance(item, (list, tuple)):
            return SourceSequenceValue(tuple(
                _visit_owned_expression(
                    owner, field_name, owned_slots, child, (*path, index),
                    guard, structural_path, arm_path)
                for index, child in enumerate(item)))
        if (type(item) is dict or isinstance(item, Mapping)) and "__type__" not in item:
            return SourceMappingValue(tuple(
                SourceMappingEntry(str(key), _visit_owned_expression(
                    owner, field_name, owned_slots, child, (*path, str(key)),
                    guard, structural_path, arm_path))
                for key, child in item.items()))
        return syntax_value(item, guard, (*structural_path, *path),
                            resolve_origin(owner, None), arm_path)

    def native_owned_expression_value(
        owner: object, field_name: str, value: object, guard: GuardID,
        structural_path: tuple[str | int, ...],
        arm_path: tuple[SourceArmPathEntry, ...],
    ) -> SourceSyntaxValue:
        owned_slots = tuple(native_slots_by_owner_field.get((id(owner), field_name), ()))
        return _visit_owned_expression(
            owner, field_name, owned_slots, value, (), guard, structural_path, arm_path)

    def native_expression_list_value(
        owner: object, value: object, guard: GuardID,
        structural_path: tuple[str | int, ...],
        arm_path: tuple[SourceArmPathEntry, ...], field_key: str,
    ) -> SourceSequenceValue | None:
        matches = tuple(native_list_slots_by_owner_field.get((id(owner), field_key), ()))
        if not matches:
            return None
        if len(matches) != 1:
            raise ValueError("native expression-list owner has multiple exact field slots")
        guarded_slot = matches[0]
        slot = guarded_slot.slot
        if slot.projected is not value:
            raise ValueError("native expression-list slot does not own its exact AST field")
        if id(guarded_slot) in consumed_native_list_slot_ids:
            raise ValueError("native expression-list slot was consumed more than once")
        expected_owner_field = (
            isinstance(owner, ArrayRef)
            or type(owner) is dict and owner.get("__type__") == "MemberArrayRef")
        if field_key != "indices" or not expected_owner_field:
            raise ValueError("native expression-list slot has an unregistered owner field")
        if canonical_arm_path(guarded_slot.outer_arm_path) != arm_path:
            raise ValueError("native expression-list slot has a different inherited arm path")
        if (not same_guard(guarded_slot.outer_guard, guard)
                or not same_guard(slot.active_guard, guard)):
            raise ValueError("native expression-list slot guard differs from its AST owner")
        if slot.activation.source_id != dag.source_id:
            raise ValueError(
                "native expression-list activation belongs to a different SourceID")
        for path in slot.source_paths:
            for entry in path:
                if not source_arm_path_is_owned(entry):
                    raise ValueError(
                        "native expression-list slot contains a foreign source arm path")
        projected, list_nodes = _native_syntax_values(
            (slot.native_result,), dag, guarded_slot.outer_guard, proof_arena,
            root_paths=(structural_path,), dag_index=dag_index)
        for list_node in list_nodes:
            if list_node.node_id in nodes:
                raise ValueError("native expression-list repeats a SourceNode identity")
            nodes[list_node.node_id] = list_node
        if not isinstance(projected[0], SourceSequenceValue):
            raise TypeError("native expression-list result must retain a source sequence")
        consumed_native_list_slots.append(guarded_slot)
        consumed_native_list_slot_ids.add(id(guarded_slot))
        return projected[0]

    def native_selector_values(
        owner: object, guard: GuardID,
        structural_path: tuple[str | int, ...],
        arm_path: tuple[SourceArmPathEntry, ...],
        selected: GuardedNativeTypeSelectorSlot | None = None,
    ) -> dict[str, SourceTypeSelectorSyntax]:
        matches = ((selected,) if selected is not None else tuple(
            native_selector_slots_by_owner.get(id(owner), ())))
        if not matches:
            return {}
        expected_fields = {
            ("Declaration", "kind_selector"): SourceTypeSelectorKind.TYPE_KIND,
            ("Declaration", "length_selector"): SourceTypeSelectorKind.CHARACTER_LENGTH,
            ("TypeMember", "kind_selector"): SourceTypeSelectorKind.TYPE_KIND,
            ("TypeMember", "length_selector"): SourceTypeSelectorKind.CHARACTER_LENGTH,
            ("VariableInfo", "length_selector"):
                SourceTypeSelectorKind.CHARACTER_LENGTH,
            ("Allocate", "length_selector"):
                SourceTypeSelectorKind.CHARACTER_LENGTH,
            ("Function", "return_kind_selector"): SourceTypeSelectorKind.TYPE_KIND,
            ("Function", "return_length_selector"): SourceTypeSelectorKind.CHARACTER_LENGTH,
            ("InterfaceBlock", "proc_return_kind_selector"):
                SourceTypeSelectorKind.TYPE_KIND,
        }
        results: dict[str, SourceTypeSelectorSyntax] = {}
        for guarded_slot in matches:
            slot = guarded_slot.slot
            field_key = slot.field_key
            expected_selector = expected_fields.get((type(owner).__name__, field_key or ""))
            if field_key is None or expected_selector is None:
                raise ValueError("native type selector slot has an unregistered owner field")
            if field_key in results:
                raise ValueError("AST selector owner has duplicate native selector fields")
            if id(guarded_slot) in consumed_native_selector_slot_ids:
                raise ValueError("native type selector slot was consumed more than once")
            if canonical_arm_path(guarded_slot.outer_arm_path) != arm_path:
                raise ValueError("native type selector slot has a different inherited arm path")
            if (not same_guard(guarded_slot.outer_guard, guard)
                    or not same_guard(slot.active_guard, guard)):
                raise ValueError("native type selector guard differs from its AST owner")
            if slot.activation.source_id != dag.source_id:
                raise ValueError(
                    "native type selector activation belongs to a different SourceID")
            if slot.native_result.selector.value != expected_selector.value:
                raise ValueError("native type selector production differs from its owner field")
            for path in slot.source_paths:
                for entry in path:
                    if not source_arm_path_is_owned(entry):
                        raise ValueError(
                            "native type selector contains a foreign source arm path")
            projected, selector_nodes = _native_syntax_values(
                (slot.native_result,), dag, guarded_slot.outer_guard, proof_arena,
                root_paths=((*structural_path, field_key),), dag_index=dag_index)
            for selector_node in selector_nodes:
                existing = nodes.get(selector_node.node_id)
                if existing is not None and existing != selector_node:
                    raise ValueError("native selector repeats a SourceNode identity")
                nodes[selector_node.node_id] = selector_node
            exact_slices = _selector_slice_parts(
                slot.native_result.syntax, dag, original_ids, dag_index=dag_index)
            if not exact_slices:
                raise ValueError("native type selector has no exact source token slices")
            mapped = projected[0]
            if not isinstance(mapped, SourceMappingValue):
                raise TypeError("native selector result must project to a typed mapping")
            selector_syntax_value = next((entry.value for entry in mapped.entries
                                          if entry.key == "syntax"), None)
            expression = next((entry.value for entry in mapped.entries
                               if entry.key == "expression"), None)
            if selector_syntax_value is None or expression is None:
                raise ValueError(
                    "native selector result omitted syntax or expression source")
            results[field_key] = SourceTypeSelectorSyntax(
                SourceTypeSelectorKind(slot.native_result.selector.value),
                exact_slices, selector_syntax_value, expression,
                guarded_slot.outer_guard)
            consumed_native_selector_slots.append(guarded_slot)
            consumed_native_selector_slot_ids.add(id(guarded_slot))
        return results

    def native_selector_value(
        owner: object, guard: GuardID,
        structural_path: tuple[str | int, ...],
        arm_path: tuple[SourceArmPathEntry, ...],
        selected: GuardedNativeTypeSelectorSlot | None = None,
    ) -> SourceTypeSelectorSyntax | None:
        if selected is not None:
            owner_values = native_selector_values(
                owner, guard, structural_path, arm_path, selected)
            return owner_values.get(selected.slot.field_key or "")
        values = native_selector_values(owner, guard, structural_path, arm_path)
        if len(values) > 1:
            raise ValueError("InterfaceBlock has multiple selector slots without site anchors")
        return next(iter(values.values()), None)

    def interface_selector_sites(
        owner: object, guard: GuardID,
        structural_path: tuple[str | int, ...],
        arm_path: tuple[SourceArmPathEntry, ...],
    ) -> tuple[tuple[GuardedNativeTypeSelectorSlot, SourceTypeSelectorSiteSyntax], ...]:
        matches = tuple(native_selector_slots_by_owner.get(id(owner), ()))
        sites: list[tuple[GuardedNativeTypeSelectorSlot,
                          SourceTypeSelectorSiteSyntax]] = []
        for site_index, guarded_slot in enumerate(matches):
            if guarded_slot.slot.field_key != "proc_return_kind_selector":
                raise ValueError("InterfaceBlock has an unregistered selector slot")
            if guarded_slot.slot.site_anchor is None:
                raise ValueError("interface selector lacks its exact procedure-name token anchor")
            selector = native_selector_value(
                owner, guard,
                (*structural_path, "proc_return_kind_selectors", site_index),
                arm_path, selected=guarded_slot)
            if selector is None:
                raise ValueError("interface selector slot was not converted")
            anchor_token = guarded_slot.slot.site_anchor.token
            anchor = SourceNameSyntax(
                anchor_token.value,
                _selector_slice_parts(
                    guarded_slot.slot.site_anchor, dag, original_ids, dag_index=dag_index))
            if any(existing.site_anchor.source_slices == anchor.source_slices
                   for _existing_slot, existing in sites):
                raise ValueError("InterfaceBlock repeats an exact selector site anchor")
            sites.append((guarded_slot, SourceTypeSelectorSiteSyntax(anchor, selector)))
        return tuple(sites)

    def resolve_origin(value: object, inherited: OriginID | None) -> OriginID:
        nonlocal token_cursor
        if isinstance(value, Mapping):
            line = value.get("line", 0)
            col = value.get("col", 0)
            syntax_name = str(value.get("__type__", ""))
        else:
            line = getattr(value, "line", 0)
            col = getattr(value, "col", 0)
            syntax_name = type(value).__name__
        if isinstance(value, Mapping) and syntax_name == "Equivalence" and token_origins:
            keyword_matches = [
                index for index in token_indices_by_line.get(line, ())
                if index >= token_cursor
                and source_tokens[index].spelling.casefold() == "equivalence"
            ]
            if keyword_matches:
                token_cursor = keyword_matches[0]
                return token_origins[token_cursor]
        if not line and token_origins:
            # Several expression nodes intentionally have no parser source
            # coordinates. Resolve their first token in the already ordered
            # expansion stream; never fall back to a path/line match for
            # repeated INCLUDE occurrences.
            if isinstance(value, Mapping):
                text = value.get("name") or value.get("raw") or value.get("value")
            else:
                text = (getattr(value, "name", None)
                        or getattr(value, "raw", None)
                        or getattr(value, "value", None))
            if isinstance(text, str) and text:
                needle = text.strip().casefold()
                if (inherited is not None
                        and not isinstance(value, (TypeMember, TypeBoundProcedure))):
                    inherited_indices = token_indices_by_origin.get(inherited, ())
                    if inherited_indices:
                        before = [
                            index for index in inherited_indices
                            if index <= token_cursor
                        ]
                        anchor = before[-1] if before else inherited_indices[0]
                        stmt_start = anchor
                        while (stmt_start > 0
                               and "\n" not in source_tokens[stmt_start - 1].spelling):
                            stmt_start -= 1
                        stmt_end = anchor + 1
                        while (stmt_end < len(source_tokens)
                               and "\n" not in source_tokens[stmt_end].spelling):
                            stmt_end += 1
                        forward_start = max(token_cursor, stmt_start)
                        forward_matches = [
                            index for index in range(forward_start, stmt_end)
                            if source_tokens[index].spelling.strip().casefold() == needle
                        ]
                        if forward_matches:
                            token_cursor = forward_matches[0]
                            return token_origins[token_cursor]
                        backward_end = min(token_cursor, stmt_end)
                        backward_matches = [
                            index for index in range(stmt_start, backward_end)
                            if source_tokens[index].spelling.strip().casefold() == needle
                        ]
                        if backward_matches:
                            return token_origins[backward_matches[-1]]
                    return inherited
                token_matches = [
                    index for index in range(token_cursor, len(source_tokens))
                    if source_tokens[index].spelling.strip().casefold() == needle
                ]
                if token_matches:
                    token_cursor = token_matches[0]
                    return token_origins[token_cursor]
        same_line = (
            origins_by_line.get(line) if token_origins else all_origins_by_line.get(line)
        ) if line else None
        if same_line:
            candidates = list(same_line)
            if syntax_name in _UNIT_CLASSES:
                is_entry = bool(
                    value.get("is_entry", False)
                    if isinstance(value, Mapping)
                    else getattr(value, "is_entry", False)
                )
                unit_name_raw = (
                    value.get("name", "")
                    if isinstance(value, Mapping)
                    else getattr(value, "name", "")
                )
                unit_name = unit_name_raw.strip().casefold() if isinstance(unit_name_raw, str) else ""
                keyword = "entry" if (syntax_name == "Subroutine" and is_entry) else {
                    "Program": "program", "Subroutine": "subroutine",
                    "Function": "function", "BlockData": "block",
                    "Module": "module", "Submodule": "submodule",
                }[syntax_name]

                def _is_unit_header_token(index: int) -> bool:
                    token = source_tokens[index]
                    if token.origin.source_span.start_line != line:
                        return False
                    folded = token.spelling.casefold()
                    if folded == keyword or (syntax_name == "BlockData" and folded == "blockdata"):
                        return True
                    if (syntax_name in {"Subroutine", "Function"}
                            and folded == "procedure"):
                        cursor = index - 1
                        while cursor >= 0:
                            prev = source_tokens[cursor]
                            if "\n" in prev.spelling or prev.spelling.strip() == ";":
                                break
                            if prev.spelling.strip():
                                return prev.spelling.casefold() == "module"
                            cursor -= 1
                    return False

                def _narrow_unit_header_matches(matches: list[int]) -> list[int]:
                    if len(matches) <= 1:
                        return matches
                    narrowed = matches
                    if unit_name:
                        by_name: list[int] = []
                        for idx in narrowed:
                            pos = idx + 1
                            while pos < len(source_tokens):
                                nxt = source_tokens[pos]
                                if nxt.origin.source_span.start_line != line or "\n" in nxt.spelling or nxt.spelling.strip() == ";":
                                    break
                                if nxt.spelling.strip():
                                    if nxt.spelling.casefold() == unit_name:
                                        by_name.append(idx)
                                    break
                                pos += 1
                        if by_name:
                            narrowed = by_name
                    if len(narrowed) > 1 and inherited is None:
                        root_only = [
                            idx for idx in narrowed
                            if source_tokens[idx].origin.expansion_id.caller is None
                        ]
                        if root_only:
                            narrowed = root_only
                    if len(narrowed) > 1 and col:
                        by_col = [
                            idx for idx in narrowed
                            if source_tokens[idx].origin.source_span.start_column == col
                        ]
                        if by_col:
                            narrowed = by_col
                    return narrowed

                line_indices = token_indices_by_line.get(line, ())
                token_matches = _narrow_unit_header_matches([
                    index for index in line_indices
                    if index >= token_cursor and _is_unit_header_token(index)
                ])
                if token_matches:
                    token_cursor = token_matches[0]
                    return source_tokens[token_cursor].origin
                fallback_matches = _narrow_unit_header_matches([
                    index for index in line_indices
                    if _is_unit_header_token(index)
                    and (inherited is None
                         or (source_tokens[index].origin.file_id == inherited.file_id
                             and source_tokens[index].origin.expansion_id
                             == inherited.expansion_id))
                ])
                if fallback_matches:
                    fallback_origins = {
                        source_tokens[index].origin for index in fallback_matches
                    }
                    if len(fallback_origins) == 1:
                        return source_tokens[fallback_matches[0]].origin
            if col:
                exact = [origin for origin in candidates
                         if origin.source_span.start_column == col]
                if exact:
                    candidates = exact
                else:
                    candidates.sort(key=lambda origin: abs(origin.source_span.start_column - col))
            if candidates and token_origins:
                candidate_set = set(candidates)
                # AST positions are mapped through the ordered, expanded
                # source-token stream. Parser AST source_file stores the
                # parser input path, so include expansion identity comes
                # from token order, not a path/line/column reverse lookup.
                token_matches = [
                    index for index in token_indices_by_line.get(line, ())
                    if index >= token_cursor
                    and token_origins[index] in candidate_set
                    and (col != 0 or not source_tokens[index].spelling.isspace())
                ]
                if token_matches:
                    token_cursor = token_matches[0]
                    return token_origins[token_cursor]
                fallback_matches = [
                    index for index in token_indices_by_line.get(line, ())
                    if token_origins[index] in candidate_set
                    and (col != 0 or not source_tokens[index].spelling.isspace())
                    and (inherited is None
                         or (token_origins[index].file_id == inherited.file_id
                             and token_origins[index].expansion_id
                             == inherited.expansion_id))
                ]
                if len(fallback_matches) == 1:
                    return token_origins[fallback_matches[0]]
            return candidates[0]
        if inherited is not None:
            return inherited
        if token_origins:
            return token_origins[0]
        if all_origins:
            return all_origins[0]
        raise ValueError("parser syntax node has no source origin")

    def node_for(value: object, guard: GuardID,
                 structural_path: tuple[str | int, ...],
                 inherited: OriginID | None,
                 arm_path: tuple[SourceArmPathEntry, ...] = ()) -> SourceChild:
        nonlocal token_cursor
        is_syntax_object = (
            isinstance(value, ASTNode)
            or (type(value) is dict or isinstance(value, Mapping)) and "__type__" in value)
        if is_syntax_object:
            for prior_guard, prior_arm_path, prior_node_id in ast_object_nodes.get(
                    id(value), ()):
                if same_guard(prior_guard, guard) and prior_arm_path == arm_path:
                    return SourceChild(prior_node_id)
        syntax_class = _syntax_class(value)
        origin = resolve_origin(value, inherited)
        node_id = NodeID(origin, ("ast", syntax_class.value, *structural_path))
        if node_id in nodes:
            if is_syntax_object:
                ast_object_nodes.setdefault(id(value), []).append(
                    (guard, arm_path, node_id))
            return SourceChild(node_id)
        if is_syntax_object:
            ast_object_nodes.setdefault(id(value), []).append(
                (guard, arm_path, node_id))
        raw_fields = _syntax_fields(value, syntax_class)
        # Install a placeholder only after recursively visiting children; the
        # source syntax is a tree, and repeated references get distinct paths.
        source_fields: list[SourceField] = []
        raw_by_name = dict(raw_fields)
        lightweight_literal = (
            (type(value) is dict or isinstance(value, Mapping))
            and syntax_class is SourceSyntaxClass.LITERAL
            and set(raw_by_name) == {"value", "lit_type"})
        if lightweight_literal:
            token_index = next((index for index, token_origin in enumerate(token_origins)
                                if token_origin == origin), None)
            if token_index is None:
                raise ValueError("lightweight literal has no exact source-token origin")
            literal_token = source_tokens[token_index]
            if literal_token.spelling != str(raw_by_name["value"]):
                raise ValueError("lightweight literal value differs from its source token")
            token_cursor = token_index + 1
            if token_index + 1 < len(source_tokens):
                following = source_tokens[token_index + 1]
                same_expansion = (
                    following.origin.file_id == origin.file_id
                    and following.origin.expansion_id == origin.expansion_id)
                if same_expansion and following.spelling.startswith("_"):
                    raise ValueError(
                        "lightweight literal dropped a written KIND suffix")
        selector_syntaxes = (native_selector_values(
            value, guard, structural_path, arm_path)
            if syntax_class in (SourceSyntaxClass.DECLARATION,
                                SourceSyntaxClass.FUNCTION,
                                SourceSyntaxClass.VARIABLEINFO,
                                SourceSyntaxClass.ALLOCATE)
            or syntax_class is SourceSyntaxClass.TYPEMEMBER
            else {})
        interface_selectors = (interface_selector_sites(
            value, guard, structural_path, arm_path)
            if syntax_class is SourceSyntaxClass.INTERFACEBLOCK else ())
        native_lists: dict[str, SourceSequenceValue] = {}
        native_owned_fields = native_owned_fields_by_owner.get(id(value), ())
        for list_slot in native_list_slots_by_owner.get(id(value), ()):
            field_key = list_slot.slot.field_key
            if field_key != "indices":
                raise ValueError("native expression-list slot has an unregistered owner field")
            raw_list = raw_by_name.get(field_key)
            if raw_list is None:
                raise ValueError("native expression-list field is absent from its exact AST owner")
            mapped_list = native_expression_list_value(
                value, raw_list, guard, (*structural_path, field_key),
                arm_path, field_key)
            if mapped_list is None:
                raise ValueError("native expression-list slot was not consumed")
            native_lists[field_key] = mapped_list
        if syntax_class is SourceSyntaxClass.SUBROUTINE:
            skip: frozenset[str] = frozenset({"body", "contains", "alternate_returns"})
        elif syntax_class.value in _UNIT_SYNTAX_CLASSES:
            skip = frozenset({"body", "contains"})
        elif syntax_class in (SourceSyntaxClass.CALL, SourceSyntaxClass.FUNCTIONCALL):
            skip = frozenset({"args", "keyword_args", "paren_args", "by_val_args"})
        else:
            skip = frozenset()
        compat_len_key = (
            "return_length_selector"
            if syntax_class is SourceSyntaxClass.FUNCTION
            else "length_selector"
        )
        for field_name, field_value in raw_fields:
            if field_name in native_lists:
                source_fields.append(SourceField(
                    (field_name,), _field_name(field_name),
                    (native_lists[field_name],)))
                continue
            if field_name == "fortran_type":
                # FortranType is a parser-derived compatibility view, not
                # source grammar. Its dimensions alias the declaration's
                # VariableInfo/Declaration bounds, whose native slots already
                # own those exact source expressions. Keep the registered AST
                # field explicit without projecting the derived duplicate.
                source_fields.append(intern_source_field(
                    (field_name,), _field_name(field_name), (_NO_SOURCE_VALUE,)))
                continue
            if field_name in skip:
                if field_name == "body" and syntax_class.value in _UNIT_SYNTAX_CLASSES:
                    body = unit_body_syntax(raw_by_name.get("body", ()),
                                            raw_by_name.get("contains", ()), guard,
                                            (*structural_path, "body"), origin,
                                            arm_path)
                    source_fields.append(SourceField(("body",),
                        SourceFieldName.UNIT_BODY, (body,)))
                elif field_name == "args" and syntax_class in (
                        SourceSyntaxClass.CALL, SourceSyntaxClass.FUNCTIONCALL):
                    actual_items = call_actuals(
                        raw_by_name, syntax_class, guard,
                        (*structural_path, "actuals"), origin, arm_path)
                    source_fields.append(SourceField(("actuals",),
                        SourceFieldName.ACTUALS, (actual_items,)))
                continue
            selector_field: str | None = None
            if selector_syntaxes:
                if field_name == "kind_expr":
                    selector_field = "kind_selector"
                elif field_name == "return_kind":
                    selector_field = "return_kind_selector"
                elif field_name == "length_expr" or field_name == "char_len":
                    selector_field = compat_len_key
            if selector_field is not None and selector_field in selector_syntaxes:
                # The legacy semantic expression may contain a transient
                # SyntaxChoice. Its exact source authority is the typed native
                # selector record appended below.
                source_fields.append(intern_source_field(
                    (field_name,), _field_name(field_name), (_NO_SOURCE_VALUE,)))
                continue
            item: SourceSyntaxValue
            if (field_name == "params" and syntax_class in (
                    SourceSyntaxClass.SUBROUTINE, SourceSyntaxClass.FUNCTION)):
                item = source_dummy_params(
                    value, field_value, syntax_class, guard,
                    (*structural_path, field_name), origin, arm_path)
            elif field_name in native_owned_fields:
                item = native_owned_expression_value(
                    value, field_name, field_value, guard,
                    (*structural_path, field_name), arm_path)
            else:
                item = syntax_value(field_value, guard,
                                    (*structural_path, field_name), origin,
                                    arm_path)
            items = item.items if isinstance(item, SourceSequenceValue) else (item,)
            source_fields.append(intern_source_field((field_name,), _field_name(field_name), items))
        if lightweight_literal:
            source_fields.append(SourceField(
                ("kind_syntax",), SourceFieldName.TOKENS,
                (SourceLiteralKindSyntax(
                    SourceLiteralKindSite.NONE, SourceLiteralKindForm.NONE, "", (),
                    NoSourceValue(), guard),)))
        if selector_syntaxes:
            selector_order: tuple[str, ...] = ("kind_selector", "length_selector")
            if syntax_class is SourceSyntaxClass.FUNCTION:
                selector_order = ("return_kind_selector", "return_length_selector")
            elif syntax_class is SourceSyntaxClass.VARIABLEINFO:
                selector_order = ("length_selector",)
            elif syntax_class is SourceSyntaxClass.ALLOCATE:
                selector_order = ("length_selector",)
            elif syntax_class is SourceSyntaxClass.TYPEMEMBER:
                selector_order = ("kind_selector", "length_selector")
            for selector_field_key in selector_order:
                selector_syntax = selector_syntaxes.get(selector_field_key)
                if selector_syntax is not None:
                    source_fields.append(SourceField(
                        (selector_field_key,), _field_name(selector_field_key),
                        (selector_syntax,)))
        if interface_selectors:
            source_fields.append(SourceField(
                ("proc_return_kind_selectors",),
                SourceFieldName.PROC_RETURN_KIND_SELECTORS,
                (SourceSequenceValue(tuple(site for _slot, site in interface_selectors)),)))
        node = SourceNode(node_id, _node_kind(syntax_class), origin, guard,
                          tuple(source_fields), syntax_class)
        validate_source_node_schema(node)
        nodes[node_id] = node
        if native_expression_list_sources is not None:
            for list_slot in consumed_native_list_slots:
                if list_slot.slot.owner is value:
                    mapped_list = native_lists.get(list_slot.slot.field_key or "")
                    if mapped_list is None:
                        raise ValueError("native expression-list source field was not projected")
                    native_expression_list_sources.append((list_slot, node_id, mapped_list))
        if selector_syntaxes and native_type_selector_sources is not None:
            for slot in consumed_native_selector_slots:
                if slot.slot.owner is value:
                    selector_syntax = selector_syntaxes.get(slot.slot.field_key or "")
                    if selector_syntax is None:
                        raise ValueError("native selector source field was not projected")
                    native_type_selector_sources.append((slot, node_id, selector_syntax))
        if interface_selectors and native_type_selector_sources is not None:
            for slot, site in interface_selectors:
                native_type_selector_sources.append((slot, node_id, site.selector))
        return SourceChild(node_id)

    def syntax_value(
        value: object, guard: GuardID,
        structural_path: tuple[str | int, ...], inherited: OriginID,
        arm_path: tuple[SourceArmPathEntry, ...] = (),
    ) -> SourceSyntaxValue:
        if value is None:
            return _NO_SOURCE_VALUE
        if isinstance(value, (str, int, bool, float)) and id(value) not in native_slots_by_projected:
            return intern_source_scalar_value(value)
        vt = type(value)
        if id(value) in native_slots_by_projected:
            native_value = native_expression_value(
                value, guard, structural_path, arm_path)
            if native_value is not None:
                return native_value
        if vt is SourceFieldValueChoice:
            return cast(SourceFieldValueChoice, value)
        if vt is GuardedSyntaxChoice:
            return item_to_root(cast(GuardedSyntaxChoice, value), guard, structural_path, inherited, arm_path)
        if _is_syntax_node(value):
            return node_for(value, guard, structural_path, inherited, arm_path)
        if vt is list or vt is tuple:
            if not value:
                return _EMPTY_SOURCE_SEQ
            return SourceSequenceValue(tuple([
                syntax_value(item, guard, (*structural_path, index), inherited, arm_path)
                for index, item in enumerate(cast(Any, value))
            ]))
        if isinstance(value, (set, frozenset)):
            ordered_values = sorted(value, key=repr)
            return SourceSequenceValue(tuple(
                syntax_value(item, guard, (*structural_path, index), inherited,
                             arm_path)
                for index, item in enumerate(ordered_values)))
        if isinstance(value, Mapping):
            # Parser-created expression records use the same closed class and
            # declared-field schema as dataclass AST nodes.
            if "__type__" in value:
                return node_for(value, guard, structural_path, inherited,
                                arm_path)
            return SourceMappingValue(tuple(
                SourceMappingEntry(str(key), syntax_value(item, guard,
                    (*structural_path, str(key)), inherited, arm_path))
                for key, item in value.items()))
        if isinstance(value, Enum):
            value = value.value
        if isinstance(value, (str, int, float, bool)):
            return SourceScalarValue(value)
        raise TypeError(f"unregistered AST syntax payload {type(value).__name__}")

    def source_dummy_params(
        unit: object, raw_params: object, syntax_class: SourceSyntaxClass,
        guard: GuardID, path: tuple[str | int, ...], inherited: OriginID,
        arm_path: tuple[SourceArmPathEntry, ...] = (),
    ) -> SourceSequenceValue:
        if not isinstance(raw_params, (list, tuple)):
            raise TypeError("procedure dummy list must be an ordered sequence")
        if not raw_params:
            # There are no parsed dummy slots to associate with header source
            # groups. Do not search into the specification/execution part for
            # a later parenthesis (for example an array declaration).
            return SourceSequenceValue(())
        header_keywords = (
            {"subroutine", "entry", "procedure"}
            if syntax_class is SourceSyntaxClass.SUBROUTINE
            else {"function", "entry", "procedure"})
        header_tokens = {
            (tok.origin, tok.spelling.casefold()): tok
            for _seq, _idx, tok in dag_index.header_locations.get(inherited, ())
            if tok.spelling.casefold() in header_keywords
        }
        if len(header_tokens) != 1:
            raise ValueError("procedure header has no exact SourceToken identity")
        keyword = next(iter(header_tokens.values())).spelling.casefold()
        header_groups = _dummy_header_groups(
            dag.items, inherited, keyword, header_locations=dag_index.header_locations)
        if keyword == "procedure" and not header_groups and raw_params:
            proc_name = getattr(unit, "name", "")
            if isinstance(proc_name, str) and proc_name:
                target_kw = (
                    "subroutine"
                    if syntax_class is SourceSyntaxClass.SUBROUTINE
                    else "function")
                stream = source_tokens
                folded_name = proc_name.casefold()
                for index, candidate in enumerate(stream):
                    if candidate.spelling.casefold() != target_kw:
                        continue
                    next_nonws: SourceToken | None = None
                    for pos in range(index + 1, len(stream)):
                        after = stream[pos]
                        if "\n" in after.spelling or after.spelling.strip() == ";":
                            break
                        if after.spelling.strip():
                            next_nonws = after
                            break
                    if (next_nonws is None
                            or next_nonws.spelling.casefold() != folded_name):
                        continue
                    stmt_prefix: list[SourceToken] = []
                    cursor = index - 1
                    while cursor >= 0:
                        prev = stream[cursor]
                        if "\n" in prev.spelling or prev.spelling.strip() == ";":
                            break
                        if prev.spelling.strip():
                            stmt_prefix.append(prev)
                        cursor -= 1
                    prefix_words = [tok.spelling.casefold()
                                    for tok in reversed(stmt_prefix)]
                    if (prefix_words
                            and prefix_words[0] != "end"
                            and "module" in prefix_words):
                        header_groups = _dummy_header_groups(
                            dag.items, candidate.origin, target_kw,
                            header_locations=dag_index.header_locations)
                        if len(header_groups) == len(raw_params):
                            break
        if len(header_groups) != len(raw_params):
            raise ValueError(
                "procedure dummy slots do not match the source header groups")
        records: list[SourceSyntaxValue] = []
        ordinal_base = 0
        ordinal_terms: list[SourceGuardedOrdinalTerm] = []

        for ordinal, (raw_param, source_group) in enumerate(
                zip(raw_params, header_groups)):
            if isinstance(raw_param, SourceFieldValueChoice):
                candidates = choices.get(raw_param.continuation_key, ())
                source_choice = next((candidate for candidate in candidates
                                      if candidate.source_guard == raw_param.source_guard
                                      and tuple((arm.arm_id, arm.guard)
                                                for arm in candidate.alternatives)
                                      == tuple((arm.arm_id, arm.guard)
                                               for arm in raw_param.alternatives)), None)
                if source_choice is None:
                    raise ValueError(
                        "field-value choice does not match its source-token choice")
                if ordinal_terms:
                    raw_param = _apply_preceding_alt_return_profile(
                        raw_param, ordinal_base, tuple(ordinal_terms),
                        proof_arena)
                count_base, count_terms = _alt_return_count_profile(
                    raw_param, proof_arena)
                ordinal_base += count_base
                ordinal_terms.extend(count_terms)
                records.append(raw_param)
                continue
            if isinstance(raw_param, SourceDummyArgument):
                records.append(raw_param)
                count_base, count_terms = _alt_return_count_profile(
                    raw_param, proof_arena)
                ordinal_base += count_base
                ordinal_terms.extend(count_terms)
                continue
            assert not isinstance(source_group, SourceChoice)
            tokens = tuple(token for token in source_group
                           if token.spelling.strip() not in ("", ","))
            if not tokens:
                raise ValueError("ordinary dummy slot has no source token")
            typed = syntax_value(raw_param, guard,
                                 (*path, ordinal, "value"), tokens[0].origin,
                                 arm_path)
            if not isinstance(typed, SourceMappingValue):
                raise TypeError("ordinary dummy syntax must be a typed mapping")
            fields = list(typed.entries)
            type_value = next((entry.value for entry in fields
                               if entry.key == "type"), None)
            is_alt_return = (isinstance(type_value, SourceScalarValue)
                             and type_value.value == "alt_return")
            if is_alt_return:
                index_value: SourceScalarValue | SourceGuardedOrdinal
                index_value = (
                    SourceGuardedOrdinal(ordinal_base + 1,
                                         tuple(ordinal_terms))
                    if ordinal_terms else
                    SourceScalarValue(ordinal_base + 1))
                if any(entry.key == "index" for entry in fields):
                    fields = [
                        SourceMappingEntry(
                            entry.key,
                            index_value if entry.key == "index" else entry.value)
                        for entry in fields]
                else:
                    # ENTRY's legacy AST payload records only the ``*`` kind;
                    # the source bridge supplies the per-header ordinal.
                    fields.append(SourceMappingEntry("index", index_value))
                ordinal_base += 1
            records.append(SourceDummyArgument(
                NodeID(tokens[0].origin,
                       source_dummy_argument_path(ordinal, guard)),
                SourceMappingValue(tuple(fields)), tokens, guard))
        return SourceSequenceValue(tuple(records))

    def root_child(value: object, guard: GuardID,
                   path: tuple[str | int, ...], inherited: OriginID,
                   arm_path: tuple[SourceArmPathEntry, ...] = ()) -> SourceRootItem:
        if isinstance(value, GuardedSyntaxChoice):
            return item_to_root(value, guard, path, inherited, arm_path)
        child = syntax_value(value, guard, path, inherited, arm_path)
        if not isinstance(child, (SourceChild, SourceChoice)):
            raise TypeError("unit body item must be a syntax node or guarded choice")
        return child

    def body_phase(value: object) -> SourceUnitBodyPhase:
        if isinstance(value, GuardedSyntaxChoice):
            arm_phases = [
                body_phase(child)
                for alternative in value.alternatives
                for child in alternative.items
            ]
            if not arm_phases:
                return SourceUnitBodyPhase.GUARDED
            if len(set(arm_phases)) != 1:
                return SourceUnitBodyPhase.GUARDED
            return arm_phases[0]
        # ASTNode is the parser's representation for simple executable
        # statements (CONTINUE, CYCLE, EXIT, etc.). The shared class mapping
        # is also used by strict codec validation below.
        return _unit_body_phase_for_class_name(_syntax_class(value).value)

    def unit_body_syntax(body: object, contains: object, guard: GuardID,
                         path: tuple[str | int, ...], inherited: OriginID,
                         arm_path: tuple[SourceArmPathEntry, ...] = ()) -> SourceUnitBodySyntax:
        body_values = tuple(body) if isinstance(body, (list, tuple)) else ()
        contained_values = tuple(contains) if isinstance(contains, (list, tuple)) else ()
        spec_items: list[SourceRootItem] = []
        exec_items: list[SourceRootItem] = []
        directive_items: list[SourceRootItem] = []
        contained_items: list[SourceRootItem] = []
        ordered: list[SourceUnitBodyItem] = []
        for index, child_value in enumerate(body_values):
            phase = body_phase(child_value)
            child = root_child(
                child_value, guard, (*path, "body", index), inherited, arm_path)
            if phase is SourceUnitBodyPhase.GUARDED:
                if not isinstance(child_value, GuardedSyntaxChoice):
                    raise ValueError("guarded phase requires a syntax choice")
                if not isinstance(child, SourceChoice):
                    phase = _unit_body_phase_for_root(child, nodes)
                else:
                    alternatives = tuple(
                        SourceUnitBodyAlternativePhase(
                            alternative.guard,
                            tuple(_unit_body_phase_for_root(arm_item, nodes)
                                  for arm_item in alternative.items
                                  if isinstance(arm_item, (SourceChild, SourceChoice))))
                        for alternative in child.alternatives)
                    ordered.append(SourceUnitBodyItem(
                        phase, child, alternatives))
                    continue
            ordered.append(SourceUnitBodyItem(phase, child))
            if phase is SourceUnitBodyPhase.SPECIFICATION:
                spec_items.append(child)
            elif phase is SourceUnitBodyPhase.EXECUTION:
                exec_items.append(child)
            elif phase is SourceUnitBodyPhase.SOURCE_DIRECTIVE:
                directive_items.append(child)
            elif phase is SourceUnitBodyPhase.CONTAINED_UNIT:
                contained_items.append(child)
        for index, child_value in enumerate(contained_values):
            phase = body_phase(child_value)
            if phase is not SourceUnitBodyPhase.CONTAINED_UNIT:
                raise ValueError("unit contains list includes a non-contained unit")
            child = root_child(
                child_value, guard, (*path, "contains", index), inherited,
                arm_path)
            contained_items.append(child)
            ordered.append(SourceUnitBodyItem(phase, child))
        return SourceUnitBodySyntax(tuple(spec_items), tuple(exec_items),
                                    tuple(contained_items), tuple(directive_items),
                                    tuple(ordered))

    def call_actuals(raw_fields: Mapping[str, object], syntax_class: SourceSyntaxClass,
                     guard: GuardID, path: tuple[str | int, ...],
                     inherited: OriginID,
                     arm_path: tuple[SourceArmPathEntry, ...] = (),
                     ) -> SourceSequenceValue:
        args = raw_fields.get("args", ())
        if not isinstance(args, (list, tuple)):
            raise TypeError("parser call args must be an ordered sequence")
        keyword_pairs = raw_fields.get("keyword_args", ())
        if not isinstance(keyword_pairs, (list, tuple)):
            raise TypeError("parser keyword sidecar must be an ordered sequence")
        keyword_by_index: dict[int, str] = {}
        for pair in keyword_pairs:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise TypeError("parser keyword sidecar entry must be a pair")
            keyword_by_index[int(pair[1])] = str(pair[0])
        paren_values = raw_fields.get("paren_args", ())
        by_val_values = raw_fields.get("by_val_args", ())
        if not isinstance(paren_values, (list, tuple)) or not isinstance(by_val_values, (list, tuple)):
            raise TypeError("parser actual syntax sidecars must be ordered sequences")
        paren_indices = set(paren_values)
        by_val_indices = set(by_val_values)
        records: list[SourceSyntaxValue] = []
        for ordinal, expression in enumerate(args):
            expr_value = syntax_value(
                expression, guard, (*path, ordinal, "expression"), inherited,
                arm_path)
            if not isinstance(expr_value, (SourceChild, SourceChoice)):
                raise TypeError("call actual expression must have a SourceNode identity")
            if isinstance(expr_value, SourceChild):
                expression_origin = nodes[expr_value.node_id].origin
            else:
                first_child = next((item for alt in expr_value.alternatives
                                    for item in alt.items if isinstance(item, SourceChild)), None)
                if first_child is None:
                    raise ValueError("guarded actual has no expression source node")
                expression_origin = nodes[first_child.node_id].origin
            if expression_origin == inherited:
                token_index = None
            else:
                origin_indices = token_indices_by_origin.get(expression_origin)
                token_index = origin_indices[0] if origin_indices else None
            prefix = _actual_prefix_tokens(source_tokens, token_index)
            keyword = _actual_keyword(prefix)
            expected_keyword = keyword_by_index.get(ordinal)
            if keyword is None and expected_keyword is not None:
                call_name = raw_fields.get("name")
                if isinstance(call_name, str):
                    keyword = _actual_keyword_from_call(
                        source_tokens, inherited, call_name, ordinal)
            if (expected_keyword is None) != (keyword is None):
                raise ValueError("parser keyword sidecar disagrees with source tokens")
            if expected_keyword is not None and keyword is not None \
                    and keyword.spelling.casefold() != expected_keyword.casefold():
                raise ValueError("parser keyword spelling disagrees with source token")
            actual_id_origin = expression_origin
            actual_value: SourceActualValue
            if ordinal in by_val_indices:
                if not isinstance(expr_value, SourceChild):
                    raise ValueError("guarded %VAL actual is not supported")
                introducer = _percent_val_origin(prefix)
                if introducer is None:
                    raise ValueError("%VAL sidecar has no source-token introducer")
                actual_id_origin = introducer
                actual_value = PercentValueActual(expr_value.node_id, introducer)
            elif isinstance(expr_value, SourceChoice):
                actual_value = GuardedExpressionActual(expr_value)
            else:
                actual_value = ExpressionActual(expr_value.node_id)
            actual_id = NodeID(actual_id_origin,
                               ("source-actual", *path, ordinal))
            records.append(SourceActual(
                actual_id, ordinal, keyword or NoActualKeyword(), actual_value,
                ordinal in paren_indices))
        return SourceSequenceValue(tuple(records))

    def item_to_root(item: GuardedSyntaxItem, guard: GuardID,
                     structural_path: tuple[str | int, ...],
                     inherited: OriginID | None,
                     arm_path: tuple[SourceArmPathEntry, ...] = ()) -> SourceRootItem:
        if isinstance(item, GuardedSyntaxChoice):
            source_choice_candidates = choices.get(item.continuation_key)
            original_candidates = original_choices.get(item.continuation_key, ())
            if source_choice_candidates is None or not original_candidates:
                raise ValueError(f"syntax choice {item.continuation_key!r} has no token-DAG owner")
            matches: list[
                tuple[SourceChoice, dict[int, int], tuple[SourceChoice, ...], ArmID | None]
            ] = []
            syntax_domain = proof_arena.or_(
                *(proof_arena.and_(guard, alternative.guard) for alternative in item.alternatives))
            # A projection whose whole domain is impossible under its inherited
            # guard carries no live semantics: the parser duplicated the
            # enclosing choice's earlier arms into every branch, and this copy
            # belongs to an arm that is dead here. It still projects the one
            # token-DAG choice that owns its continuation key, with every arm
            # guard false and without consuming any live domain slice.
            inert_projection = proof_arena.satisfiable(syntax_domain) is Proof.NO
            if not source_choice_candidates and not inert_projection:
                raise ValueError(f"syntax choice {item.continuation_key!r} has no token-DAG owner")

            def projection_guards_match(left: GuardID, right: GuardID) -> bool:
                relation = proof_arena.equivalent(left, right)
                return (relation is Proof.YES
                        or relation is Proof.UNKNOWN
                        and _symbolically_equivalent_guards(
                            proof_arena, left, right))

            def projection_guard_implies(left: GuardID, right: GuardID) -> bool:
                relation = proof_arena.implies(left, right)
                return (relation is Proof.YES
                        or relation is Proof.UNKNOWN
                        and _symbolically_equivalent_guards(
                            proof_arena, left,
                            proof_arena.and_(left, right)))

            def source_choice_signature(candidate: SourceChoice) -> tuple[object, ...]:
                return tuple((
                    alternative.arm_id,
                    tuple((token.spelling, token.origin)
                          for token in _tokens(alternative.items)),
                ) for alternative in candidate.alternatives)

            candidate_groups: dict[tuple[object, ...], list[SourceChoice]] = {}
            for candidate in (original_candidates if inert_projection
                              else source_choice_candidates):
                if not inert_projection:
                    cand_domain = candidate_domains.get(id(candidate), candidate.source_guard)
                    candidate_guard = proof_arena.and_(guard, candidate.source_guard)
                    if proof_arena.satisfiable(candidate_guard) is Proof.NO:
                        continue
                    if not (
                        projection_guard_implies(cand_domain, guard)
                        or projection_guard_implies(guard, cand_domain)
                    ):
                        continue
                candidate_groups.setdefault(
                    source_choice_signature(candidate), []).append(candidate)

            for group in candidate_groups.values():
                representative = group[0]
                effective_arm_guards = tuple(
                    proof_arena.or_(*(proof_arena.and_(
                        guard, candidate.alternatives[index].guard)
                        for candidate in group))
                    for index in range(len(representative.alternatives)))
                choice_domain = proof_arena.or_(*effective_arm_guards)
                match_arm_guards = effective_arm_guards
                implicit_else_arm_id: ArmID | None = None
                if not inert_projection and not projection_guards_match(
                        choice_domain, syntax_domain):
                    if not (representative.alternatives
                            and isinstance(representative.alternatives[0].arm_id, ArmID)):
                        continue
                    rem_guard = proof_arena.and_(guard, proof_arena.not_(choice_domain))
                    if (proof_arena.satisfiable(rem_guard) is Proof.NO
                            or not projection_guards_match(
                                proof_arena.or_(choice_domain, rem_guard), syntax_domain)):
                        continue
                    match_arm_guards = (*effective_arm_guards, rem_guard)
                    implicit_else_arm_id = ArmID.implicit_else(
                        representative.alternatives[0].arm_id.conditional_origin)

                matched_alternatives: dict[int, int] = {}
                used_source_alternatives: set[int] = set()
                inert_syntax_alternatives: list[int] = []
                match_complete = True
                for syntax_index, syntax_alternative in enumerate(
                        item.alternatives):
                    eff_syntax_guard = proof_arena.and_(guard, syntax_alternative.guard)
                    if proof_arena.satisfiable(eff_syntax_guard) is Proof.NO:
                        # Every arm impossible under the inherited guard has
                        # the same (false) effective guard; defer it so it can
                        # be paired with a dead source arm below.
                        inert_syntax_alternatives.append(syntax_index)
                        continue
                    matching_indices = [
                        index for index, effective_guard in enumerate(
                            match_arm_guards)
                        if projection_guards_match(
                            effective_guard, eff_syntax_guard)
                    ]
                    if len(matching_indices) != 1:
                        match_complete = False
                        break
                    index = matching_indices[0]
                    if index in used_source_alternatives:
                        match_complete = False
                        break
                    used_source_alternatives.add(index)
                    matched_alternatives[index] = syntax_index

                active_indices = {
                    index for index, effective_guard in enumerate(
                        match_arm_guards)
                    if proof_arena.satisfiable(effective_guard) is not Proof.NO
                }
                # A source arm impossible under the inherited guard may still
                # appear as a matching syntax alternative (both effective
                # guards are false). Their effective guards carry no identity,
                # so pair them by the raw arm guard each syntax arm keeps
                # relative to its choice context: that is the arm identity the
                # token-DAG candidate was projected from. The inert union
                # consumes the arms without hiding any live alternative; only
                # the live source arms must all be matched by the syntax
                # projection.
                if match_complete:
                    inert_source_indices = {
                        index for index, effective_guard in enumerate(
                            match_arm_guards)
                        if index not in used_source_alternatives
                        and proof_arena.satisfiable(effective_guard)
                        is Proof.NO
                    }
                    for syntax_index in inert_syntax_alternatives:
                        raw_guard = item.alternatives[syntax_index].guard
                        matching_indices = [
                            index for index in inert_source_indices
                            if projection_guards_match(
                                representative.alternatives[index].guard,
                                raw_guard)
                        ]
                        if len(matching_indices) != 1:
                            match_complete = False
                            break
                        index = matching_indices[0]
                        inert_source_indices.discard(index)
                        used_source_alternatives.add(index)
                        matched_alternatives[index] = syntax_index
                if (not match_complete
                        or len(matched_alternatives) != len(item.alternatives)
                        or not active_indices.issubset(
                            used_source_alternatives)):
                    continue
                matches.append((
                    representative, matched_alternatives,
                    () if inert_projection else tuple(group),
                    implicit_else_arm_id))
            if len(matches) != 1:
                raise ValueError(
                    "guarded syntax choice has no unique exact token-DAG arm match: "
                    f"continuation={item.continuation_key!r}, "
                    f"inherited={guard.expression_key!r}, "
                    f"syntax={[alt.guard.expression_key for alt in item.alternatives]!r}, "
                    f"candidates={len(original_candidates)}")
            source_choice, matched_alternatives, selected_group, implicit_else_arm_id = matches[0]
            selected_ids = {id(candidate) for candidate in selected_group}
            updated_candidates: list[SourceChoice] = []
            for candidate in source_choice_candidates:
                if id(candidate) not in selected_ids:
                    updated_candidates.append(candidate)
                    continue
                remaining_guard = proof_arena.and_(
                    candidate.source_guard, proof_arena.not_(guard)
                )
                if proof_arena.satisfiable(remaining_guard) is not Proof.NO:
                    updated_cand = replace(candidate, source_guard=remaining_guard)
                    if id(candidate) in candidate_domains:
                        candidate_domains[id(updated_cand)] = proof_arena.and_(
                            candidate_domains[id(candidate)], proof_arena.not_(guard))
                    updated_candidates.append(updated_cand)
            source_choice_candidates[:] = updated_candidates
            alternatives: list[SourceAlternative] = []
            for source_index, raw_alternative in enumerate(
                    source_choice.alternatives):
                matched_syntax_idx = matched_alternatives.get(source_index)
                alternative_items: list[SourceRootItem] = []
                if isinstance(raw_alternative.arm_id, ArmID):
                    arm_guard = source_arm_guards.get(raw_alternative.arm_id)
                    if arm_guard is None:
                        raise ValueError(
                            "token-DAG conditional arm has no source event owner")
                else:
                    # Macro-expansion arms are owned by their invocation and
                    # canonical macro binding, not by a conditional event.
                    arm_guard = raw_alternative.guard
                effective_guard = proof_arena.and_(guard, arm_guard)
                if matched_syntax_idx is not None:
                    alternative = item.alternatives[matched_syntax_idx]
                    nested_arm_path = (*arm_path, SourceArmPathEntry(
                        raw_alternative.arm_id, arm_guard))
                    for child_index, child in enumerate(alternative.items):
                        root_child = item_to_root(
                            child, effective_guard,
                            (*structural_path, "choice", matched_syntax_idx,
                             child_index), inherited, nested_arm_path)
                        alternative_items.append(root_child)
                    diagnostic = alternative.diagnostic
                else:
                    # Retain source-event identity for an arm which the parser
                    # proved impossible in this inherited context.
                    diagnostic = raw_alternative.diagnostic
                alternatives.append(SourceAlternative(
                    raw_alternative.arm_id, effective_guard,
                    tuple(alternative_items), diagnostic))
            if implicit_else_arm_id is not None:
                imp_arm_guard = source_arm_guards.get(
                    implicit_else_arm_id,
                    proof_arena.not_(source_choice.source_guard))
                imp_effective_guard = proof_arena.and_(guard, imp_arm_guard)
                imp_syntax_idx = matched_alternatives.get(len(source_choice.alternatives))
                imp_items: list[SourceRootItem] = []
                if imp_syntax_idx is not None:
                    imp_alt = item.alternatives[imp_syntax_idx]
                    imp_arm_path = (*arm_path, SourceArmPathEntry(
                        implicit_else_arm_id, imp_arm_guard))
                    for child_index, child in enumerate(imp_alt.items):
                        imp_items.append(item_to_root(
                            child, imp_effective_guard,
                            (*structural_path, "choice", imp_syntax_idx,
                             child_index), inherited, imp_arm_path))
                    imp_diag: NoSourceDiagnostic | SourceSyntaxDiagnostic = imp_alt.diagnostic
                else:
                    imp_diag = NoSourceDiagnostic()
                alternatives.append(SourceAlternative(
                    implicit_else_arm_id, imp_effective_guard,
                    tuple(imp_items), imp_diag))
            return SourceChoice(tuple(alternatives), item.continuation_key,
                                proof_arena.or_(*(alternative.guard
                                                 for alternative in alternatives)))
        if not is_dataclass(item) and not isinstance(item, ASTNode):
            raise TypeError(f"parser root is not registered syntax: {type(item).__name__}")
        if _syntax_class(item) in _EXPRESSION_SYNTAX_CLASSES:
            # A guarded expression arm (for example one actual argument inside
            # a source choice) is itself an exact native expression slot.
            native_root = native_expression_value(
                item, guard, structural_path, arm_path)
            if isinstance(native_root, (SourceChild, SourceChoice)):
                return native_root
        return node_for(item, guard, structural_path, inherited, arm_path)

    roots_list: list[SourceRootItem] = []
    for index, item in enumerate(syntax.items):
        roots_list.append(item_to_root(
            item, _true_guard(syntax.guard_domain), (index,), None))
        # A top-level AST item consumes source in token order. This advances
        # across repeated include expansions whose physical coordinates repeat.
        if token_origins:
            token_cursor += 1
    if len(consumed_native_slots) != len(native_slots):
        raise ValueError(
            "guarded parser native expression slot is missing from its outer AST carrier")
    if len(consumed_native_selector_slots) != len(native_selector_slots):
        raise ValueError(
            "guarded parser native type selector slot is missing from its Declaration owner")
    if len(consumed_native_list_slots) != len(native_list_slots):
        raise ValueError(
            "guarded parser native expression-list slot is missing from its exact owner field")
    nodes_by_id = {node.node_id: node for node in nodes.values()}
    file_roots: dict[object, list[SourceRootItem]] = {
        source_file.file_id: [] for source_file in bundle.files
    }
    arm_owner = _conditional_arm_owners(bundle.files)
    for root in roots_list:
        owner = _root_item_owner(root, nodes_by_id, arm_owner)
        if owner not in file_roots:
            raise ValueError("top-level syntax root belongs to an unknown SourceFile")
        file_roots[owner].append(root)
    files = tuple(SourceFile(source_file.file_id, source_file.origins,
                             tuple(file_roots[source_file.file_id]),
                             source_file.events, source_file.guard_domain,
                             source_file.source_id, source_file.epoch_ids,
                             source_file.expansion_entries)
                  for source_file in bundle.files)
    program = SourceProgram(
        bundle.source_id, tuple(files), tuple(nodes.values()),
        bundle.macro_epochs, bundle.diagnostics, bundle.guard_domain,
        dag.macro_invocations, dag.normalization)
    object.__setattr__(program, "_macro_candidate_diagnostics", dag.diagnostics)
    validate_source_program(program, syntax.guard_domain, _verified_canonical_dag=dag)
    # Break closure reference cycles across local scratch containers before returning.
    nodes.clear()
    ast_object_nodes.clear()
    native_slots_by_projected.clear()
    native_slots_by_owner_field.clear()
    native_owned_fields_by_owner.clear()
    native_list_slots_by_owner.clear()
    native_list_slots_by_owner_field.clear()
    native_selector_slots_by_owner.clear()
    serialized_slot_ast_cache.clear()
    if serialized_slots_by_type is not None:
        serialized_slots_by_type.clear()
    consumed_native_slots.clear()
    consumed_native_slot_ids.clear()
    native_slot_values.clear()
    consumed_native_selector_slots.clear()
    consumed_native_selector_slot_ids.clear()
    consumed_native_list_slots.clear()
    consumed_native_list_slot_ids.clear()
    origins_by_line.clear()
    all_origins_by_line.clear()
    token_indices_by_origin.clear()
    token_indices_by_line.clear()
    unique_native_slots_by_slot.clear()
    unique_native_list_slots_by_slot.clear()
    source_arm_path_guards.clear()
    source_arm_guards.clear()
    file_roots.clear()
    nodes_by_id.clear()
    roots_list.clear()
    arm_owner.clear()
    return program


def _is_syntax_node(value: object) -> bool:
    return (is_dataclass(value) and value.__class__.__module__ == "alforce.ast_nodes") or (
        (type(value) is dict or isinstance(value, Mapping)) and "__type__" in value)


def _syntax_class(value: object) -> SourceSyntaxClass:
    name = type(value).__name__ if not (type(value) is dict or isinstance(value, Mapping)) else str(value["__type__"])
    try:
        return SourceSyntaxClass(name)
    except ValueError as error:
        raise ValueError(f"AST syntax class {name!r} is absent from SourceProgram registry") from error


def _syntax_fields(value: object, syntax_class: SourceSyntaxClass) -> tuple[tuple[str, object], ...]:
    if ((type(value) is dict or isinstance(value, Mapping))
            and syntax_class in _SOURCE_AST_DICTIONARY_FIELD_REGISTRY):
        expected = _SOURCE_AST_DICTIONARY_FIELD_REGISTRY[syntax_class]
        raw = {key: item for key, item in value.items() if key != "__type__"}
        if (syntax_class is SourceSyntaxClass.LITERAL
                and (not set(expected) <= set(raw)
                     or not set(raw) <= set(expected) | _SOURCE_AST_DICTIONARY_BASE_FIELDS)):
            expected = SOURCE_AST_FIELD_REGISTRY[syntax_class]
        else:
            if "keyword_args" not in raw:
                if syntax_class is SourceSyntaxClass.MEMBERARRAYREF:
                    raw["keyword_args"] = None
            missing = set(expected) - set(raw)
            extra = set(raw) - set(expected) - _SOURCE_AST_DICTIONARY_BASE_FIELDS
            if missing or extra:
                raise ValueError(
                    f"AST dictionary {syntax_class.value} fields differ from registry: "
                    f"missing={sorted(missing)}, extra={sorted(extra)}")
            return tuple((name, raw[name]) for name in expected)
    expected = SOURCE_AST_FIELD_REGISTRY[syntax_class]
    dynamic = SOURCE_AST_DYNAMIC_FIELD_REGISTRY.get(syntax_class, ())
    if type(value) is dict or isinstance(value, Mapping):
        raw = {key: item for key, item in value.items() if key != "__type__"}
        dynamic_actual = set(raw) - set(expected)
        allowed = set(dynamic)
        if syntax_class is SourceSyntaxClass.IOSTATEMENT:
            dynamic_values = {key: raw[key] for key in dynamic_actual}
            raw = {key: item for key, item in raw.items() if key in expected}
            raw["dynamic_specifiers"] = dynamic_values
            dynamic_actual = {"dynamic_specifiers"} if dynamic_values else set()
        if not dynamic_actual <= allowed or set(raw) - set(expected) - allowed:
            raise ValueError(
                f"AST dictionary {syntax_class.value} fields differ from registry: "
                f"extra={sorted(dynamic_actual - allowed)}")
        if set(raw) - set(expected) - allowed or not set(expected) <= set(raw):
            raise ValueError(
                f"AST dictionary {syntax_class.value} fields differ from registry: "
                f"missing={sorted(set(expected) - set(raw))}, extra={sorted(set(raw) - set(expected) - allowed)}")
        if syntax_class is SourceSyntaxClass.ASTNODE and "loop_name" not in raw:
            raw["loop_name"] = None
        if syntax_class is SourceSyntaxClass.IOSTATEMENT and "dynamic_specifiers" not in raw:
            raw["dynamic_specifiers"] = {}
        return tuple((name, raw[name]) for name in (*expected, *dynamic))
    declared_actual = tuple(field.name for field in fields(cast(Any, value)))
    if declared_actual != expected:
        raise ValueError(f"AST dataclass {syntax_class.value} fields differ from SourceProgram registry")
    extras = set(vars(value)) - set(expected)
    if syntax_class is SourceSyntaxClass.ASTNODE:
        # PAUSE is represented by the generic ASTNode class. Its parser adds
        # ``__type__ = "PAUSE"`` for legacy AST serialization, although the
        # declared ``node_type`` already carries that syntax identity. Validate
        # the duplicate discriminator, then keep only the source-bearing field.
        serialized_type = vars(value).get("__type__")
        node_type = getattr(value, "node_type", None)
        if (serialized_type is not None
                and serialized_type != getattr(node_type, "name", None)):
            raise ValueError(
                "ASTNode serialization type marker disagrees with node_type")
        unexpected = extras - {"loop_name", "__type__"}
        dynamic_values = {"loop_name": getattr(value, "loop_name", None)}
    elif syntax_class is SourceSyntaxClass.IOSTATEMENT:
        unexpected = set()
        dynamic_values = {"dynamic_specifiers": {key: vars(value)[key] for key in extras}}
    else:
        allowed_dynamic = SOURCE_AST_DYNAMIC_FIELD_REGISTRY.get(syntax_class, ())
        unexpected = extras - set(allowed_dynamic)
        dynamic_values = {
            name: vars(value)[name]
            for name in allowed_dynamic if name in extras
        }
    if unexpected:
        raise ValueError(
            f"AST dataclass {syntax_class.value} has unregistered dynamic fields: "
            f"{sorted(unexpected)}")
    return (*tuple((name, getattr(value, name)) for name in expected),
            *tuple(dynamic_values.items()))


def _dummy_header_groups(
    items: tuple[object, ...], header_origin: OriginID, keyword: str,
    *,
    header_locations: Mapping[OriginID, list[tuple[tuple[object, ...], int, SourceToken]]] | None = None,
) -> tuple[tuple[SourceToken, ...] | SourceChoice, ...]:
    """Return source-ordered ordinary slots and guarded field slots.

    Header lookup uses the exact OriginID, descending source choices as
    needed; it never joins repeated include occurrences by physical location.
    A conditional dummy group remains one item in the returned sequence.
    """
    found: tuple[tuple[object, ...], int] | None = None
    if header_locations is not None:
        for seq, idx, tok in header_locations.get(header_origin, ()):
            if tok.spelling.casefold() == keyword:
                found = (seq, idx)
                break
    else:
        hdr_stack: list[tuple[object, ...]] = [items]
        while hdr_stack and found is None:
            sequence = hdr_stack.pop()
            for index, item in enumerate(sequence):
                if (isinstance(item, SourceToken)
                        and item.origin == header_origin
                        and item.spelling.casefold() == keyword):
                    found = (sequence, index)
                    break
                if isinstance(item, SourceChoice):
                    for alternative in reversed(item.alternatives):
                        hdr_stack.append(alternative.items)
    if found is None:
        raise ValueError("procedure header has no exact SourceToken identity")
    sequence, header_index = found
    open_index = None
    for index in range(header_index + 1, len(sequence)):
        candidate = sequence[index]
        if isinstance(candidate, SourceToken):
            if "\n" in candidate.spelling or candidate.spelling.strip() == ";":
                break
            if candidate.spelling == "(":
                open_index = index
                break
    if open_index is None:
        return ()

    groups: list[tuple[SourceToken, ...] | SourceChoice] = []
    current: list[SourceToken] = []
    depth = 1

    def finish_group() -> None:
        nonlocal current
        if any(token.spelling.strip() not in ("", ",") for token in current):
            groups.append(tuple(current))
        current = []

    for item in sequence[open_index + 1:]:
        if isinstance(item, SourceChoice):
            finish_group()
            groups.append(item)
            continue
        if not isinstance(item, SourceToken):
            raise ValueError("procedure header contains an untyped source item")
        if item.spelling == "(":
            depth += 1
            current.append(item)
        elif item.spelling == ")":
            depth -= 1
            if depth == 0:
                finish_group()
                return tuple(groups)
            current.append(item)
        elif item.spelling == "," and depth == 1:
            finish_group()
        else:
            current.append(item)
    raise ValueError("procedure dummy-list source has no matching close parenthesis")


def _tokens(items: tuple[object, ...]) -> Iterable[SourceToken]:
    for item in items:
        if isinstance(item, SourceToken):
            yield item
        elif isinstance(item, SourceChoice):
            for alternative in item.alternatives:
                yield from _tokens(alternative.items)


def _actual_prefix_tokens(tokens: tuple[SourceToken, ...],
                          expression_index: int | None) -> tuple[SourceToken, ...]:
    if expression_index is None:
        return ()
    depth = 0
    start = expression_index
    for index in range(expression_index - 1, -1, -1):
        spelling = tokens[index].spelling.strip()
        if spelling in (")", "]"):
            depth += 1
        elif spelling in ("(", "["):
            if depth:
                depth -= 1
            else:
                previous = index - 1
                while previous >= 0 and not tokens[previous].spelling.strip():
                    previous -= 1
                previous_spelling = (tokens[previous].spelling.strip()
                                     if previous >= 0 else "")
                if previous_spelling in ("=", ",", "(") \
                        or previous_spelling.casefold() == "val":
                    start = index
                    continue
                start = index + 1
                break
        elif spelling == "," and depth == 0:
            start = index + 1
            break
        start = index
    return tokens[start:expression_index]


def _actual_keyword(prefix: tuple[SourceToken, ...]) -> ActualKeywordToken | None:
    significant = [(index, token) for index, token in enumerate(prefix)
                   if token.spelling.strip()]
    if (len(significant) >= 3
            and significant[-1][1].spelling.strip() == "("
            and significant[-2][1].spelling.strip().casefold() == "val"
            and significant[-3][1].spelling.strip() == "%"):
        significant = significant[:-3]
    elif (len(significant) >= 2
          and significant[-1][1].spelling.strip() == "("
          and significant[-2][1].spelling.strip().casefold() == "%val"):
        significant = significant[:-2]
    while significant and significant[-1][1].spelling.strip() == "(":
        significant.pop()
    # The exact enclosing call's argument list is checked by the caller when
    # this prefix does not end at the keyword separator.
    if not significant or significant[-1][1].spelling.strip() != "=":
        return None
    name = significant[-2][1] if len(significant) >= 2 else None
    if name is None:
        return None
    spelling = name.spelling.strip()
    if not spelling or not (spelling[0].isalpha() or spelling[0] == "_"):
        return None
    if not all(char.isalnum() or char == "_" for char in spelling):
        return None
    return ActualKeywordToken(spelling, name.origin)


def _call_designator_index(
    tokens: tuple[SourceToken, ...], call_index: int,
) -> int | None:
    """Return the final identifier token index of a CALL procedure designator."""
    cursor = call_index + 1
    last_ident: int | None = None
    while cursor < len(tokens):
        while cursor < len(tokens) and not tokens[cursor].spelling.strip():
            if "\n" in tokens[cursor].spelling:
                return last_ident
            cursor += 1
        if cursor >= len(tokens):
            return last_ident
        spelling = tokens[cursor].spelling.strip()
        if "\n" in spelling or spelling == ";":
            return last_ident
        last_ident = cursor
        cursor += 1
        while cursor < len(tokens) and not tokens[cursor].spelling.strip():
            if "\n" in tokens[cursor].spelling:
                return last_ident
            cursor += 1
        if cursor >= len(tokens):
            return last_ident
        sep = tokens[cursor].spelling.strip()
        if sep == "%":
            cursor += 1
            continue
        if sep == "(":
            depth = 0
            while cursor < len(tokens):
                text = tokens[cursor].spelling
                if "\n" in text:
                    return last_ident
                for ch in text:
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                        if depth == 0:
                            break
                cursor += 1
                if depth == 0:
                    break
            while cursor < len(tokens) and not tokens[cursor].spelling.strip():
                if "\n" in tokens[cursor].spelling:
                    return last_ident
                cursor += 1
            if cursor < len(tokens) and tokens[cursor].spelling.strip() == "%":
                cursor += 1
                continue
            return last_ident
        return last_ident
    return last_ident


def _actual_keyword_from_call(
        tokens: tuple[SourceToken, ...], call_origin: OriginID,
        call_name: str, ordinal: int) -> ActualKeywordToken | None:
    """Read one keyword from its exact call's top-level actual-argument list.

    Some parser projections anchor a nested actual expression at its enclosing
    function designator (notably an array constructor in ``RESHAPE``). In that
    case the expression-origin prefix has no argument boundary. The enclosing
    call's exact designator origin still identifies the source argument list.
    """
    starts = [index for index, token in enumerate(tokens)
              if token.origin == call_origin
              and token.spelling.strip().casefold() == call_name.casefold()]
    if not starts:
        # CALL statement SourceNodes are anchored at the CALL keyword rather
        # than the procedure designator. Resolve the designator immediately
        # following that exact origin.
        call_keywords = [index for index, token in enumerate(tokens)
                         if token.origin == call_origin
                         and token.spelling.strip().casefold() == "call"]
        for index in call_keywords:
            designator = _call_designator_index(tokens, index)
            if designator is None:
                continue
            if "%" in call_name:
                parts = [part.strip().casefold() for part in call_name.split("%")]
                pos = designator
                matched_end: int | None = None
                for p_idx, part in enumerate(parts):
                    while pos < len(tokens) and not tokens[pos].spelling.strip():
                        pos += 1
                    if pos >= len(tokens) or tokens[pos].spelling.strip().casefold() != part:
                        matched_end = None
                        break
                    matched_end = pos
                    pos += 1
                    if p_idx + 1 < len(parts):
                        while pos < len(tokens) and not tokens[pos].spelling.strip():
                            pos += 1
                        if pos >= len(tokens) or tokens[pos].spelling.strip() != "%":
                            matched_end = None
                            break
                        pos += 1
                if matched_end is not None:
                    starts.append(matched_end)
            elif tokens[designator].spelling.strip().casefold() == call_name.casefold():
                starts.append(designator)
    if len(starts) != 1:
        return None
    opening = next((index for index in range(starts[0] + 1, len(tokens))
                    if tokens[index].spelling.strip()), None)
    if opening is None or tokens[opening].spelling.strip() != "(":
        return None

    segments: list[list[SourceToken]] = []
    current: list[SourceToken] = []
    paren_depth = 1
    bracket_depth = 0
    for token in tokens[opening + 1:]:
        spelling = token.spelling.strip()
        if spelling == "(":
            paren_depth += 1
        elif spelling == ")":
            paren_depth -= 1
            if paren_depth == 0:
                segments.append(current)
                break
        elif spelling == "[":
            bracket_depth += 1
        elif spelling == "]":
            bracket_depth -= 1
        if spelling == "," and paren_depth == 1 and bracket_depth == 0:
            segments.append(current)
            current = []
        else:
            current.append(token)
    if ordinal >= len(segments):
        return None
    significant = [token for token in segments[ordinal]
                   if token.spelling.strip()]
    if len(significant) < 3 or significant[1].spelling.strip() != "=":
        return None
    name = significant[0]
    spelling = name.spelling.strip()
    if (not spelling or not (spelling[0].isalpha() or spelling[0] == "_")
            or not all(char.isalnum() or char == "_" for char in spelling)):
        return None
    return ActualKeywordToken(spelling, name.origin)


def _percent_val_origin(prefix: tuple[SourceToken, ...]) -> OriginID | None:
    significant = [token for token in prefix if token.spelling.strip()]
    for token in significant:
        if token.spelling.strip().casefold() == "%val":
            return token.origin
    for index in range(len(significant) - 1):
        if (significant[index].spelling.strip() == "%"
                and significant[index + 1].spelling.strip().casefold() == "val"):
            return significant[index].origin
    return None


def _choice_index(items: tuple[object, ...]) -> dict[tuple[str | int, ...], list[SourceChoice]]:
    result: dict[tuple[str | int, ...], list[SourceChoice]] = {}
    pending: list[object] = list(reversed(items))
    while pending:
        item = pending.pop()
        if isinstance(item, SourceChoice):
            result.setdefault(item.continuation_key, []).append(item)
            for alternative in reversed(item.alternatives):
                pending.extend(reversed(alternative.items))
    return result


def _root_origin_files(item: SourceRootItem,
                       node_map: Mapping[NodeID, SourceNode]) -> set[object]:
    result: set[object] = set()
    pending: list[SourceRootItem] = [item]
    while pending:
        current = pending.pop()
        if isinstance(current, SourceChild):
            result.add(node_map[current.node_id].origin.file_id)
            continue
        for alternative in current.alternatives:
            for child in alternative.items:
                if isinstance(child, (SourceChild, SourceChoice)):
                    pending.append(child)
                else:
                    raise ValueError("SourceChoice root contains a non-syntax item")
    return result


def _conditional_arm_owners(files: tuple[SourceFile, ...]) -> dict[ArmID, FileID]:
    return {
        event.payload.arm_id: event.origin.file_id
        for source_file in files for event in source_file.events
        if isinstance(event.payload, SourceConditionalArmEvent)
    }


def _conditional_implicit_else_guards(
    files: tuple[SourceFile, ...],
    arena: GuardArena,
) -> tuple[dict[ArmID, GuardID], dict[OriginID, GuardID]]:
    explicit_by_origin: dict[OriginID, list[GuardID]] = {}
    end_guards: dict[OriginID, GuardID] = {}
    for source_file in files:
        for event in source_file.events:
            if isinstance(event.payload, SourceConditionalArmEvent):
                explicit_by_origin.setdefault(
                    event.payload.arm_id.conditional_origin, []).append(event.guard)
            elif isinstance(event.payload, SourceConditionalEndEvent):
                end_guards[event.payload.conditional_origin] = event.guard
    implicit_guards: dict[ArmID, GuardID] = {}
    for cond_origin, guards in explicit_by_origin.items():
        enclosing = end_guards.get(cond_origin)
        if enclosing is None:
            continue
        rem = arena.and_(enclosing, arena.not_(arena.or_(*guards)))
        if arena.satisfiable(rem) is not Proof.NO:
            implicit_guards[ArmID.implicit_else(cond_origin)] = rem
    return implicit_guards, end_guards


def _root_item_owner(item: SourceRootItem,
                     node_map: Mapping[NodeID, SourceNode],
                     arm_owners: Mapping[ArmID, FileID]) -> FileID:
    if isinstance(item, SourceChild):
        return node_map[item.node_id].origin.file_id
    origin_owners = {aid.conditional_origin: fid for aid, fid in arm_owners.items()}

    def owner_for_arm(arm_id: SourceAlternativeID) -> FileID | None:
        if isinstance(arm_id, MacroExpansionArmID):
            return arm_id.invocation_origin.file_id
        if arm_id.is_implicit_else:
            return origin_owners.get(arm_id.conditional_origin)
        return arm_owners.get(arm_id)

    owners = [owner_for_arm(alternative.arm_id)
              for alternative in item.alternatives]
    if not owners or any(owner is None for owner in owners):
        raise ValueError(
            "SourceChoice has an alternative without a source conditional event owner")
    unique_owners = {o for o in owners if o is not None}
    if len(unique_owners) != 1:
        raise ValueError("SourceChoice alternatives have different source-file owners")
    return next(iter(unique_owners))


def _true_guard(snapshot: GuardDomainSnapshot) -> GuardID:
    arena = __import__("alforce.hir.guards", fromlist=["GuardArena"]).GuardArena.from_snapshot(snapshot)
    return arena.true()


def validate_source_program(
    program: SourceProgram,
    guard_domain: GuardDomainSnapshot,
    *,
    _verified_canonical_dag: SourceTokenDAG | None = None,
) -> None:
    if not program.files:
        raise ValueError("SourceProgram has no source files")
    if program.guard_domain != guard_domain:
        raise ValueError("SourceProgram has a different guard proof domain")
    if any(file.source_id != program.source_id for file in program.files):
        raise ValueError("SourceProgram file belongs to a different source scope")
    if any(file.epoch_ids != tuple(epoch.epoch_id for epoch in program.macro_epochs)
           for file in program.files):
        raise ValueError("SourceProgram file epoch registry differs from source authority")
    if any(file.guard_domain != guard_domain for file in program.files):
        raise ValueError("SourceProgram files disagree with their shared proof domain")
    node_ids = [node.node_id for node in program.nodes]
    if len(node_ids) != len(set(node_ids)):
        raise ValueError("SourceProgram has duplicate NodeID")
    node_map = {node.node_id: node for node in program.nodes}
    actual_ids: list[NodeID] = []
    field_value_ids: list[NodeID] = []
    arena = GuardArena.from_snapshot(guard_domain)
    token_epochs: dict[OriginID, Any] = {}
    coalesced_spans: dict[Any, Any] = {}
    macro_arms = validate_macro_invocations(
        program.files, program.macro_epochs, program.macro_invocations,
        arena, token_epochs, coalesced_spans)
    if (
        _verified_canonical_dag is not None
        and _verified_canonical_dag.source_id == program.source_id
        and _verified_canonical_dag.normalization == program.normalization
    ):
        canonical_dag = _verified_canonical_dag
    else:
        canonical_dag = canonical_normalized_dag(SourceEventBundle(
            program.source_id, program.files, program.macro_epochs,
            program.diagnostics, program.guard_domain), program.normalization)
    if canonical_dag.macro_invocations != program.macro_invocations:
        raise ValueError("source syntax macro invocations differ from independent source provenance")
    skip_token_provenance = (
        _verified_canonical_dag is canonical_dag
        and not program.macro_epochs
        and not program.macro_invocations
    )
    canonical_order = () if skip_token_provenance else tuple(_tokens(canonical_dag.items))
    canonical_token_ids = set() if skip_token_provenance else {id(token) for token in canonical_order}
    canonical_tokens: frozenset[SourceToken] | None = None
    token_positions: dict[SourceToken, list[int]] | None = None
    origin_positions: dict[OriginID, list[int]] | None = None
    conditional_arms: dict[OriginID, list[tuple[ArmID, GuardID]]] = {}
    for source_file in program.files:
        for event in source_file.events:
            if isinstance(event.payload, SourceConditionalArmEvent):
                arm_id = event.payload.arm_id
                conditional_arms.setdefault(
                    arm_id.conditional_origin, []).append((arm_id, event.guard))
    for node in program.nodes:
        validate_source_node_schema(node)
        if (node.kind is SourceNodeKind.TYPE_SPECIFICATION
                and node.syntax_class is SourceSyntaxClass.DECLARATION
                and node.node_id.structural_path[-1:] == ("type_spec",)):
            derived = next((field for field in node.fields
                            if field.field_key == ("derived_name",)), None)
            parameters = next((field for field in node.fields
                               if field.field_key == ("type_parameters",)), None)
            if derived is not None and parameters is not None:
                if token_positions is None or origin_positions is None:
                    token_positions = {}
                    origin_positions = {}
                    for position, token in enumerate(canonical_order):
                        token_positions.setdefault(token, []).append(position)
                        origin_positions.setdefault(token.origin, []).append(position)
                name, sequence = derived.items[0], parameters.items[0]
                assert isinstance(name, SourceNameSyntax)
                assert isinstance(sequence, SourceSequenceValue)
                _validate_type_parameter_source_order(
                    name, sequence, node.source_guard, arena,
                    token_positions, origin_positions, node_map)
        if node.node_id.origin != node.origin:
            raise ValueError("SourceNode identity disagrees with its origin")
        for source_field in node.fields:
            if source_field.field_key == ("actuals",):
                if (len(source_field.items) != 1
                        or not isinstance(source_field.items[0], SourceSequenceValue)
                        or not all(isinstance(actual, SourceActual)
                                   for actual in source_field.items[0].items)):
                    raise ValueError("call actual field is not a typed SourceActual sequence")
                ordinals = tuple(actual.source_ordinal
                                 for actual in source_field.items[0].items
                                 if isinstance(actual, SourceActual))
                if ordinals != tuple(range(len(ordinals))):
                    raise ValueError("call actual source ordinals are not contiguous")
            for item in source_field.items:
                item_type = type(item)
                if item_type is SourceScalarValue or item_type is NoSourceValue:
                    continue
                _validate_syntax_value(item, node_map, arena, node.source_guard)
                if not skip_token_provenance:
                    for token in _field_source_tokens(item):
                        if not origin_matches_epoch(token.origin, token.macro_epoch, token_epochs, coalesced_spans):
                            raise ValueError("source syntax token epoch differs from its independent source provenance")
                        if id(token) not in canonical_token_ids:
                            if canonical_tokens is None:
                                canonical_tokens = frozenset(canonical_order)
                            if token not in canonical_tokens:
                                raise ValueError("source syntax token differs from its independent normalized source")
                field_value_ids.extend(_source_field_identity_ids(item))
                if (item_type is not SourceChild
                        and item_type is not SourceNameSyntax
                        and item_type is not SourceLiteralKindSyntax):
                    _collect_item_actual_ids(item, actual_ids)
            if (source_field.field_key == ("params",)
                    and node.syntax_class in (SourceSyntaxClass.SUBROUTINE,
                                              SourceSyntaxClass.FUNCTION)):
                _validate_dummy_ordinal_context(source_field.items, arena)
    actual_id_set = set(actual_ids)
    field_value_id_set = set(field_value_ids)
    if len(actual_ids) != len(actual_id_set):
        raise ValueError("SourceProgram has duplicate SourceActual NodeID")
    if actual_id_set & set(node_map):
        raise ValueError("SourceActual NodeID collides with SourceNode NodeID")
    if len(field_value_ids) != len(field_value_id_set):
        raise ValueError("SourceProgram repeats a field-value syntax identity")
    if field_value_id_set & set(node_map):
        raise ValueError("field-value syntax identity collides with SourceNode NodeID")
    if field_value_id_set & actual_id_set:
        raise ValueError("field-value syntax identity collides with SourceActual NodeID")
    arm_owners = _conditional_arm_owners(program.files)
    for source_file in program.files:
        for root_item in source_file.root_items:
            owner = _root_item_owner(root_item, node_map, arm_owners)
            if owner != source_file.file_id:
                raise ValueError(
                    "SourceFile root item is stored under the wrong source-file owner")
            _validate_root_item(root_item, node_map, arena)

    visited_provenance: set[tuple[NodeID, GuardID]] = set()

    def validate_provenance(root_value: SourceSyntaxValue, root_guard: GuardID) -> None:
        pending: list[tuple[SourceSyntaxValue, GuardID]] = [(root_value, root_guard)]
        while pending:
            value, inherited_guard = pending.pop()
            if isinstance(value, SourceChild):
                key = (value.node_id, inherited_guard)
                if key in visited_provenance:
                    continue
                visited_provenance.add(key)
                node = node_map[value.node_id]
                if not _same_guard(arena, node.source_guard, inherited_guard):
                    raise ValueError("source node guard differs from its independent syntax context")
                for field in reversed(node.fields):
                    for item in reversed(field.items):
                        if not isinstance(item, (SourceScalarValue, NoSourceValue)):
                            pending.append((item, inherited_guard))
            elif isinstance(value, SourceFieldValueChoice):
                _validate_field_choice_provenance(
                    value, conditional_arms, macro_arms, inherited_guard, arena)
                for alternative in reversed(value.alternatives):
                    assert isinstance(alternative, SourceFieldValueAlternative)
                    pending.append((alternative.value, alternative.guard))
            elif isinstance(value, SourceChoice):
                _validate_field_choice_provenance(
                    value, conditional_arms, macro_arms, inherited_guard, arena)
                for choice_alt in reversed(value.alternatives):
                    assert isinstance(choice_alt, SourceAlternative)
                    for item in reversed(choice_alt.items):
                        if isinstance(item, (SourceChild, SourceChoice)):
                            pending.append((item, choice_alt.guard))
            elif isinstance(value, SourceDummyArgument):
                if not _same_guard(arena, value.source_guard, inherited_guard):
                    raise ValueError(
                        "dummy argument guard differs from its independent syntax context")
                pending.append((value.value, inherited_guard))
            elif isinstance(value, SourceTypeSelectorSyntax):
                if not _same_guard(arena, value.source_guard, inherited_guard):
                    raise ValueError(
                        "type selector source guard differs from its owning syntax node")
                pending.append((value.syntax, inherited_guard))
                pending.append((value.expression, inherited_guard))
            elif isinstance(value, SourceTypeSelectorSiteSyntax):
                pending.append((value.selector, inherited_guard))
            elif isinstance(value, SourceTypeParameterSyntax):
                if not _same_guard(arena, value.source_guard, inherited_guard):
                    raise ValueError("type parameter guard differs from its syntax context")
                pending.append((value.value, inherited_guard))
                pending.append((value.keyword_clause, inherited_guard))
            elif isinstance(value, SourceSequenceValue):
                for item in reversed(value.items):
                    if not isinstance(item, (SourceScalarValue, NoSourceValue)):
                        pending.append((item, inherited_guard))
            elif isinstance(value, SourceMappingValue):
                for entry in reversed(value.entries):
                    pending.append((entry.value, inherited_guard))
            elif isinstance(value, SourceUnitBodySyntax):
                for ordered in reversed(value.source_order):
                    pending.append((ordered.child, inherited_guard))
            elif isinstance(value, SourceActual):
                if isinstance(value.value, GuardedExpressionActual):
                    pending.append((value.value.choice, inherited_guard))
                else:
                    pending.append((SourceChild(value.value.expression_node), inherited_guard))

    for file in program.files:
        for root in file.root_items:
            validate_provenance(root, arena.true())
    if {node_id for node_id, _guard in visited_provenance} != set(node_map):
        raise ValueError("SourceProgram has source nodes outside independent syntax roots")


def _field_source_tokens(value: SourceSyntaxValue) -> Iterable[SourceToken]:
    pending: list[SourceSyntaxValue] = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, SourceToken):
            yield current
        elif isinstance(current, SourceTokenSlice):
            yield current.token
        elif isinstance(current, SourceNameSyntax):
            for part in current.source_slices:
                yield part.token
        elif isinstance(current, SourceLiteralKindSyntax):
            for part in current.source_slices:
                yield part.token
            if isinstance(current.name, SourceNameSyntax):
                pending.append(current.name)
        elif isinstance(current, SourceTypeSelectorSyntax):
            for part in current.source_slices:
                yield part.token
            pending.append(current.expression)
            pending.append(current.syntax)
        elif isinstance(current, SourceTypeSelectorSiteSyntax):
            pending.append(current.selector)
            pending.append(current.site_anchor)
        elif isinstance(current, SourceTypeParameterSyntax):
            pending.append(current.value)
            pending.append(current.keyword_clause)
        elif isinstance(current, SourceTypeParameterKeywordSyntax):
            pending.append(current.equals)
            pending.append(current.name)
        elif isinstance(current, SourceTypeParameterMarkerSyntax):
            pending.append(current.token)
        elif isinstance(current, SourceDummyArgument):
            yield from current.source_tokens
            pending.append(current.value)
        elif isinstance(current, SourceFieldValueChoice):
            for arm in reversed(current.alternatives):
                pending.append(arm.value)
                pending.extend(reversed(arm.source_tokens))
        elif isinstance(current, SourceSequenceValue):
            pending.extend(reversed(current.items))
        elif isinstance(current, SourceMappingValue):
            for entry in reversed(current.entries):
                pending.append(entry.value)


def _field_value_choices(value: SourceSyntaxValue) -> Iterable[SourceFieldValueChoice]:
    pending: list[SourceSyntaxValue] = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, SourceFieldValueChoice):
            yield current
            for alternative in reversed(current.alternatives):
                pending.append(alternative.value)
        elif isinstance(current, SourceDummyArgument):
            pending.append(current.value)
        elif isinstance(current, SourceSequenceValue):
            pending.extend(reversed(current.items))
        elif isinstance(current, SourceMappingValue):
            for entry in reversed(current.entries):
                pending.append(entry.value)
        elif isinstance(current, SourceTypeSelectorSyntax):
            pending.append(current.expression)
            pending.append(current.syntax)
        elif isinstance(current, SourceTypeSelectorSiteSyntax):
            pending.append(current.selector)
        elif isinstance(current, SourceTypeParameterSyntax):
            pending.append(current.value)
            pending.append(current.keyword_clause)


def _apply_preceding_alt_return_profile(
    choice: SourceFieldValueChoice, base: int,
    terms: tuple[SourceGuardedOrdinalTerm, ...],
    arena: GuardArena,
) -> SourceFieldValueChoice:
    """Replace max-offset alt-return indices with guard-derived ordinals."""
    alternatives: list[SourceFieldValueAlternative] = []
    for alternative in choice.alternatives:
        payload = alternative.value
        if not isinstance(payload, SourceSequenceValue):
            alternatives.append(alternative)
            continue
        local_count = 0
        local_terms = terms
        items: list[SourceSyntaxValue] = []
        for item in payload.items:
            if isinstance(item, SourceDummyArgument):
                entries = list(item.value.entries)
                type_value = next((entry.value for entry in entries
                                   if entry.key == "type"), None)
                if (isinstance(type_value, SourceScalarValue)
                        and type_value.value == "alt_return"):
                    entries = [
                        SourceMappingEntry(
                            entry.key,
                            SourceGuardedOrdinal(
                                base + local_count + 1, local_terms)
                            if entry.key == "index" else entry.value)
                        for entry in entries]
                    item = replace(item, value=SourceMappingValue(tuple(entries)))
                    local_count += 1
            elif isinstance(item, SourceFieldValueChoice):
                item = _apply_preceding_alt_return_profile(
                    item, base + local_count, local_terms, arena)
                nested_base, nested_terms = _alt_return_count_profile(
                    item, arena)
                local_count += nested_base
                local_terms = (*local_terms, *nested_terms)
            items.append(item)
        alternatives.append(replace(
            alternative, value=SourceSequenceValue(tuple(items))))
    return replace(choice, alternatives=tuple(alternatives))


def _alt_return_count_profile(
    value: SourceSyntaxValue, arena: GuardArena,
) -> tuple[int, tuple[SourceGuardedOrdinalTerm, ...]]:
    """Compute the source-derived alternate-return count profile."""
    if isinstance(value, SourceDummyArgument):
        return _alt_return_count_profile(value.value, arena)
    if isinstance(value, SourceMappingValue):
        fields = {entry.key: entry.value for entry in value.entries}
        type_value = fields.get("type")
        if (isinstance(type_value, SourceScalarValue)
                and type_value.value == "alt_return"):
            return 1, ()
        return 0, ()
    if isinstance(value, SourceSequenceValue):
        base = 0
        increments: list[SourceGuardedOrdinalTerm] = []
        for item in value.items:
            item_base, item_terms = _alt_return_count_profile(item, arena)
            base += item_base
            increments.extend(item_terms)
        return base, tuple(increments)
    if isinstance(value, SourceFieldValueChoice):
        cases = tuple((alternative.guard,
                       *_alt_return_count_profile(alternative.value, arena))
                      for alternative in value.alternatives)
        if not cases:
            return 0, ()
        baseline = min(case[1] for case in cases)
        choice_increments: list[SourceGuardedOrdinalTerm] = []
        for guard_case, case_base, case_terms in cases:
            delta = case_base - baseline
            if delta:
                choice_increments.append(SourceGuardedOrdinalTerm(
                    value.continuation_key, guard_case, delta))
            for term in case_terms:
                choice_increments.append(SourceGuardedOrdinalTerm(
                    term.source_choice_key,
                    arena.and_(guard_case, term.guard),
                    term.increment))
        return baseline, tuple(choice_increments)
    return 0, ()


def _validate_field_choice_provenance(
    choice: SourceFieldValueChoice | SourceChoice,
    conditional_arms: Mapping[OriginID, list[tuple[ArmID, GuardID]]],
    macro_arms: Mapping[tuple, dict[MacroExpansionArmID, GuardID]],
    inherited_guard: GuardID, arena: GuardArena,
) -> None:
    arm_ids = tuple(arm.arm_id for arm in choice.alternatives)
    if arm_ids and all(isinstance(arm_id, ArmID) for arm_id in arm_ids):
        first_arm = arm_ids[0]
        assert isinstance(first_arm, ArmID)
        owner = first_arm.conditional_origin
        if (isinstance(choice, SourceFieldValueChoice) and choice.origin != owner) or any(
                arm_id.conditional_origin != owner
                for arm_id in arm_ids if isinstance(arm_id, ArmID)):
            raise ValueError("field-value choice has inconsistent conditional owner")
        expected = tuple(conditional_arms.get(owner, []))
        expected_by_id = dict(expected)
        actual_ids = tuple(arm_id for arm_id in arm_ids
                           if isinstance(arm_id, ArmID))
        expected_by_id = {
            arm_id: arena.and_(inherited_guard, arm_guard)
            for arm_id, arm_guard in expected_by_id.items()
        }
        imp_arm_id = ArmID.implicit_else(owner)
        if imp_arm_id in actual_ids and expected:
            imp_guard = arena.and_(
                inherited_guard, arena.not_(arena.or_(*expected_by_id.values())))
            if arena.satisfiable(imp_guard) is not Proof.NO:
                expected_by_id[imp_arm_id] = imp_guard
        if (not expected or len(actual_ids) != len(expected_by_id)
                or set(actual_ids) != set(expected_by_id)):
            raise ValueError(
                "field-value choice arms differ from source conditional events")
        source_domain = arena.or_(*expected_by_id.values())
        if not _same_guard(arena, choice.source_guard, source_domain):
            raise ValueError(
                "field-value choice domain differs from source conditional events")
        for alternative in choice.alternatives:
            assert isinstance(alternative.arm_id, ArmID)
            if not _same_guard(
                    arena, alternative.guard,
                    expected_by_id[alternative.arm_id]):
                raise ValueError(
                    "field-value arm guard differs from its source conditional event")
        return
    if arm_ids and all(isinstance(arm_id, MacroExpansionArmID)
                       for arm_id in arm_ids):
        if isinstance(choice, SourceFieldValueChoice) and any(
                arm_id.invocation_origin != choice.origin
                for arm_id in arm_ids
                if isinstance(arm_id, MacroExpansionArmID)):
            raise ValueError("field-value macro arms have a different invocation owner")
        first = arm_ids[0]
        assert isinstance(first, MacroExpansionArmID)
        if choice.continuation_key != macro_expansion_choice_key(
                first.invocation_origin, first.macro_name):
            raise ValueError("macro choice continuation differs from its invocation identity")
        invocation_key = macro_invocation_key(first)
        canonical = macro_arms.get(invocation_key)
        if canonical is None:
            raise ValueError("field-value macro choice has no independent invocation evidence")
        # Every canonical arm stays in the projected choice; an arm that the
        # inherited guard makes impossible keeps its source identity with a
        # false effective guard instead of being dropped.
        macro_expected = {
            arm_id: arena.and_(guard, inherited_guard)
            for arm_id, guard in canonical.items()
        }
        if arm_ids != tuple(macro_expected):
            raise ValueError("field-value macro arms differ from canonical epoch bindings")
        source_domain = arena.or_(*macro_expected.values())
        if arena.equivalent(choice.source_guard, source_domain) is not Proof.YES:
            raise ValueError("field-value macro domain differs from independent invocation domain")
        for alternative in choice.alternatives:
            assert isinstance(alternative.arm_id, MacroExpansionArmID)
            if arena.equivalent(
                    alternative.guard,
                    macro_expected[alternative.arm_id]) is not Proof.YES:
                raise ValueError("field-value macro arm guard differs from canonical epoch binding")
        return
    raise ValueError("field-value choice mixes source arm identity kinds")


def _validate_dummy_ordinal_context(
    parameters: tuple[SourceSyntaxValue, ...], arena: GuardArena,
) -> None:
    """Tie guarded alternate-return ordinals to earlier source choices."""
    preceding_choices: dict[
        tuple[str | int, ...], list[SourceFieldValueChoice]] = {}
    expected_base = 0
    expected_terms: tuple[SourceGuardedOrdinalTerm, ...] = ()
    for parameter in parameters:
        # Choices nested inside one guarded parameter must be indexed before
        # validating that parameter's later alternate-return slots.
        for choice in _field_value_choices(parameter):
            preceding_choices.setdefault(choice.continuation_key, []).append(choice)
        for ordinal in _guarded_ordinals(parameter):
            for term in ordinal.increments:
                candidates = preceding_choices.get(term.source_choice_key, ())
                matching = [choice for choice in candidates
                            if arena.implies(term.guard, choice.source_guard) is Proof.YES
                            and any(arena.implies(term.guard, alternative.guard)
                                    is Proof.YES
                                    for alternative in choice.alternatives)]
                if not candidates:
                    raise ValueError(
                        "SourceGuardedOrdinal term has no unique preceding dummy choice "
                        f"{term.source_choice_key!r}; known="
                        f"{tuple(preceding_choices)!r}")
                if not matching:
                    raise ValueError(
                        "SourceGuardedOrdinal term guard is outside its source-choice arm")
                if len(matching) != 1:
                    raise ValueError(
                        "SourceGuardedOrdinal term has no unique preceding dummy choice")
        _validate_alt_return_values(
            parameter, expected_base, expected_terms, arena)
        count_base, count_terms = _alt_return_count_profile(parameter, arena)
        expected_base += count_base
        expected_terms = (*expected_terms, *count_terms)


def _validate_alt_return_values(
    value: SourceSyntaxValue, base: int,
    terms: tuple[SourceGuardedOrdinalTerm, ...], arena: GuardArena,
) -> tuple[int, tuple[SourceGuardedOrdinalTerm, ...]]:
    if isinstance(value, SourceDummyArgument):
        fields = {entry.key: entry.value for entry in value.value.entries}
        if fields.get("type") == SourceScalarValue("alt_return"):
            index_value = fields.get("index")
            expected: SourceScalarValue | SourceGuardedOrdinal
            expected = (SourceGuardedOrdinal(base + 1, terms) if terms else
                        SourceScalarValue(base + 1))
            if index_value != expected:
                raise ValueError(
                    "alternate-return index differs from preceding dummy choices")
            return base + 1, terms
        return base, terms
    if isinstance(value, SourceSequenceValue):
        current_base = base
        current_terms = terms
        for item in value.items:
            current_base, current_terms = _validate_alt_return_values(
                item, current_base, current_terms, arena)
        return current_base, current_terms
    if isinstance(value, SourceFieldValueChoice):
        for alternative in value.alternatives:
            _validate_alt_return_values(
                alternative.value, base, terms, arena)
        count_base, count_terms = _alt_return_count_profile(value, arena)
        return base + count_base, (*terms, *count_terms)
    return base, terms


def _guarded_ordinals(value: SourceSyntaxValue) -> Iterable[SourceGuardedOrdinal]:
    pending: list[SourceSyntaxValue] = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, SourceGuardedOrdinal):
            yield current
        elif isinstance(current, SourceDummyArgument):
            pending.append(current.value)
        elif isinstance(current, SourceSequenceValue):
            pending.extend(reversed(current.items))
        elif isinstance(current, SourceMappingValue):
            for entry in reversed(current.entries):
                pending.append(entry.value)
        elif isinstance(current, SourceFieldValueChoice):
            for alternative in reversed(current.alternatives):
                pending.append(alternative.value)


def _validate_root_item(
    item: SourceRootItem, node_map: dict[NodeID, SourceNode], arena: GuardArena,
) -> None:
    pending: list[SourceRootItem] = [item]
    while pending:
        current = pending.pop()
        if isinstance(current, SourceChild):
            if current.node_id not in node_map:
                raise ValueError("SourceProgram root references a missing node")
            continue
        guards = tuple(alternative.guard for alternative in current.alternatives)
        if not guards:
            raise ValueError("SourceFile root choice has no alternatives")
        if any(arena.disjoint(guards[left], guards[right]) is not Proof.YES
               for left in range(len(guards))
               for right in range(left + 1, len(guards))):
            raise ValueError("SourceFile root choice alternatives are not proven disjoint")
        coverage = arena.or_(*guards)
        if not _same_guard(arena, current.source_guard, coverage):
            raise ValueError("SourceFile root choice does not cover its source guard")
        for alternative in reversed(current.alternatives):
            if arena.satisfiable(alternative.guard) is Proof.NO:
                raise ValueError("SourceFile root choice contains an impossible guard")
            for child in reversed(alternative.items):
                if isinstance(child, (SourceChild, SourceChoice)):
                    pending.append(child)
                else:
                    raise ValueError("SourceFile root choice contains a non-root item")


def _type_parameter_initial_origin(
    value: SourceSyntaxValue,
) -> OriginID | None:
    """Find the first written source owner in a parameter syntax value."""
    pending: list[SourceSyntaxValue] = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, SourceTypeParameterKeywordSyntax):
            return current.name.source_slices[0].token.origin
        if isinstance(current, SourceTypeParameterMarkerSyntax):
            return current.token.token.origin
        if isinstance(current, SourceChild):
            return current.node_id.origin
        if isinstance(current, SourceChoice):
            for alternative in reversed(current.alternatives):
                for item in reversed(alternative.items):
                    if isinstance(item, (SourceChild, SourceChoice)):
                        pending.append(item)
        elif isinstance(current, SourceFieldValueChoice):
            for fv_alt in reversed(current.alternatives):
                if (isinstance(fv_alt.diagnostic, SourceSyntaxDiagnostic)
                        and fv_alt.source_tokens):
                    return fv_alt.diagnostic.origin
                pending.append(fv_alt.value)
        elif isinstance(current, SourceSequenceValue):
            pending.extend(reversed(current.items))
    return None


def _validate_type_parameter_source_order(
    name: SourceNameSyntax, sequence: SourceSequenceValue, guard: GuardID,
    arena: GuardArena, token_positions: Mapping[SourceToken, list[int]],
    origin_positions: Mapping[OriginID, list[int]],
    node_map: Mapping[NodeID, SourceNode],
) -> None:
    """Check parameter anchors and punctuation against the normalized DAG."""
    def token_position(part: SourceTokenSlice) -> tuple[int, int]:
        positions = token_positions.get(part.token, [])
        if len(positions) != 1:
            raise ValueError("type parameter token has no unique canonical position")
        return positions[0], part.start

    def add(frontier: dict[tuple[int, int], GuardID], position: tuple[int, int],
            current_guard: GuardID) -> None:
        previous = frontier.get(position)
        frontier[position] = (current_guard if previous is None else
                              arena.or_(previous, current_guard))

    def value_anchors(value: SourceSyntaxValue, current_guard: GuardID
                      ) -> Iterable[tuple[tuple[int, int], GuardID]]:
        pending: list[tuple[SourceSyntaxValue, GuardID]] = [(value, current_guard)]
        while pending:
            current, active_guard = pending.pop()
            if isinstance(current, SourceChild):
                positions = origin_positions.get(current.node_id.origin, [])
                if len(positions) != 1:
                    raise ValueError("type parameter expression has no unique source position")
                yield (positions[0], 0), active_guard
            elif isinstance(current, SourceTypeParameterMarkerSyntax):
                yield token_position(current.token), active_guard
            elif isinstance(current, SourceChoice):
                for alternative in reversed(current.alternatives):
                    branch_guard = arena.and_(active_guard, alternative.guard)
                    if arena.satisfiable(branch_guard) is Proof.NO:
                        continue
                    for child in alternative.items:
                        if isinstance(child, (SourceChild, SourceChoice)):
                            pending.append((child, branch_guard))
                            break
            elif isinstance(current, SourceFieldValueChoice):
                for fv_alt in reversed(current.alternatives):
                    branch_guard = arena.and_(active_guard, fv_alt.guard)
                    if arena.satisfiable(branch_guard) is not Proof.NO:
                        pending.append((fv_alt.value, branch_guard))
            elif isinstance(current, SourceSequenceValue):
                for seq_child in reversed(current.items):
                    pending.append((seq_child, active_guard))

    def owned_positions(value: object, current_guard: GuardID,
                        visited: set[tuple[NodeID, GuardID]]) -> Iterable[tuple[tuple[int, int], GuardID]]:
        pending: list[tuple[object, GuardID]] = [(value, current_guard)]
        while pending:
            current, active_guard = pending.pop()
            if isinstance(current, SourceChild):
                key = (current.node_id, active_guard)
                if key in visited:
                    continue
                visited.add(key)
                node = node_map.get(current.node_id)
                if node is None:
                    raise ValueError("type parameter expression references a missing source node")
                positions = origin_positions.get(node.origin, [])
                if len(positions) != 1:
                    raise ValueError("type parameter expression node has no unique source position")
                yield (positions[0], 0), active_guard
                if node.syntax_class is SourceSyntaxClass.BINARYOP:
                    operands = {field.field_key: field.items for field in node.fields}
                    left = tuple(value_anchors(SourceSequenceValue(operands[("left",)]), active_guard))
                    right = tuple(value_anchors(SourceSequenceValue(operands[("right",)]), active_guard))
                    for left_position, left_guard in left:
                        for right_position, right_guard in right:
                            if (left_position >= right_position and arena.satisfiable(
                                    arena.and_(left_guard, right_guard)) is not Proof.NO):
                                raise ValueError("binary operands are out of source order")
                pending.append((node.fields, active_guard))
            elif isinstance(current, SourceActual):
                if isinstance(current.value, GuardedExpressionActual):
                    pending.append((current.value.choice, active_guard))
                else:
                    pending.append((SourceChild(current.value.expression_node), active_guard))
            elif isinstance(current, SourceTokenSlice):
                yield token_position(current), active_guard
            elif isinstance(current, SourceToken):
                positions = token_positions.get(current, [])
                if len(positions) != 1:
                    raise ValueError("type parameter expression token has no unique source position")
                yield (positions[0], 0), active_guard
            elif isinstance(current, SourceChoice):
                for alternative in reversed(current.alternatives):
                    arm_guard = arena.and_(active_guard, alternative.guard)
                    if arena.satisfiable(arm_guard) is not Proof.NO:
                        pending.append((alternative.items, arm_guard))
            elif isinstance(current, SourceFieldValueChoice):
                for fv_alt in reversed(current.alternatives):
                    arm_guard = arena.and_(active_guard, fv_alt.guard)
                    if arena.satisfiable(arm_guard) is not Proof.NO:
                        pending.append((fv_alt.value, arm_guard))
                        pending.append((fv_alt.source_tokens, arm_guard))
            elif isinstance(current, (tuple, list)):
                for child in reversed(current):
                    pending.append((child, active_guard))
            elif (is_dataclass(current) and not isinstance(current, type)
                  and not isinstance(current, (NodeID, OriginID, GuardID, SourceSyntaxDiagnostic))):
                for field in reversed(fields(current)):
                    pending.append((getattr(current, field.name), active_guard))

    def keyword_clauses(value: SourceSyntaxValue, current_guard: GuardID
                        ) -> Iterable[tuple[SourceTypeParameterKeywordSyntax, GuardID]]:
        pending: list[tuple[SourceSyntaxValue, GuardID]] = [(value, current_guard)]
        while pending:
            current, active_guard = pending.pop()
            if isinstance(current, SourceTypeParameterKeywordSyntax):
                yield current, active_guard
            elif isinstance(current, SourceFieldValueChoice):
                for fv_alt in reversed(current.alternatives):
                    branch_guard = arena.and_(active_guard, fv_alt.guard)
                    if arena.satisfiable(branch_guard) is not Proof.NO:
                        pending.append((fv_alt.value, branch_guard))
            elif isinstance(current, SourceSequenceValue):
                for seq_child in reversed(current.items):
                    pending.append((seq_child, active_guard))

    def following_delimiters(items: tuple[SourceSyntaxValue, ...], current_guard: GuardID
                             ) -> Iterable[tuple[SourceTokenSlice, GuardID]]:
        pending: list[tuple[tuple[SourceSyntaxValue, ...], GuardID]] = [(items, current_guard)]
        while pending:
            current_items, active_guard = pending.pop()
            if not current_items:
                continue
            first, rest = current_items[0], current_items[1:]
            if isinstance(first, SourceTokenSlice):
                if first.spelling not in (",", ")"):
                    raise ValueError("missing type parameter is not followed by a delimiter")
                yield first, active_guard
            elif isinstance(first, SourceFieldValueChoice):
                for alternative in reversed(first.alternatives):
                    branch_guard = arena.and_(active_guard, alternative.guard)
                    if arena.satisfiable(branch_guard) is Proof.NO:
                        continue
                    if not isinstance(alternative.value, SourceSequenceValue):
                        raise ValueError("type parameter delimiter choice requires a sequence")
                    pending.append(((*alternative.value.items, *rest), branch_guard))
            else:
                raise ValueError("missing type parameter has no following delimiter")

    def walk(items: tuple[SourceSyntaxValue, ...],
             frontier: dict[tuple[int, int], GuardID],
             following: tuple[SourceSyntaxValue, ...] = ()) -> dict[tuple[int, int], GuardID]:
        current = frontier
        for index, item in enumerate(items):
            if isinstance(item, SourceFieldValueChoice):
                joined: dict[tuple[int, int], GuardID] = {}
                for alternative in item.alternatives:
                    if not isinstance(alternative.value, SourceSequenceValue):
                        raise ValueError("type parameter choice must contain a sequence")
                    arm_frontier: dict[tuple[int, int], GuardID] = {}
                    for position, current_guard in current.items():
                        arm_guard = arena.and_(current_guard, alternative.guard)
                        if arena.satisfiable(arm_guard) is not Proof.NO:
                            add(arm_frontier, position, arm_guard)
                    for position, arm_guard in walk(
                            alternative.value.items, arm_frontier,
                            (*items[index + 1:], *following)).items():
                        add(joined, position, arm_guard)
                current = joined
                continue
            if isinstance(item, SourceTokenSlice):
                position = token_position(item)
            elif isinstance(item, SourceTypeParameterSyntax):
                for choice in _field_value_choices(item.value):
                    for alternative in choice.alternatives:
                        if (not alternative.source_tokens
                                and isinstance(alternative.diagnostic, SourceSyntaxDiagnostic)):
                            matches = [delimiter_guard for delimiter, delimiter_guard in
                                       following_delimiters((*items[index + 1:], *following),
                                                            alternative.guard)
                                       if delimiter.token.origin == alternative.diagnostic.origin]
                            if not matches or arena.implies(
                                    alternative.guard, arena.or_(*matches)) is not Proof.YES:
                                raise ValueError("missing type parameter diagnostic does not identify its following delimiter")
                positions = origin_positions.get(item.node_id.origin, [])
                if len(positions) != 1:
                    raise ValueError("type parameter identity has no unique canonical position")
                position = (positions[0], 0)
                delimiters = tuple(following_delimiters(
                    (*items[index + 1:], *following), item.source_guard))
                for value_position, value_guard in owned_positions(item.value, item.source_guard, set()):
                    matching = [delimiter_guard for delimiter, delimiter_guard in delimiters
                                if position <= value_position < token_position(delimiter)]
                    if not matching or arena.implies(
                            value_guard, arena.or_(*matching)) is not Proof.YES:
                        raise ValueError("type parameter value escapes its source delimiter")
                for clause, clause_guard in keyword_clauses(item.keyword_clause, item.source_guard):
                    if not clause.name.source_slices:
                        raise ValueError("type parameter keyword has no source name")
                    keyword_end = token_position(clause.name.source_slices[-1])
                    equals = token_position(clause.equals)
                    if keyword_end >= equals:
                        raise ValueError("type parameter equals precedes its keyword")
                    for value_position, value_guard in value_anchors(item.value, item.source_guard):
                        overlap = arena.and_(clause_guard, value_guard)
                        if arena.satisfiable(overlap) is not Proof.NO and equals >= value_position:
                            raise ValueError("type parameter equals does not precede its value")
            else:
                raise ValueError("type parameter list contains unregistered source syntax")
            next_frontier: dict[tuple[int, int], GuardID] = {}
            for previous, current_guard in current.items():
                if previous >= position:
                    raise ValueError("type parameter source items are out of order")
                add(next_frontier, position, current_guard)
            current = next_frontier
        return current

    if not name.source_slices:
        raise ValueError("derived type name has no source token")
    start = token_position(name.source_slices[-1])
    if not walk(sequence.items, {start: guard}):
        raise ValueError("type parameter sequence has no reachable source path")


def _validate_type_parameter_keyword_choice(choice: SourceFieldValueChoice) -> None:
    for arm in choice.alternatives:
        if not isinstance(arm.value, SourceSequenceValue):
            raise ValueError("type parameter keyword choice must contain sequence fragments")
        if (len(arm.value.items) > 1 or any(
                not isinstance(item, SourceTypeParameterKeywordSyntax)
                for item in arm.value.items)):
            raise ValueError("type parameter keyword arm must contain one complete clause or be empty")


def _validate_syntax_value(root_value: SourceSyntaxValue,
                           node_map: dict[NodeID, SourceNode],
                           arena: GuardArena,
                           root_guard: GuardID | None = None) -> None:
    pending: list[tuple[SourceSyntaxValue, GuardID | None]] = [(root_value, root_guard)]
    while pending:
        value, inherited_guard = pending.pop()
        if isinstance(value, (SourceScalarValue, NoSourceValue)):
            continue
        if isinstance(value, SourceChild):
            if value.node_id not in node_map:
                raise ValueError("SourceField references a missing node")
        elif isinstance(value, SourceTokenSlice):
            if value.end > len(value.token.spelling):
                raise ValueError("SourceTokenSlice exceeds its source token")
        elif isinstance(value, SourceNameSyntax):
            if not value.source_slices or "".join(part.spelling for part in value.source_slices) != value.spelling:
                raise ValueError("SourceNameSyntax does not match its exact source slices")
        elif isinstance(value, SourceSequenceValue):
            pending.extend((sequence_item, inherited_guard)
                           for sequence_item in reversed(value.items))
        elif isinstance(value, SourceChild):
            if value.node_id not in node_map:
                raise ValueError("SourceField references a missing node")
        elif isinstance(value, SourceTokenSlice):
            if value.end > len(value.token.spelling):
                raise ValueError("SourceTokenSlice exceeds its source token")
        elif isinstance(value, SourceNameSyntax):
            if not value.source_slices or "".join(part.spelling for part in value.source_slices) != value.spelling:
                raise ValueError("SourceNameSyntax does not match its exact source slices")
        elif isinstance(value, SourceLiteralKindSyntax):
            if inherited_guard is not None and not _same_guard(
                    arena, value.source_guard, inherited_guard):
                raise ValueError("literal kind source guard differs from its owning syntax node")
            if isinstance(value.name, SourceNameSyntax):
                pending.append((value.name, inherited_guard))
            pending.extend((part, inherited_guard) for part in reversed(value.source_slices))
        elif isinstance(value, SourceTypeSelectorSyntax):
            if inherited_guard is not None and not _same_guard(
                    arena, value.source_guard, inherited_guard):
                raise ValueError("type selector source guard differs from its owning syntax node")
            pending.append((value.expression, inherited_guard))
            pending.append((value.syntax, inherited_guard))
            pending.extend((part, inherited_guard) for part in reversed(value.source_slices))
        elif isinstance(value, SourceTypeSelectorSiteSyntax):
            pending.append((value.selector, inherited_guard))
            pending.append((value.site_anchor, inherited_guard))
        elif isinstance(value, SourceTypeParameterSyntax):
            if value.node_id in node_map:
                raise ValueError("type parameter identity collides with a source node")
            expected_origin = (_type_parameter_initial_origin(value.keyword_clause)
                               or _type_parameter_initial_origin(value.value))
            if (value.node_id.structural_path != ("type-parameter",)
                    or expected_origin is None or value.node_id.origin != expected_origin):
                raise ValueError("type parameter identity disagrees with its first source owner")
            if inherited_guard is not None and not _same_guard(
                    arena, value.source_guard, inherited_guard):
                raise ValueError("type parameter guard differs from its owning syntax")
            if arena.satisfiable(value.source_guard) is Proof.NO:
                raise ValueError("type parameter guard is impossible")
            if isinstance(value.keyword_clause, SourceFieldValueChoice):
                _validate_type_parameter_keyword_choice(value.keyword_clause)
            pending.append((value.value, inherited_guard))
            pending.append((value.keyword_clause, inherited_guard))
        elif isinstance(value, SourceTypeParameterKeywordSyntax):
            pending.append((value.equals, inherited_guard))
            pending.append((value.name, inherited_guard))
        elif isinstance(value, SourceTypeParameterMarkerSyntax):
            pending.append((value.token, inherited_guard))
        elif isinstance(value, SourceChoice):
            guards = tuple(alternative.guard for alternative in value.alternatives)
            if not guards:
                raise ValueError("SourceChoice has no alternatives")
            if any(arena.disjoint(guards[left], guards[right]) is not Proof.YES
                   for left in range(len(guards))
                   for right in range(left + 1, len(guards))):
                raise ValueError("SourceChoice alternatives are not proven disjoint")
            if not _same_guard(arena, value.source_guard, arena.or_(*guards)):
                raise ValueError("SourceChoice source guard differs from its alternatives")
            # A choice nested inside a dead arm carries its own impossible
            # guard as inert provenance; only a choice reached under a live
            # context must itself be satisfiable.
            context_is_dead = (inherited_guard is not None
                               and arena.satisfiable(inherited_guard) is Proof.NO)
            if (not context_is_dead
                    and arena.satisfiable(value.source_guard) is Proof.NO):
                raise ValueError("SourceChoice source guard is impossible")
            for alternative in reversed(value.alternatives):
                for item in reversed(alternative.items):
                    if isinstance(item, (SourceChild, SourceChoice)):
                        pending.append((item, alternative.guard))
        elif isinstance(value, SourceSequenceValue):
            pending.extend((sequence_item, inherited_guard)
                           for sequence_item in reversed(value.items))
        elif isinstance(value, SourceMappingValue):
            pending.extend((entry.value, inherited_guard)
                           for entry in reversed(value.entries))
        elif isinstance(value, SourceDummyArgument):
            if value.node_id in node_map:
                raise ValueError("SourceDummyArgument NodeID collides with a SourceNode")
            if not value.source_tokens or value.node_id.origin != value.source_tokens[0].origin:
                raise ValueError("SourceDummyArgument has no matching source token identity")
            path = value.node_id.structural_path
            if (len(path) != 4 or path[0] != "dummy-argument"
                    or not isinstance(path[1], int) or path[1] < 0
                    or path != source_dummy_argument_path(path[1], value.source_guard)):
                raise ValueError("SourceDummyArgument has an invalid slot identity")
            if arena.satisfiable(value.source_guard) is Proof.NO:
                raise ValueError("SourceDummyArgument has an impossible source guard")
            entries = {entry.key: entry.value.value
                       for entry in value.value.entries
                       if isinstance(entry.value, SourceScalarValue)}
            source_spelling = "".join(token.spelling for token in value.source_tokens
                                      if token.spelling.strip()).replace(" ", "").upper()
            expected_spelling = ("*" if entries.get("type") == "alt_return"
                                 else str(entries.get("name", "")).replace(" ", "").upper())
            if source_spelling != expected_spelling:
                raise ValueError("SourceDummyArgument payload disagrees with its source tokens")
            pending.append((value.value, inherited_guard))
        elif isinstance(value, SourceFieldValueChoice):
            if value.node_id in node_map:
                raise ValueError("SourceFieldValueChoice NodeID collides with a SourceNode")
            if value.node_id.origin != value.origin:
                raise ValueError("SourceFieldValueChoice identity disagrees with its origin")
            if value.node_id.structural_path != source_field_value_choice_path(
                    value.continuation_key, value.source_guard):
                raise ValueError("SourceFieldValueChoice identity disagrees with its key")
            arm_ids = tuple(alternative.arm_id for alternative in value.alternatives)
            if len(arm_ids) != len(set(arm_ids)):
                raise ValueError("SourceFieldValueChoice repeats an alternative identity")
            guards = tuple(alternative.guard for alternative in value.alternatives)
            if not guards:
                raise ValueError("SourceFieldValueChoice has no source alternatives")
            pairwise_disjoint = all(
                arena.disjoint(guards[left], guards[right]) is Proof.YES
                for left in range(len(guards))
                for right in range(left + 1, len(guards)))
            if not pairwise_disjoint:
                raise ValueError(
                    "SourceFieldValueChoice guards are not proven disjoint")
            coverage = arena.or_(*guards)
            if not _same_guard(arena, value.source_guard, coverage):
                raise ValueError(
                    "SourceFieldValueChoice arms do not cover its source guard")
            if any(arena.implies(guard, value.source_guard) is not Proof.YES
                   for guard in guards):
                raise ValueError(
                    "SourceFieldValueChoice arm escapes its source guard")
            if arena.satisfiable(value.source_guard) is Proof.NO:
                raise ValueError("SourceFieldValueChoice source guard is impossible")
            arm_origins = tuple(
                arm_id.conditional_origin if isinstance(arm_id, ArmID)
                else arm_id.invocation_origin
                if isinstance(arm_id, MacroExpansionArmID) else None
                for arm_id in arm_ids)
            if any(origin != arm_origins[0] for origin in arm_origins):
                raise ValueError("SourceFieldValueChoice arms have mixed source owners")
            for fv_alt in value.alternatives:
                assert isinstance(fv_alt, SourceFieldValueAlternative)
                if (fv_alt.source_tokens
                        and fv_alt.origin != fv_alt.source_tokens[0].origin
                        and fv_alt.origin not in
                        _leading_field_choice_origins(fv_alt.value)):
                    raise ValueError("field-value arm origin differs from its first token")
                if arena.satisfiable(fv_alt.guard) is Proof.NO:
                    raise ValueError("SourceFieldValueChoice contains an impossible guard")
                if isinstance(fv_alt.diagnostic, SourceSyntaxDiagnostic):
                    if not isinstance(fv_alt.value, NoSourceValue):
                        raise ValueError(
                            "diagnostic field-choice arm must have NoSourceValue payload")
                elif isinstance(fv_alt.diagnostic, NoSourceDiagnostic):
                    if isinstance(fv_alt.value, NoSourceValue):
                        raise ValueError(
                            "NoSourceDiagnostic field-choice arm must have parsed payload")
                else:
                    raise ValueError("field-choice arm has an invalid diagnostic tag")
            pending.extend((fv_alt.value, fv_alt.guard)
                           for fv_alt in reversed(value.alternatives))
        elif isinstance(value, SourceGuardedOrdinal):
            if value.base < 1:
                raise ValueError("SourceGuardedOrdinal base must be positive")
            by_choice: dict[tuple[str | int, ...], list[GuardID]] = {}
            for term in value.increments:
                if not term.source_choice_key or term.increment <= 0:
                    raise ValueError("SourceGuardedOrdinal has an invalid increment")
                if arena.satisfiable(term.guard) is Proof.NO:
                    raise ValueError("SourceGuardedOrdinal term guard is impossible")
                by_choice.setdefault(term.source_choice_key, []).append(term.guard)
            for term_guards in by_choice.values():
                if any(arena.disjoint(term_guards[left], term_guards[right]) is not Proof.YES
                       for left in range(len(term_guards))
                       for right in range(left + 1, len(term_guards))):
                    raise ValueError(
                        "SourceGuardedOrdinal terms overlap within a source choice")
        elif isinstance(value, SourceActual):
            if isinstance(value.value, GuardedExpressionActual):
                pending.append((value.value.choice, inherited_guard))
            else:
                if value.value.expression_node not in node_map:
                    raise ValueError("SourceActual references a missing expression node")
                expression_origin = node_map[value.value.expression_node].origin
                if isinstance(value.value, ExpressionActual) and value.actual_id.origin != expression_origin:
                    raise ValueError("expression actual identity disagrees with its expression origin")
                if isinstance(value.value, PercentValueActual) \
                        and value.actual_id.origin != value.value.introducer_origin:
                    raise ValueError("%VAL actual identity disagrees with its introducer origin")
            if value.source_ordinal < 0:
                raise ValueError("SourceActual source ordinal must be nonnegative")
        elif isinstance(value, SourceUnitBodySyntax):
            category_items = (value.specification_items + value.execution_items
                              + value.contained_units + value.source_directives)
            if len(category_items) != len(set(category_items)):
                raise ValueError("SourceUnitBody child appears in more than one phase")
            if len(value.source_order) != len(set(item.child for item in value.source_order)):
                raise ValueError("SourceUnitBody source order duplicates a child")
            guarded_items = {item.child for item in value.source_order
                             if item.phase is SourceUnitBodyPhase.GUARDED}
            if len(value.source_order) != len(category_items) + len(guarded_items):
                raise ValueError("SourceUnitBody source order does not cover every child")
            if {item.child for item in value.source_order} != (
                    set(category_items) | guarded_items):
                raise ValueError("SourceUnitBody source order disagrees with phase lists")
            phase_members = {
                SourceUnitBodyPhase.SPECIFICATION: set(value.specification_items),
                SourceUnitBodyPhase.EXECUTION: set(value.execution_items),
                SourceUnitBodyPhase.CONTAINED_UNIT: set(value.contained_units),
                SourceUnitBodyPhase.SOURCE_DIRECTIVE: set(value.source_directives),
            }
            for ordered in value.source_order:
                if ordered.phase is SourceUnitBodyPhase.GUARDED:
                    if not isinstance(ordered.child, SourceChoice):
                        raise ValueError("guarded body phase requires SourceChoice")
                    if len(ordered.alternative_phases) != len(ordered.child.alternatives):
                        raise ValueError("guarded body phases do not cover each choice arm")
                    for alternative, phase in zip(
                            ordered.child.alternatives, ordered.alternative_phases):
                        if alternative.guard != phase.guard:
                            raise ValueError("guarded body phase guard differs from choice arm")
                        if len(alternative.items) != len(phase.item_phases):
                            raise ValueError("guarded body phase does not cover arm item order")
                        for arm_item, recorded_phase in zip(
                                alternative.items, phase.item_phases):
                            if not isinstance(arm_item, (SourceChild, SourceChoice)):
                                raise ValueError(
                                    "guarded body alternative contains a non-root item")
                            actual_phase = _unit_body_phase_for_root(arm_item, node_map)
                            if recorded_phase is not actual_phase:
                                raise ValueError(
                                    "guarded body phase does not match syntax item")
                    if ordered.child in category_items:
                        raise ValueError("guarded SourceChoice duplicated in a phase list")
                else:
                    if ordered.alternative_phases:
                        raise ValueError("ordinary body item has guarded phase alternatives")
                    if ordered.child not in phase_members[ordered.phase]:
                        raise ValueError("SourceUnitBody item phase disagrees with its owner list")
                _validate_root_syntax_item(ordered.child, node_map)


def _leading_field_choice_origins(value: SourceSyntaxValue) -> set[OriginID]:
    """Return source owners represented by the first nested syntax item."""
    if isinstance(value, SourceFieldValueChoice):
        first_arm_origin = (value.alternatives[0].origin
                            if value.alternatives else value.origin)
        return {value.origin, first_arm_origin}
    if isinstance(value, SourceDummyArgument):
        return _leading_field_choice_origins(value.value)
    if isinstance(value, SourceSequenceValue):
        for item in value.items:
            if isinstance(item, NoSourceValue):
                continue
            return _leading_field_choice_origins(item)
    elif isinstance(value, SourceMappingValue):
        for entry in value.entries:
            if isinstance(entry.value, NoSourceValue):
                continue
            return _leading_field_choice_origins(entry.value)
    return set()


def _validate_root_syntax_item(item: SourceRootItem,
                               node_map: dict[NodeID, SourceNode]) -> None:
    pending: list[SourceRootItem] = [item]
    while pending:
        current = pending.pop()
        if isinstance(current, SourceChild):
            if current.node_id not in node_map:
                raise ValueError("SourceUnitBody references a missing child node")
        elif isinstance(current, SourceChoice):
            for alternative in reversed(current.alternatives):
                for child in reversed(alternative.items):
                    if not isinstance(child, (SourceChild, SourceChoice)):
                        raise ValueError("SourceUnitBody choice contains a non-root syntax item")
                    pending.append(child)


def _collect_item_actual_ids(value: SourceSyntaxValue, out: list[NodeID]) -> None:
    pending: list[SourceSyntaxValue] = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, SourceActual):
            out.append(current.actual_id)
        elif isinstance(current, SourceSequenceValue):
            pending.extend(reversed(current.items))
        elif isinstance(current, SourceMappingValue):
            for entry in reversed(current.entries):
                pending.append(entry.value)
        elif isinstance(current, SourceDummyArgument):
            pending.append(current.value)
        elif isinstance(current, SourceFieldValueChoice):
            for alternative in reversed(current.alternatives):
                pending.append(alternative.value)
        elif isinstance(current, SourceUnitBodySyntax):
            for ordered in reversed(current.source_order):
                pending.append(ordered.child)


def _source_field_identity_ids(value: SourceSyntaxValue) -> list[NodeID]:
    found: list[NodeID] = []
    pending: list[SourceSyntaxValue] = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, SourceTypeParameterSyntax):
            found.append(current.node_id)
            pending.append(current.value)
            pending.append(current.keyword_clause)
        elif isinstance(current, SourceDummyArgument):
            found.append(current.node_id)
            pending.append(current.value)
        elif isinstance(current, SourceFieldValueChoice):
            found.append(current.node_id)
            for alternative in reversed(current.alternatives):
                pending.append(alternative.value)
        elif isinstance(current, SourceSequenceValue):
            pending.extend(reversed(current.items))
        elif isinstance(current, SourceMappingValue):
            for entry in reversed(current.entries):
                pending.append(entry.value)
        elif isinstance(current, SourceTypeSelectorSyntax):
            pending.append(current.expression)
            pending.append(current.syntax)
        elif isinstance(current, SourceTypeSelectorSiteSyntax):
            pending.append(current.selector)
    return found


def source_program_to_data(program: SourceProgram) -> dict[str, object]:
    from alforce.hir.source_checkpoint import source_checkpoint_to_data
    return source_checkpoint_to_data(program)


def source_program_from_data(data: dict[str, object]) -> SourceProgram:
    from alforce.hir.source_checkpoint import source_checkpoint_from_data
    result = source_checkpoint_from_data(data, SourceProgram)
    return cast(SourceProgram, result)
