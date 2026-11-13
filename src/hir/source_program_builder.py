"""Build the typed source syntax graph from guarded parser output."""

from __future__ import annotations

from dataclasses import fields, is_dataclass, replace
from enum import Enum
from typing import Any, Iterable, Mapping, cast

from src.ast_nodes import ASTNode
from src.hir.semantic_values import FileID, GuardID, NodeID, OriginID, SourceID
from src.hir.guards import GuardArena, Proof
from src.hir.source_macro_provenance import (
    macro_invocation_key, validate_macro_invocations, canonical_normalized_dag,
    validate_token_dag_sequence,
)
from src.hir.source_model import (
    ActualKeywordToken, ExpressionActual, NoActualKeyword,
    ArmID, GuardDomainSnapshot, MacroExpansionArmID, PercentValueActual,
    SourceActual, SourceAlternative, SourceAlternativeID, SourceChild, SourceChoice,
    SourceConditionalArmEvent, SourceEventBundle, SourceField, SourceFieldName,
    SourceDummyArgument, SourceSyntaxDiagnostic,
    SourceFieldValueAlternative, SourceFieldValueChoice,
    SourceFile, SourceMappingEntry,
    SourceMappingValue, SourceNode, SourceNodeKind, SourceProgram,
    NoSourceDiagnostic, NoSourceValue, SourceRootItem, SourceScalarValue,
    SourceSequenceValue, SourceSyntaxClass,
    SourceNameSyntax, SourceLiteralKindSyntax, SourceLiteralKindSite,
    SourceLiteralKindForm, SourceTokenSlice,
    SourceGuardedOrdinal, SourceGuardedOrdinalTerm,
    SourceActualValue,
    source_field_value_choice_path, macro_expansion_choice_key,
    source_dummy_argument_path,
    SourceUnitBodyAlternativePhase, SourceUnitBodyItem,
    SourceUnitBodyPhase, SourceUnitBodySyntax,
    SourceSyntaxValue, SourceToken, SourceTokenDAG, SOURCE_AST_FIELD_REGISTRY,
    SOURCE_AST_DYNAMIC_FIELD_REGISTRY, SOURCE_PROGRAM_NODE_FIELD_REGISTRY,
    validate_source_node_schema,
)
from src.parser.production_values import (
    ActualArgumentProductionResult, ExpressionProductionResult,
    NamedCharacterKindPrefix, NamedKindSuffix, NoKindSuffix,
    NumericCharacterKindPrefix, NumericKindSuffix, ProductionPortValue,
    SelectorProductionResult, SyntaxAbsent, SyntaxChoice,
    SyntaxActualArgumentSequence,
    SyntaxNameSyntax, SyntaxNode, SyntaxScalar, SyntaxSequence,
    SyntaxTokenValue,
    NativeSyntaxProgram,
)
from src.parser.guarded import (
    GuardedSyntaxAlternative, GuardedSyntaxChoice, GuardedSyntaxItem,
    GuardedSyntaxProgram,
)


_UNIT_CLASSES = frozenset({"Program", "Subroutine", "Function", "BlockData", "Module", "Submodule"})
_TYPE_CLASSES = frozenset({"FortranType", "ScalarType", "CharacterType", "ArrayType", "DerivedType", "TypeDeclaration", "StructureDeclaration", "TypeMember", "TypeBoundProcedure"})
_EXPR_CLASSES = frozenset({"BinaryOp", "UnaryOp", "Literal", "Identifier", "ArrayRef", "SubstringRef", "MemberAccess", "MemberArrayRef", "FunctionCall", "ArrayConstructor", "ImpliedDo"})
_CONSTRUCT_CLASSES = frozenset({"IfBlock", "BlockConstruct", "AssociateConstruct", "DoLoop", "SelectCase", "SelectType", "WhereConstruct", "ForallConstruct"})
_SPECIFICATION_CLASSES = frozenset({
    "Declaration", "UseStmt", "DataStmt", "TypeDeclaration",
    "StructureDeclaration", "InterfaceBlock",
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


def _node_kind(syntax_class: SourceSyntaxClass) -> SourceNodeKind:
    name = syntax_class.value
    if name in _UNIT_CLASSES:
        return SourceNodeKind.PROGRAM_UNIT
    if name == "Declaration":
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
    if isinstance(item, SourceChild):
        node = node_map.get(item.node_id)
        if node is None:
            raise ValueError("SourceUnitBody references a missing child node")
        return _unit_body_phase_for_class_name(node.syntax_class.value)
    phases = [
        _unit_body_phase_for_root(child, node_map)
        for alternative in item.alternatives
        for child in alternative.items
        if isinstance(child, (SourceChild, SourceChoice))
    ]
    if not phases:
        return SourceUnitBodyPhase.GUARDED
    if len(set(phases)) == 1:
        return phases[0]
    return SourceUnitBodyPhase.GUARDED


def _native_syntax_values(
    values: tuple[ProductionPortValue, ...], dag: SourceTokenDAG,
    source_guard: GuardID, arena: GuardArena,
) -> tuple[tuple[SourceSyntaxValue, ...], tuple[SourceNode, ...]]:
    """Project native production records through their exact DAG token lineage.

    This is deliberately separate from the temporary AST based builder path:
    it never searches by spelling or source coordinates and never chooses an
    arm from a guarded choice.
    """
    original_tokens = tuple(_tokens(dag.items))
    original_ids = {id(token) for token in original_tokens}
    nodes: dict[NodeID, SourceNode] = {}
    choice_index = _choice_index(dag.items)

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
        if last.end >= len(last.token.spelling) or last.token.spelling[last.end] != "_":
            raise ValueError("character kind prefix has no source underscore")
        edge = SourceTokenSlice(last.token, last.end, last.end + 1)
        return (*parts, edge)

    def name_value(value: SyntaxNameSyntax) -> SourceNameSyntax:
        parts = slices(value.token)
        return SourceNameSyntax(value.token.value, parts)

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

        def visit(item: ProductionPortValue) -> None:
            if isinstance(item, SyntaxNode):
                found.extend(item.source_tokens)
                for field in item.fields:
                    visit(field.value)
            elif isinstance(item, SyntaxTokenValue):
                for part in item.source_slices:
                    found.append(part.token)
            elif isinstance(item, SyntaxNameSyntax):
                visit(item.token)
            elif isinstance(item, SyntaxSequence):
                for child in item.items:
                    visit(child)
            elif isinstance(item, SyntaxActualArgumentSequence):
                for child in item.items:
                    visit(child)
            elif isinstance(item, ActualArgumentProductionResult):
                visit(item.expression)
                if isinstance(item.keyword, SyntaxNameSyntax):
                    visit(item.keyword)
            elif isinstance(item, ExpressionProductionResult):
                visit(item.expression)
            elif isinstance(item, SelectorProductionResult):
                visit(item.syntax)
                visit(item.expression)
            elif isinstance(item, SyntaxChoice):
                for arm in item.alternatives:
                    visit(arm.value)
            elif isinstance(item, (NumericKindSuffix, NamedKindSuffix,
                                   NumericCharacterKindPrefix,
                                   NamedCharacterKindPrefix)):
                visit(item.token if isinstance(item, (NumericKindSuffix,
                                                       NumericCharacterKindPrefix))
                      else item.name)

        visit(value)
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
        for candidate in candidates:
            if len(candidate.alternatives) != len(value.alternatives):
                continue
            if arena.equivalent(value.source_guard, candidate.source_guard) is not Proof.YES:
                continue
            aligned = True
            for native_arm, source_arm in zip(
                    value.alternatives, candidate.alternatives):
                native_token_ids = {
                    id(token) for token in syntax_value_tokens(native_arm.value)}
                source_token_ids = {
                    id(token) for token in _tokens(source_arm.items)}
                if (native_arm.arm_id != source_arm.arm_id
                        or arena.equivalent(
                            native_arm.guard, source_arm.guard) is not Proof.YES
                        or not native_token_ids.issubset(source_token_ids)):
                    aligned = False
                    break
            if aligned:
                matches.append(candidate)
        if len(matches) != 1:
            raise ValueError(
                "native SyntaxChoice has no unique exact SourceTokenDAG choice owner")
        return matches[0]

    def root_items(value: SourceSyntaxValue) -> tuple[SourceRootItem, ...] | None:
        if isinstance(value, (SourceChild, SourceChoice)):
            return (value,)
        if isinstance(value, SourceSequenceValue):
            result: list[SourceRootItem] = []
            for item in value.items:
                nested = root_items(item)
                if nested is None:
                    return None
                result.extend(nested)
            return tuple(result)
        return None

    def convert_choice(
        value: SyntaxChoice, guard: GuardID, path: tuple[str | int, ...],
    ) -> SourceSyntaxValue:
        source_choice = source_choice_for(value)
        converted: list[SourceSyntaxValue] = []
        for index, arm in enumerate(value.alternatives):
            converted.append(convert(
                arm.value, arm.guard, (*path, "choice", index)))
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
                    source_arm.arm_id, source_arm.guard, child_items,
                    source_arm.diagnostic)
                for source_arm, child_items in zip(
                    source_choice.alternatives, child_alternatives))
            return SourceChoice(
                alternatives, source_choice.continuation_key,
                source_choice.source_guard)

        arm_values: list[SourceFieldValueAlternative] = []
        for source_arm, syntax_arm, converted_value in zip(
                source_choice.alternatives, value.alternatives, converted):
            exact_tokens = syntax_value_tokens(syntax_arm.value)
            owner = (exact_tokens[0].origin if exact_tokens else
                     source_arm.arm_id.conditional_origin
                     if isinstance(source_arm.arm_id, ArmID) else
                     source_arm.arm_id.invocation_origin
                     if isinstance(source_arm.arm_id, MacroExpansionArmID) else None)
            if owner is None:
                raise ValueError("native SyntaxChoice arm has no source origin owner")
            arm_values.append(SourceFieldValueAlternative(
                source_arm.arm_id, source_arm.guard, owner, exact_tokens,
                converted_value, source_arm.diagnostic))
        origin = (source_choice.alternatives[0].arm_id.conditional_origin
                  if isinstance(source_choice.alternatives[0].arm_id, ArmID) else
                  source_choice.alternatives[0].arm_id.invocation_origin
                  if isinstance(source_choice.alternatives[0].arm_id,
                                MacroExpansionArmID) else None)
        if origin is None:
            raise ValueError("native SyntaxChoice has no source origin owner")
        identity = NodeID(
            origin, source_field_value_choice_path(
                value.continuation_key, value.source_guard))
        return SourceFieldValueChoice(
            identity, origin, value.continuation_key, value.source_guard,
            tuple(arm_values))

    def convert(value: ProductionPortValue, guard: GuardID,
                path: tuple[str | int, ...]) -> SourceSyntaxValue:
        if isinstance(value, ExpressionProductionResult):
            return convert(value.expression, guard, (*path, "expression"))
        if isinstance(value, SelectorProductionResult):
            return SourceMappingValue((
                SourceMappingEntry("selector", SourceScalarValue(value.selector.value)),
                SourceMappingEntry("syntax", convert(value.syntax, guard, (*path, "syntax"))),
                SourceMappingEntry("expression", convert(value.expression, guard, (*path, "expression"))),
            ))
        if isinstance(value, ActualArgumentProductionResult):
            keyword: SourceSyntaxValue = (name_value(value.keyword)
                if isinstance(value.keyword, SyntaxNameSyntax) else NoSourceValue())
            return SourceMappingValue((
                SourceMappingEntry("expression", convert(value.expression, guard, (*path, "expression"))),
                SourceMappingEntry("keyword", keyword),
                SourceMappingEntry("parenthesized", SourceScalarValue(value.parenthesized)),
            ))
        if isinstance(value, SyntaxAbsent):
            return NoSourceValue()
        if isinstance(value, SyntaxScalar):
            return SourceScalarValue(value.value)
        if isinstance(value, SyntaxSequence):
            return SourceSequenceValue(tuple(convert(item, guard, (*path, index))
                                             for index, item in enumerate(value.items)))
        if isinstance(value, SyntaxActualArgumentSequence):
            return SourceSequenceValue(tuple(convert(item, guard, (*path, index))
                                             for index, item in enumerate(value.items)))
        if isinstance(value, SyntaxChoice):
            return convert_choice(value, guard, path)
        if isinstance(value, SyntaxTokenValue):
            parts = slices(value)
            if len(parts) == 1 and parts[0].start == 0 and parts[0].end == len(parts[0].token.spelling):
                return parts[0].token
            return SourceSequenceValue(tuple(parts))
        if isinstance(value, SyntaxNameSyntax):
            return name_value(value)
        if isinstance(value, (NoKindSuffix, NumericKindSuffix, NamedKindSuffix,
                              NumericCharacterKindPrefix, NamedCharacterKindPrefix)):
            return kind_value(value, guard)
        if isinstance(value, SyntaxNode):
            if not value.source_tokens:
                raise ValueError("native syntax node has no exact source token origin")
            if any(id(token) not in original_ids for token in value.source_tokens):
                raise ValueError("native syntax node references a token outside the supplied SourceTokenDAG")
            origin = value.source_tokens[0].origin
            node_id = NodeID(origin, ("native", value.syntax_class.value, *path))
            fields_out: list[SourceField] = []
            for field in value.fields:
                item: SourceSyntaxValue
                if (field.key == "args" and value.syntax_class in (
                        SourceSyntaxClass.CALL, SourceSyntaxClass.FUNCTIONCALL)):
                    if not isinstance(field.value, SyntaxActualArgumentSequence):
                        raise TypeError(
                            "native call actuals must use SyntaxActualArgumentSequence")
                    item = actual_sequence(
                        field.value, guard, (*path, "actuals"))
                    fields_out.append(SourceField(
                        ("actuals",), SourceFieldName.ACTUALS, (item,)))
                    continue
                if (value.syntax_class is SourceSyntaxClass.MEMBERARRAYREF
                        and field.key == "indices"):
                    if not isinstance(field.value, SyntaxSequence):
                        raise TypeError("native MemberArrayRef indices must retain SyntaxSequence")
                    item = convert(field.value, guard, (*path, "indices"))
                    assert isinstance(item, SourceSequenceValue)
                    fields_out.append(SourceField(
                        ("indices",), _field_name("indices"), (item,)))
                    continue
                if (value.syntax_class is SourceSyntaxClass.MEMBERARRAYREF
                        and field.key == "keyword_args"):
                    if isinstance(field.value, SyntaxAbsent):
                        item = NoSourceValue()
                    elif isinstance(field.value, SyntaxActualArgumentSequence):
                        item = actual_sequence(
                            field.value, guard, (*path, "keyword_args"))
                    else:
                        raise TypeError(
                            "native MemberArrayRef keyword_args must be typed actuals or absent")
                    fields_out.append(SourceField(
                        ("keyword_args",), _field_name("keyword_args"), (item,)))
                    continue
                if field.key in ("kind_syntax", "character_kind_prefix"):
                    item = kind_value(field.value, guard)
                elif (value.syntax_class is SourceSyntaxClass.IDENTIFIER
                      and field.key == "name") or (
                        value.syntax_class in (SourceSyntaxClass.CALL,
                                               SourceSyntaxClass.FUNCTIONCALL)
                        and field.key == "name"):
                    if not isinstance(field.value, SyntaxNameSyntax):
                        raise TypeError(
                            "native name field must retain SyntaxNameSyntax token lineage")
                    item = name_value(field.value)
                else:
                    item = convert(field.value, guard, (*path, field.key))
                items = item.items if isinstance(item, SourceSequenceValue) else (item,)
                fields_out.append(SourceField((field.key,), _field_name(field.key), items))
            node = SourceNode(node_id, _node_kind(value.syntax_class), origin,
                              guard, tuple(fields_out), value.syntax_class)
            if node_id in nodes:
                raise ValueError("native syntax tree repeats a structural node identity")
            nodes[node_id] = node
            return SourceChild(node_id)
        raise TypeError(f"unregistered native production value {type(value).__name__}")

    projected = tuple(convert(value, source_guard, (index,))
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
    validate_source_program(program, syntax.guard_domain)
    return program


def build_source_program(
    syntax: GuardedSyntaxProgram | NativeSyntaxProgram,
    bundle: SourceEventBundle,
    dag: SourceTokenDAG,
) -> SourceProgram:
    """Convert parser syntax nodes into a closed, guard-preserving SourceProgram.

    The parser AST is used only to establish structural nodes. Raw spelling,
    source conditions, macro epochs and include provenance remain in the
    event bundle/token DAG attached to the same SourceProgram files.
    """
    if isinstance(syntax, NativeSyntaxProgram):
        return _build_native_source_program(syntax, bundle, dag)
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
    source_tokens = tuple(_tokens(dag.items))
    token_origins = tuple(token.origin for token in source_tokens)
    proof_arena = GuardArena.from_snapshot(bundle.guard_domain)
    token_cursor = 0
    nodes: dict[NodeID, SourceNode] = {}
    choices = _choice_index(dag.items)

    def resolve_origin(value: object, inherited: OriginID | None) -> OriginID:
        nonlocal token_cursor
        line = getattr(value, "line", 0)
        col = getattr(value, "col", 0)
        syntax_name = type(value).__name__
        if not line and token_origins:
            # Several expression nodes intentionally have no parser source
            # coordinates. Resolve their first token in the already ordered
            # expansion stream; never fall back to a path/line match for
            # repeated INCLUDE occurrences.
            text = (getattr(value, "name", None)
                    or getattr(value, "raw", None)
                    or getattr(value, "value", None))
            if isinstance(text, str) and text:
                token_matches = [
                    index for index in range(token_cursor, len(source_tokens))
                    if source_tokens[index].spelling.strip().casefold()
                    == text.strip().casefold()
                ]
                if token_matches:
                    token_cursor = token_matches[0]
                    return token_origins[token_cursor]
        candidates = list(token_origins)
        if not candidates:
            candidates = list(all_origins)
        if line:
            same_line = [origin for origin in candidates
                         if origin.source_span.start_line == line]
            if same_line:
                candidates = same_line
                if col == 0 and syntax_name in _UNIT_CLASSES:
                    keyword = {
                        "Program": "program", "Subroutine": "subroutine",
                        "Function": "function", "BlockData": "block",
                        "Module": "module", "Submodule": "submodule",
                    }[syntax_name]
                    token_matches = [
                        index for index in range(token_cursor, len(source_tokens))
                        if source_tokens[index].origin.source_span.start_line == line
                        and source_tokens[index].spelling.casefold() == keyword
                    ]
                    if token_matches:
                        token_cursor = token_matches[0]
                        return source_tokens[token_cursor].origin
                if col:
                    exact = [origin for origin in candidates
                             if origin.source_span.start_column == col]
                    if exact:
                        candidates = exact
                    else:
                        candidates.sort(key=lambda origin: abs(origin.source_span.start_column - col))
                if candidates and token_origins:
                    # AST positions are mapped through the ordered, expanded
                    # source-token stream. Parser AST source_file stores the
                    # parser input path, so include expansion identity comes
                    # from token order, not a path/line/column reverse lookup.
                    token_matches = [
                        index for index in range(token_cursor, len(token_origins))
                        if token_origins[index] in candidates
                        and (col != 0 or not source_tokens[index].spelling.isspace())
                    ]
                    if token_matches:
                        token_cursor = token_matches[0]
                        return token_origins[token_cursor]
                return candidates[0]
        if inherited is not None:
            return inherited
        if candidates:
            return candidates[0]
        raise ValueError("parser syntax node has no source origin")

    def node_for(value: object, guard: GuardID, structural_path: tuple[str | int, ...], inherited: OriginID | None) -> SourceChild:
        syntax_class = _syntax_class(value)
        origin = resolve_origin(value, inherited)
        node_id = NodeID(origin, ("ast", syntax_class.value, *structural_path))
        if node_id in nodes:
            return SourceChild(node_id)
        raw_fields = _syntax_fields(value, syntax_class)
        # Install a placeholder only after recursively visiting children; the
        # source syntax is a tree, and repeated references get distinct paths.
        source_fields: list[SourceField] = []
        raw_by_name = dict(raw_fields)
        if syntax_class.value in _UNIT_SYNTAX_CLASSES:
            skip = {"body", "contains"}
        else:
            skip = set()
        if syntax_class is SourceSyntaxClass.SUBROUTINE:
            skip.add("alternate_returns")
        if syntax_class in (SourceSyntaxClass.CALL, SourceSyntaxClass.FUNCTIONCALL):
            skip.update({"args", "keyword_args", "paren_args", "by_val_args"})
        for field_name, field_value in raw_fields:
            if field_name in skip:
                if field_name == "body" and syntax_class.value in _UNIT_SYNTAX_CLASSES:
                    body = unit_body_syntax(raw_by_name.get("body", ()),
                                            raw_by_name.get("contains", ()), guard,
                                            (*structural_path, "body"), origin)
                    source_fields.append(SourceField(("body",),
                        SourceFieldName.UNIT_BODY, (body,)))
                elif field_name == "args" and syntax_class in (
                        SourceSyntaxClass.CALL, SourceSyntaxClass.FUNCTIONCALL):
                    actual_items = call_actuals(
                        raw_by_name, syntax_class, guard,
                        (*structural_path, "actuals"), origin)
                    source_fields.append(SourceField(("actuals",),
                        SourceFieldName.ACTUALS, (actual_items,)))
                continue
            if (field_name == "params" and syntax_class in (
                    SourceSyntaxClass.SUBROUTINE, SourceSyntaxClass.FUNCTION)):
                item = source_dummy_params(
                    value, field_value, syntax_class, guard,
                    (*structural_path, field_name), origin)
            else:
                item = syntax_value(field_value, guard,
                                    (*structural_path, field_name), origin)
            items = item.items if isinstance(item, SourceSequenceValue) else (item,)
            source_fields.append(SourceField((field_name,), _field_name(field_name), items))
        node = SourceNode(node_id, _node_kind(syntax_class), origin, guard,
                          tuple(source_fields), syntax_class)
        validate_source_node_schema(node)
        nodes[node_id] = node
        return SourceChild(node_id)

    def syntax_value(value: object, guard: GuardID, structural_path: tuple[str | int, ...], inherited: OriginID) -> SourceSyntaxValue:
        if isinstance(value, SourceFieldValueChoice):
            return value
        if isinstance(value, GuardedSyntaxChoice):
            return item_to_root(value, guard, structural_path, inherited)
        if value is None:
            from src.hir.source_model import NoSourceValue
            return NoSourceValue()
        if _is_syntax_node(value):
            return node_for(value, guard, structural_path, inherited)
        if isinstance(value, (list, tuple)):
            return SourceSequenceValue(tuple(
                syntax_value(item, guard, (*structural_path, index), inherited)
                for index, item in enumerate(value)))
        if isinstance(value, Mapping):
            # Parser-created expression records use the same closed class and
            # declared-field schema as dataclass AST nodes.
            if "__type__" in value:
                return node_for(value, guard, structural_path, inherited)
            return SourceMappingValue(tuple(
                SourceMappingEntry(str(key), syntax_value(item, guard,
                    (*structural_path, str(key)), inherited))
                for key, item in value.items()))
        if isinstance(value, Enum):
            value = value.value
        if isinstance(value, (str, int, float, bool)):
            return SourceScalarValue(value)
        raise TypeError(f"unregistered AST syntax payload {type(value).__name__}")

    def source_dummy_params(
        unit: object, raw_params: object, syntax_class: SourceSyntaxClass,
        guard: GuardID, path: tuple[str | int, ...], inherited: OriginID,
    ) -> SourceSequenceValue:
        if not isinstance(raw_params, (list, tuple)):
            raise TypeError("procedure dummy list must be an ordered sequence")
        keyword = ("subroutine" if syntax_class is SourceSyntaxClass.SUBROUTINE
                   else "function")
        header_groups = _dummy_header_groups(dag.items, inherited, keyword)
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
            tokens = tuple(token for token in source_group
                           if token.spelling.strip() not in ("", ","))
            if not tokens:
                raise ValueError("ordinary dummy slot has no source token")
            typed = syntax_value(raw_param, guard,
                                 (*path, ordinal, "value"), tokens[0].origin)
            if not isinstance(typed, SourceMappingValue):
                raise TypeError("ordinary dummy syntax must be a typed mapping")
            fields = list(typed.entries)
            type_value = next((entry.value for entry in fields
                               if entry.key == "type"), None)
            is_alt_return = (isinstance(type_value, SourceScalarValue)
                             and type_value.value == "alt_return")
            if is_alt_return and ordinal_terms:
                fields = [
                    SourceMappingEntry(
                        entry.key,
                        SourceGuardedOrdinal(ordinal_base + 1,
                                             tuple(ordinal_terms))
                        if entry.key == "index" else entry.value)
                    for entry in fields]
            if is_alt_return:
                ordinal_base += 1
            records.append(SourceDummyArgument(
                NodeID(tokens[0].origin,
                       source_dummy_argument_path(ordinal, guard)),
                SourceMappingValue(tuple(fields)), tokens, guard))
        return SourceSequenceValue(tuple(records))

    def root_child(value: object, guard: GuardID,
                   path: tuple[str | int, ...], inherited: OriginID) -> SourceRootItem:
        if isinstance(value, GuardedSyntaxChoice):
            return item_to_root(value, guard, path, inherited)
        child = syntax_value(value, guard, path, inherited)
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
                         path: tuple[str | int, ...], inherited: OriginID) -> SourceUnitBodySyntax:
        body_values = tuple(body) if isinstance(body, (list, tuple)) else ()
        contained_values = tuple(contains) if isinstance(contains, (list, tuple)) else ()
        spec_items: list[SourceRootItem] = []
        exec_items: list[SourceRootItem] = []
        directive_items: list[SourceRootItem] = []
        contained_items: list[SourceRootItem] = []
        ordered: list[SourceUnitBodyItem] = []
        for index, child_value in enumerate(body_values):
            phase = body_phase(child_value)
            child = root_child(child_value, guard, (*path, "body", index), inherited)
            if phase is SourceUnitBodyPhase.GUARDED:
                if not isinstance(child_value, GuardedSyntaxChoice):
                    raise ValueError("guarded phase requires a syntax choice")
                alternatives = tuple(
                    SourceUnitBodyAlternativePhase(
                        alternative.guard,
                        tuple(body_phase(arm_item)
                              for arm_item in alternative.items))
                    for alternative in child_value.alternatives)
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
            child = root_child(child_value, guard, (*path, "contains", index), inherited)
            contained_items.append(child)
            ordered.append(SourceUnitBodyItem(phase, child))
        return SourceUnitBodySyntax(tuple(spec_items), tuple(exec_items),
                                    tuple(contained_items), tuple(directive_items),
                                    tuple(ordered))

    def call_actuals(raw_fields: Mapping[str, object], syntax_class: SourceSyntaxClass,
                     guard: GuardID, path: tuple[str | int, ...],
                     inherited: OriginID) -> SourceSequenceValue:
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
            expr_value = syntax_value(expression, guard, (*path, ordinal, "expression"), inherited)
            if not isinstance(expr_value, SourceChild):
                raise TypeError("call actual expression must have a SourceNode identity")
            expression_origin = nodes[expr_value.node_id].origin
            token_index = next((index for index, token in enumerate(source_tokens)
                                if token.origin == expression_origin), None)
            prefix = _actual_prefix_tokens(source_tokens, token_index)
            keyword = _actual_keyword(prefix)
            expected_keyword = keyword_by_index.get(ordinal)
            if (expected_keyword is None) != (keyword is None):
                raise ValueError("parser keyword sidecar disagrees with source tokens")
            if expected_keyword is not None and keyword is not None \
                    and keyword.spelling.casefold() != expected_keyword.casefold():
                raise ValueError("parser keyword spelling disagrees with source token")
            actual_id_origin = expression_origin
            actual_value: SourceActualValue
            if ordinal in by_val_indices:
                introducer = _percent_val_origin(prefix)
                if introducer is None:
                    raise ValueError("%VAL sidecar has no source-token introducer")
                actual_id_origin = introducer
                actual_value = PercentValueActual(expr_value.node_id, introducer)
            else:
                actual_value = ExpressionActual(expr_value.node_id)
            actual_id = NodeID(actual_id_origin,
                               ("source-actual", *path, ordinal))
            records.append(SourceActual(
                actual_id, ordinal, keyword or NoActualKeyword(), actual_value,
                ordinal in paren_indices))
        return SourceSequenceValue(tuple(records))

    def item_to_root(item: GuardedSyntaxItem, guard: GuardID,
                     structural_path: tuple[str | int, ...], inherited: OriginID | None) -> SourceRootItem:
        if isinstance(item, GuardedSyntaxChoice):
            source_choice_candidates = choices.get(item.continuation_key, ())
            if not source_choice_candidates:
                raise ValueError(f"syntax choice {item.continuation_key!r} has no token-DAG owner")
            source_choice = source_choice_candidates.pop(0)
            if len(source_choice.alternatives) != len(item.alternatives):
                raise ValueError("parser choice alternatives differ from token-DAG alternatives")
            alternatives: list[SourceAlternative] = []
            for index, alternative in enumerate(item.alternatives):
                raw_alternative = source_choice.alternatives[index]
                alternative_items: list[SourceRootItem] = []
                for child_index, child in enumerate(alternative.items):
                    root_child = item_to_root(
                        child, alternative.guard,
                        (*structural_path, "choice", index, child_index), inherited)
                    alternative_items.append(root_child)
                alternatives.append(SourceAlternative(
                    raw_alternative.arm_id, alternative.guard,
                    tuple(alternative_items), alternative.diagnostic))
            return SourceChoice(tuple(alternatives), item.continuation_key,
                                source_choice.source_guard)
        if not is_dataclass(item) and not isinstance(item, ASTNode):
            raise TypeError(f"parser root is not registered syntax: {type(item).__name__}")
        return node_for(item, guard, structural_path, inherited)

    roots_list: list[SourceRootItem] = []
    for index, item in enumerate(syntax.items):
        roots_list.append(item_to_root(
            item, _true_guard(syntax.guard_domain), (index,), None))
        # A top-level AST item consumes source in token order. This advances
        # across repeated include expansions whose physical coordinates repeat.
        if token_origins:
            token_cursor += 1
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
    validate_source_program(program, syntax.guard_domain)
    return program


def _is_syntax_node(value: object) -> bool:
    return (is_dataclass(value) and value.__class__.__module__ == "src.ast_nodes") or (
        isinstance(value, Mapping) and "__type__" in value)


def _syntax_class(value: object) -> SourceSyntaxClass:
    name = type(value).__name__ if not isinstance(value, Mapping) else str(value["__type__"])
    try:
        return SourceSyntaxClass(name)
    except ValueError as error:
        raise ValueError(f"AST syntax class {name!r} is absent from SourceProgram registry") from error


def _syntax_fields(value: object, syntax_class: SourceSyntaxClass) -> tuple[tuple[str, object], ...]:
    expected = SOURCE_AST_FIELD_REGISTRY[syntax_class]
    dynamic = SOURCE_AST_DYNAMIC_FIELD_REGISTRY.get(syntax_class, ())
    if isinstance(value, Mapping):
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
        unexpected = extras - {"loop_name"}
        dynamic_values = {"loop_name": getattr(value, "loop_name", None)}
    elif syntax_class is SourceSyntaxClass.IOSTATEMENT:
        unexpected = set()
        dynamic_values = {"dynamic_specifiers": {key: vars(value)[key] for key in extras}}
    else:
        unexpected = extras
        dynamic_values = {}
    if unexpected:
        raise ValueError(
            f"AST dataclass {syntax_class.value} has unregistered dynamic fields: "
            f"{sorted(unexpected)}")
    return (*tuple((name, getattr(value, name)) for name in expected),
            *tuple(dynamic_values.items()))


def _dummy_header_groups(
    items: tuple[object, ...], header_origin: OriginID, keyword: str,
) -> tuple[tuple[SourceToken, ...] | SourceChoice, ...]:
    """Return source-ordered ordinary slots and guarded field slots.

    Header lookup uses the exact OriginID, descending source choices as
    needed; it never joins repeated include occurrences by physical location.
    A conditional dummy group remains one item in the returned sequence.
    """
    def find_header(sequence: tuple[object, ...]) -> tuple[tuple[object, ...], int] | None:
        for index, item in enumerate(sequence):
            if (isinstance(item, SourceToken)
                    and item.origin == header_origin
                    and item.spelling.casefold() == keyword):
                return sequence, index
            if isinstance(item, SourceChoice):
                for alternative in item.alternatives:
                    found = find_header(alternative.items)
                    if found is not None:
                        return found
        return None

    found = find_header(items)
    if found is None:
        raise ValueError("procedure header has no exact SourceToken identity")
    sequence, header_index = found
    open_index = None
    for index in range(header_index + 1, len(sequence)):
        candidate = sequence[index]
        if isinstance(candidate, SourceToken) and candidate.spelling == "(":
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
    if len(significant) < 2:
        return None
    index, equals = significant[-1]
    if equals.spelling.strip() != "=":
        return None
    name = significant[-2][1]
    spelling = name.spelling.strip()
    if not spelling or not (spelling[0].isalpha() or spelling[0] == "_"):
        return None
    if not all(char.isalnum() or char == "_" for char in spelling):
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
    for item in items:
        if isinstance(item, SourceChoice):
            result.setdefault(item.continuation_key, []).append(item)
            for alternative in item.alternatives:
                nested = _choice_index(alternative.items)
                for key, choices in nested.items():
                    result.setdefault(key, []).extend(choices)
    return result


def _root_origin_files(item: SourceRootItem,
                       node_map: Mapping[NodeID, SourceNode]) -> set[object]:
    if isinstance(item, SourceChild):
        return {node_map[item.node_id].origin.file_id}
    result: set[object] = set()
    for alternative in item.alternatives:
        for child in alternative.items:
            if isinstance(child, (SourceChild, SourceChoice)):
                result.update(_root_origin_files(child, node_map))
            else:
                raise ValueError("SourceChoice root contains a non-syntax item")
    return result


def _conditional_arm_owners(files: tuple[SourceFile, ...]) -> dict[ArmID, FileID]:
    return {
        event.payload.arm_id: event.origin.file_id
        for source_file in files for event in source_file.events
        if isinstance(event.payload, SourceConditionalArmEvent)
    }


def _root_item_owner(item: SourceRootItem,
                     node_map: Mapping[NodeID, SourceNode],
                     arm_owners: Mapping[ArmID, FileID]) -> FileID:
    if isinstance(item, SourceChild):
        return node_map[item.node_id].origin.file_id
    def owner_for_arm(arm_id: SourceAlternativeID) -> FileID | None:
        if isinstance(arm_id, MacroExpansionArmID):
            return arm_id.invocation_origin.file_id
        return arm_owners.get(arm_id)

    owners = [owner_for_arm(alternative.arm_id)
              for alternative in item.alternatives]
    if not owners or any(owner is None for owner in owners):
        raise ValueError(
            "SourceChoice has an alternative without a source conditional event owner")
    unique_owners = set(owners)
    if len(unique_owners) != 1:
        raise ValueError("SourceChoice alternatives have different source-file owners")
    return next(iter(unique_owners))


def _true_guard(snapshot: GuardDomainSnapshot) -> GuardID:
    arena = __import__("src.hir.guards", fromlist=["GuardArena"]).GuardArena.from_snapshot(snapshot)
    return arena.true()


def validate_source_program(program: SourceProgram, guard_domain: GuardDomainSnapshot) -> None:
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
    visited_actual_nodes: set[NodeID] = set()
    arena = GuardArena.from_snapshot(guard_domain)
    token_epochs: dict[OriginID, Any] = {}
    macro_arms = validate_macro_invocations(
        program.files, program.macro_epochs, program.macro_invocations, arena, token_epochs)
    canonical_dag = canonical_normalized_dag(SourceEventBundle(
        program.source_id, program.files, program.macro_epochs,
        program.diagnostics, program.guard_domain), program.normalization)
    if canonical_dag.macro_invocations != program.macro_invocations:
        raise ValueError("source syntax macro invocations differ from independent source provenance")
    canonical_tokens = frozenset(_tokens(canonical_dag.items))
    conditional_arms: dict[OriginID, list[tuple[ArmID, GuardID]]] = {}
    for source_file in program.files:
        for event in source_file.events:
            if isinstance(event.payload, SourceConditionalArmEvent):
                arm_id = event.payload.arm_id
                conditional_arms.setdefault(
                    arm_id.conditional_origin, []).append((arm_id, event.guard))
    for node in program.nodes:
        validate_source_node_schema(node)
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
                _validate_syntax_value(item, node_map, arena, node.source_guard)
                for token in _field_source_tokens(item):
                    if token_epochs.get(token.origin) != token.macro_epoch:
                        raise ValueError("source syntax token epoch differs from its independent source provenance")
                    if token not in canonical_tokens:
                        raise ValueError("source syntax token differs from its independent normalized source")
                field_value_ids.extend(_source_field_identity_ids(item))
            if (source_field.field_key == ("params",)
                    and node.syntax_class in (SourceSyntaxClass.SUBROUTINE,
                                              SourceSyntaxClass.FUNCTION)):
                _validate_dummy_ordinal_context(source_field.items, arena)
    for node_id in node_ids:
        if node_id not in visited_actual_nodes:
            actual_ids.extend(_source_actual_ids(
                SourceChild(node_id), node_map, visited_actual_nodes))
    if len(actual_ids) != len(set(actual_ids)):
        raise ValueError("SourceProgram has duplicate SourceActual NodeID")
    if set(actual_ids) & set(node_map):
        raise ValueError("SourceActual NodeID collides with SourceNode NodeID")
    if len(field_value_ids) != len(set(field_value_ids)):
        raise ValueError("SourceProgram repeats a field-value syntax identity")
    if set(field_value_ids) & set(node_map):
        raise ValueError("field-value syntax identity collides with SourceNode NodeID")
    if set(field_value_ids) & set(actual_ids):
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

    def validate_provenance(value: SourceSyntaxValue, inherited_guard: GuardID) -> None:
        if isinstance(value, SourceChild):
            key = (value.node_id, inherited_guard)
            if key in visited_provenance:
                return
            visited_provenance.add(key)
            node = node_map[value.node_id]
            if arena.equivalent(node.source_guard, inherited_guard) is not Proof.YES:
                raise ValueError("source node guard differs from its independent syntax context")
            for field in node.fields:
                for item in field.items:
                    validate_provenance(item, inherited_guard)
        elif isinstance(value, (SourceFieldValueChoice, SourceChoice)):
            _validate_field_choice_provenance(
                value, conditional_arms, macro_arms, inherited_guard, arena)
            for alternative in value.alternatives:
                if isinstance(value, SourceFieldValueChoice):
                    assert isinstance(alternative, SourceFieldValueAlternative)
                    validate_provenance(alternative.value, alternative.guard)
                else:
                    assert isinstance(alternative, SourceAlternative)
                    for item in alternative.items:
                        if isinstance(item, (SourceChild, SourceChoice)):
                            validate_provenance(item, alternative.guard)
        elif isinstance(value, SourceDummyArgument):
            if arena.equivalent(value.source_guard, inherited_guard) is not Proof.YES:
                raise ValueError(
                    "dummy argument guard differs from its independent syntax context")
            validate_provenance(value.value, inherited_guard)
        elif isinstance(value, SourceSequenceValue):
            for item in value.items:
                validate_provenance(item, inherited_guard)
        elif isinstance(value, SourceMappingValue):
            for entry in value.entries:
                validate_provenance(entry.value, inherited_guard)
        elif isinstance(value, SourceUnitBodySyntax):
            for ordered in value.source_order:
                validate_provenance(ordered.child, inherited_guard)
        elif isinstance(value, SourceActual):
            validate_provenance(SourceChild(value.value.expression_node), inherited_guard)

    for file in program.files:
        for root in file.root_items:
            validate_provenance(root, arena.true())
    if {node_id for node_id, _guard in visited_provenance} != set(node_map):
        raise ValueError("SourceProgram has source nodes outside independent syntax roots")


def _field_source_tokens(value: SourceSyntaxValue) -> Iterable[SourceToken]:
    if isinstance(value, SourceToken):
        yield value
    elif isinstance(value, SourceTokenSlice):
        yield value.token
    elif isinstance(value, SourceNameSyntax):
        for part in value.source_slices:
            yield part.token
    elif isinstance(value, SourceLiteralKindSyntax):
        for part in value.source_slices:
            yield part.token
        if isinstance(value.name, SourceNameSyntax):
            yield from _field_source_tokens(value.name)
    elif isinstance(value, SourceDummyArgument):
        yield from value.source_tokens
        yield from _field_source_tokens(value.value)
    elif isinstance(value, SourceFieldValueChoice):
        for arm in value.alternatives:
            yield from arm.source_tokens
            yield from _field_source_tokens(arm.value)
    elif isinstance(value, SourceSequenceValue):
        for item in value.items:
            yield from _field_source_tokens(item)
    elif isinstance(value, SourceMappingValue):
        for entry in value.entries:
            yield from _field_source_tokens(entry.value)


def _field_value_choices(value: SourceSyntaxValue) -> Iterable[SourceFieldValueChoice]:
    if isinstance(value, SourceFieldValueChoice):
        yield value
        for alternative in value.alternatives:
            yield from _field_value_choices(alternative.value)
    elif isinstance(value, SourceDummyArgument):
        yield from _field_value_choices(value.value)
    elif isinstance(value, SourceSequenceValue):
        for item in value.items:
            yield from _field_value_choices(item)
    elif isinstance(value, SourceMappingValue):
        for entry in value.entries:
            yield from _field_value_choices(entry.value)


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
        owner = arm_ids[0].conditional_origin
        if (isinstance(choice, SourceFieldValueChoice) and choice.origin != owner) or any(
                arm_id.conditional_origin != owner
                for arm_id in arm_ids if isinstance(arm_id, ArmID)):
            raise ValueError("field-value choice has inconsistent conditional owner")
        expected = tuple(conditional_arms.get(owner, []))
        expected_by_id = dict(expected)
        actual_ids = tuple(arm_id for arm_id in arm_ids
                           if isinstance(arm_id, ArmID))
        if (not expected or len(actual_ids) != len(expected)
                or set(actual_ids) != set(expected_by_id)):
            raise ValueError(
                "field-value choice arms differ from source conditional events")
        source_domain = arena.or_(*expected_by_id.values())
        if arena.equivalent(choice.source_guard, source_domain) is not Proof.YES:
            raise ValueError(
                "field-value choice domain differs from source conditional events")
        for alternative in choice.alternatives:
            assert isinstance(alternative.arm_id, ArmID)
            if arena.equivalent(
                    alternative.guard, expected_by_id[alternative.arm_id]
            ) is not Proof.YES:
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
        macro_expected = {
            arm_id: arena.and_(guard, inherited_guard)
            for arm_id, guard in canonical.items()
            if arena.satisfiable(arena.and_(guard, inherited_guard)) is not Proof.NO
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
    if isinstance(value, SourceGuardedOrdinal):
        yield value
    elif isinstance(value, SourceDummyArgument):
        yield from _guarded_ordinals(value.value)
    elif isinstance(value, SourceSequenceValue):
        for item in value.items:
            yield from _guarded_ordinals(item)
    elif isinstance(value, SourceMappingValue):
        for entry in value.entries:
            yield from _guarded_ordinals(entry.value)
    elif isinstance(value, SourceFieldValueChoice):
        for alternative in value.alternatives:
            yield from _guarded_ordinals(alternative.value)


def _validate_root_item(
    item: SourceRootItem, node_map: dict[NodeID, SourceNode], arena: GuardArena,
) -> None:
    if isinstance(item, SourceChild):
        if item.node_id not in node_map:
            raise ValueError("SourceProgram root references a missing node")
        return
    guards = tuple(alternative.guard for alternative in item.alternatives)
    if not guards:
        raise ValueError("SourceFile root choice has no alternatives")
    if any(arena.disjoint(guards[left], guards[right]) is not Proof.YES
           for left in range(len(guards))
           for right in range(left + 1, len(guards))):
        raise ValueError("SourceFile root choice alternatives are not proven disjoint")
    coverage = arena.or_(*guards)
    if arena.equivalent(item.source_guard, coverage) is not Proof.YES:
        raise ValueError("SourceFile root choice does not cover its source guard")
    for alternative in item.alternatives:
        if arena.satisfiable(alternative.guard) is Proof.NO:
            raise ValueError("SourceFile root choice contains an impossible guard")
        for child in alternative.items:
            if isinstance(child, (SourceChild, SourceChoice)):
                _validate_root_item(child, node_map, arena)
            else:
                raise ValueError("SourceFile root choice contains a non-root item")


def _validate_syntax_value(value: SourceSyntaxValue,
                           node_map: dict[NodeID, SourceNode],
                           arena: GuardArena,
                           inherited_guard: GuardID | None = None) -> None:
    if isinstance(value, SourceChild):
        if value.node_id not in node_map:
            raise ValueError("SourceField references a missing node")
    elif isinstance(value, SourceTokenSlice):
        if value.end > len(value.token.spelling):
            raise ValueError("SourceTokenSlice exceeds its source token")
    elif isinstance(value, SourceNameSyntax):
        if not value.source_slices or "".join(part.spelling for part in value.source_slices) != value.spelling:
            raise ValueError("SourceNameSyntax does not match its exact source slices")
    elif isinstance(value, SourceLiteralKindSyntax):
        if inherited_guard is not None and arena.equivalent(
                value.source_guard, inherited_guard) is not Proof.YES:
            raise ValueError("literal kind source guard differs from its owning syntax node")
        for part in value.source_slices:
            _validate_syntax_value(part, node_map, arena, inherited_guard)
        if isinstance(value.name, SourceNameSyntax):
            _validate_syntax_value(value.name, node_map, arena, inherited_guard)
    elif isinstance(value, SourceChoice):
        guards = tuple(alternative.guard for alternative in value.alternatives)
        if not guards:
            raise ValueError("SourceChoice has no alternatives")
        if any(arena.disjoint(guards[left], guards[right]) is not Proof.YES
               for left in range(len(guards))
               for right in range(left + 1, len(guards))):
            raise ValueError("SourceChoice alternatives are not proven disjoint")
        if arena.equivalent(value.source_guard, arena.or_(*guards)) is not Proof.YES:
            raise ValueError("SourceChoice source guard differs from its alternatives")
        if arena.satisfiable(value.source_guard) is Proof.NO:
            raise ValueError("SourceChoice source guard is impossible")
        for alternative in value.alternatives:
            for item in alternative.items:
                if isinstance(item, SourceChild):
                    _validate_syntax_value(item, node_map, arena, alternative.guard)
                elif isinstance(item, SourceChoice):
                    _validate_syntax_value(item, node_map, arena, alternative.guard)
    elif isinstance(value, SourceSequenceValue):
        for sequence_item in value.items:
            _validate_syntax_value(sequence_item, node_map, arena, inherited_guard)
    elif isinstance(value, SourceMappingValue):
        for entry in value.entries:
            _validate_syntax_value(entry.value, node_map, arena, inherited_guard)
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
        _validate_syntax_value(value.value, node_map, arena, inherited_guard)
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
        if arena.equivalent(value.source_guard, coverage) is not Proof.YES:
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
        for alternative in value.alternatives:
            if (alternative.source_tokens
                    and alternative.origin != alternative.source_tokens[0].origin
                    and alternative.origin not in
                    _leading_field_choice_origins(alternative.value)):
                raise ValueError("field-value arm origin differs from its first token")
            if arena.satisfiable(alternative.guard) is Proof.NO:
                raise ValueError("SourceFieldValueChoice contains an impossible guard")
            if isinstance(alternative.diagnostic, SourceSyntaxDiagnostic):
                if not isinstance(alternative.value, NoSourceValue):
                    raise ValueError(
                        "diagnostic field-choice arm must have NoSourceValue payload")
            elif isinstance(alternative.diagnostic, NoSourceDiagnostic):
                if isinstance(alternative.value, NoSourceValue):
                    raise ValueError(
                        "NoSourceDiagnostic field-choice arm must have parsed payload")
            else:
                raise ValueError("field-choice arm has an invalid diagnostic tag")
            _validate_syntax_value(alternative.value, node_map, arena, alternative.guard)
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
    if isinstance(item, SourceChild):
        if item.node_id not in node_map:
            raise ValueError("SourceUnitBody references a missing child node")
    elif isinstance(item, SourceChoice):
        for alternative in item.alternatives:
            for child in alternative.items:
                if not isinstance(child, (SourceChild, SourceChoice)):
                    raise ValueError("SourceUnitBody choice contains a non-root syntax item")
                _validate_root_syntax_item(child, node_map)


def _source_actual_ids(value: SourceSyntaxValue,
                       node_map: Mapping[NodeID, SourceNode],
                       visited_nodes: set[NodeID]) -> list[NodeID]:
    if isinstance(value, SourceActual):
        return [value.actual_id]
    if isinstance(value, SourceChild):
        if value.node_id in visited_nodes:
            return []
        visited_nodes.add(value.node_id)
        node = node_map.get(value.node_id)
        if node is None:
            return []
        return [node_id for field in node.fields for item in field.items
                for node_id in _source_actual_ids(item, node_map, visited_nodes)]
    if isinstance(value, SourceChoice):
        return [node_id for alternative in value.alternatives
                for child in alternative.items
                if isinstance(child, (SourceChild, SourceChoice))
                for node_id in _source_actual_ids(child, node_map, visited_nodes)]
    if isinstance(value, SourceSequenceValue):
        return [node_id for item in value.items
                for node_id in _source_actual_ids(item, node_map, visited_nodes)]
    if isinstance(value, SourceMappingValue):
        return [node_id for entry in value.entries
                for node_id in _source_actual_ids(entry.value, node_map, visited_nodes)]
    if isinstance(value, SourceDummyArgument):
        return _source_actual_ids(value.value, node_map, visited_nodes)
    if isinstance(value, SourceFieldValueChoice):
        return [node_id for alternative in value.alternatives
                for node_id in _source_actual_ids(
                    alternative.value, node_map, visited_nodes)]
    if isinstance(value, SourceUnitBodySyntax):
        return [node_id for ordered in value.source_order
                for node_id in _source_actual_ids(
                    ordered.child, node_map, visited_nodes)]
    return []


def _source_field_identity_ids(value: SourceSyntaxValue) -> list[NodeID]:
    if isinstance(value, (SourceDummyArgument, SourceFieldValueChoice)):
        identity = value.node_id
        if isinstance(value, SourceDummyArgument):
            nested = _source_field_identity_ids(value.value)
        else:
            nested = [node_id for alternative in value.alternatives
                      for node_id in _source_field_identity_ids(alternative.value)]
        return [identity, *nested]
    if isinstance(value, SourceSequenceValue):
        return [node_id for item in value.items
                for node_id in _source_field_identity_ids(item)]
    if isinstance(value, SourceMappingValue):
        return [node_id for entry in value.entries
                for node_id in _source_field_identity_ids(entry.value)]
    return []


def source_program_to_data(program: SourceProgram) -> dict[str, object]:
    from src.hir.source_checkpoint import source_checkpoint_to_data
    return source_checkpoint_to_data(program)


def source_program_from_data(data: dict[str, object]) -> SourceProgram:
    from src.hir.source_checkpoint import source_checkpoint_from_data
    result = source_checkpoint_from_data(data, SourceProgram)
    return cast(SourceProgram, result)
