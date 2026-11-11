"""Build the typed source syntax graph from guarded parser output."""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from enum import Enum
from typing import Any, Iterable, Mapping, cast

from src.ast_nodes import ASTNode
from src.hir.semantic_values import FileID, GuardID, NodeID, OriginID, SourceID
from src.hir.guards import GuardArena, Proof
from src.hir.source_model import (
    ActualKeywordToken, ExpressionActual, NoActualKeyword,
    ArmID, GuardDomainSnapshot, MacroExpansionArmID, PercentValueActual,
    SourceActual, SourceAlternative, SourceAlternativeID, SourceChild, SourceChoice,
    SourceConditionalArmEvent, SourceEventBundle, SourceField, SourceFieldName,
    SourceFile, SourceMappingEntry,
    SourceMappingValue, SourceNode, SourceNodeKind, SourceProgram,
    SourceRootItem, SourceScalarValue, SourceSequenceValue, SourceSyntaxClass,
    SourceActualValue,
    SourceUnitBodyAlternativePhase, SourceUnitBodyItem,
    SourceUnitBodyPhase, SourceUnitBodySyntax,
    SourceSyntaxValue, SourceToken, SourceTokenDAG, SOURCE_AST_FIELD_REGISTRY,
    SOURCE_AST_DYNAMIC_FIELD_REGISTRY, SOURCE_PROGRAM_NODE_FIELD_REGISTRY,
    validate_source_node_schema,
)
from src.parser.guarded import (
    GuardedSyntaxAlternative, GuardedSyntaxChoice, GuardedSyntaxItem,
    GuardedSyntaxProgram,
)


_UNIT_CLASSES = frozenset({"Program", "Subroutine", "Function", "BlockData", "Module", "Submodule"})
_TYPE_CLASSES = frozenset({"FortranType", "ScalarType", "CharacterType", "ArrayType", "DerivedType", "TypeDeclaration", "StructureDeclaration", "TypeMember", "TypeBoundProcedure"})
_EXPR_CLASSES = frozenset({"BinaryOp", "UnaryOp", "Literal", "Identifier", "ArrayRef", "SubstringRef", "MemberAccess", "FunctionCall", "ArrayConstructor", "ImpliedDo"})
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
        return SourceNodeKind.DESIGNATOR if name in {"Identifier", "ArrayRef", "SubstringRef", "MemberAccess"} else SourceNodeKind.EXPRESSION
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


def build_source_program(
    syntax: GuardedSyntaxProgram,
    bundle: SourceEventBundle,
    dag: SourceTokenDAG,
) -> SourceProgram:
    """Convert parser syntax nodes into a closed, guard-preserving SourceProgram.

    The parser AST is used only to establish structural nodes. Raw spelling,
    source conditions, macro epochs and include provenance remain in the
    event bundle/token DAG attached to the same SourceProgram files.
    """
    if syntax.source_id != bundle.source_id or dag.source_id != bundle.source_id:
        raise ValueError("source syntax, events and token DAG have different SourceID")
    if syntax.guard_domain != bundle.guard_domain or syntax.guard_domain != dag.guard_domain:
        raise ValueError("source syntax and source events have different guard domains")
    if not bundle.files:
        raise ValueError("SourceProgram requires at least one source file")

    all_origins = tuple(origin for source_file in bundle.files for origin in source_file.origins)
    source_tokens = tuple(_tokens(dag.items))
    token_origins = tuple(token.origin for token in source_tokens)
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
            item = syntax_value(field_value, guard, (*structural_path, field_name), origin)
            items = item.items if isinstance(item, SourceSequenceValue) else (item,)
            source_fields.append(SourceField((field_name,), _field_name(field_name), items))
        node = SourceNode(node_id, _node_kind(syntax_class), origin, guard,
                          tuple(source_fields), syntax_class)
        validate_source_node_schema(node)
        nodes[node_id] = node
        return SourceChild(node_id)

    def syntax_value(value: object, guard: GuardID, structural_path: tuple[str | int, ...], inherited: OriginID) -> SourceSyntaxValue:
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
            return SourceChoice(tuple(alternatives), item.continuation_key)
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
                             source_file.events, source_file.guard_domain)
                  for source_file in bundle.files)
    program = SourceProgram(
        bundle.source_id, tuple(files), tuple(nodes.values()),
        bundle.macro_epochs, bundle.diagnostics, bundle.guard_domain)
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
    if any(file.guard_domain != guard_domain for file in program.files):
        raise ValueError("SourceProgram files disagree with their shared proof domain")
    node_ids = [node.node_id for node in program.nodes]
    if len(node_ids) != len(set(node_ids)):
        raise ValueError("SourceProgram has duplicate NodeID")
    node_map = {node.node_id: node for node in program.nodes}
    actual_ids: list[NodeID] = []
    visited_actual_nodes: set[NodeID] = set()
    arena = GuardArena.from_snapshot(guard_domain)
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
                _validate_syntax_value(item, node_map)
    for node_id in node_ids:
        if node_id not in visited_actual_nodes:
            actual_ids.extend(_source_actual_ids(
                SourceChild(node_id), node_map, visited_actual_nodes))
    if len(actual_ids) != len(set(actual_ids)):
        raise ValueError("SourceProgram has duplicate SourceActual NodeID")
    if set(actual_ids) & set(node_map):
        raise ValueError("SourceActual NodeID collides with SourceNode NodeID")
    arm_owners = _conditional_arm_owners(program.files)
    for source_file in program.files:
        for root_item in source_file.root_items:
            owner = _root_item_owner(root_item, node_map, arm_owners)
            if owner != source_file.file_id:
                raise ValueError(
                    "SourceFile root item is stored under the wrong source-file owner")
            _validate_root_item(root_item, node_map, arena)


def _validate_root_item(
    item: SourceRootItem, node_map: dict[NodeID, SourceNode], arena: GuardArena,
) -> None:
    if isinstance(item, SourceChild):
        if item.node_id not in node_map:
            raise ValueError("SourceProgram root references a missing node")
        return
    guards = tuple(alternative.guard for alternative in item.alternatives)
    if len(guards) > 1 and arena.disjoint(*guards) is Proof.NO:
        raise ValueError("SourceFile root choice has overlapping alternatives")
    for alternative in item.alternatives:
        if arena.satisfiable(alternative.guard) is Proof.NO:
            raise ValueError("SourceFile root choice contains an impossible guard")
        for child in alternative.items:
            if isinstance(child, (SourceChild, SourceChoice)):
                _validate_root_item(child, node_map, arena)
            else:
                raise ValueError("SourceFile root choice contains a non-root item")


def _validate_syntax_value(value: SourceSyntaxValue, node_map: dict[NodeID, SourceNode]) -> None:
    if isinstance(value, SourceChild):
        if value.node_id not in node_map:
            raise ValueError("SourceField references a missing node")
    elif isinstance(value, SourceChoice):
        for alternative in value.alternatives:
            for item in alternative.items:
                if isinstance(item, SourceChild):
                    _validate_syntax_value(item, node_map)
                elif isinstance(item, SourceChoice):
                    _validate_syntax_value(item, node_map)
    elif isinstance(value, SourceSequenceValue):
        for sequence_item in value.items:
            _validate_syntax_value(sequence_item, node_map)
    elif isinstance(value, SourceMappingValue):
        for entry in value.entries:
            _validate_syntax_value(entry.value, node_map)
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
    if isinstance(value, SourceUnitBodySyntax):
        return [node_id for ordered in value.source_order
                for node_id in _source_actual_ids(
                    ordered.child, node_map, visited_nodes)]
    return []


def source_program_to_data(program: SourceProgram) -> dict[str, object]:
    from dataclasses import fields as data_fields, is_dataclass as data_is_dataclass

    def encode(value: object) -> object:
        if isinstance(value, Enum):
            return {"record": type(value).__name__, "value": value.value}
        if data_is_dataclass(value):
            return {"record": type(value).__name__, **{
                field.name: encode(getattr(value, field.name))
                for field in data_fields(value)}}
        if isinstance(value, tuple):
            return [encode(item) for item in value]
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        raise TypeError(f"unsupported SourceProgram value {type(value).__name__}")

    result = encode(program)
    if not isinstance(result, dict):
        raise TypeError("SourceProgram serializer produced a non-record root")
    return result


def source_program_from_data(data: dict[str, object]) -> SourceProgram:
    """Decode the closed SourceProgram graph; reject unknown syntax fields."""
    import src.hir.semantic_values as semantic_values
    import src.hir.source_model as source_model
    from typing import Union, get_args, get_origin, get_type_hints
    from types import UnionType

    record_names = (
        "SourceProgram", "SourceFile", "SourceNode", "SourceField",
        "SourceChild", "SourceChoice", "SourceAlternative", "SourceToken",
        "NoSourceDiagnostic", "SourceSyntaxDiagnostic",
        "SourceScalarValue", "SourceSequenceValue", "SourceMappingEntry",
        "SourceMappingValue", "NoSourceValue", "SourceActual",
        "NoActualKeyword", "ActualKeywordToken", "ExpressionActual",
        "PercentValueActual", "SourceUnitBodyAlternativePhase",
        "SourceUnitBodyItem", "SourceUnitBodySyntax",
        "SourceEvent",
        "SourceEventDiagnostic", "SourceTextEvent", "SourceConditionalArmEvent",
        "SourceConditionalEndEvent", "SourceMacroDefineEvent", "SourceMacroUndefEvent",
        "SourceMacroEnvironmentEvent", "SourceIncludeEvent", "MacroEpochSnapshot",
        "GuardDomainSnapshot", "GuardAtomRecord", "GuardGroupRecord",
        "GuardedMacroSlot", "GuardedMacroBinding", "SourceMacroDefinitionValue",
        "ExternalMacroDefinitionValue", "ExternalMacroUndefinedValue", "UndefinedMacroValue",
        "UnknownMacroValue", "ExternalMacroCandidate", "ExternalMacroCandidateSet",
        "MacroCandidateID", "MacroCandidateSetID", "ArmID", "MacroExpansionArmID",
    )
    semantic_names = ("SourceID", "FileID", "OriginID", "SourceSpan", "ExpansionID", "GuardID", "NodeID")
    record_types: dict[str, type] = {}
    for module, names in ((source_model, record_names), (semantic_values, semantic_names)):
        for name in names:
            record_type = getattr(module, name, None)
            if not isinstance(record_type, type) or not is_dataclass(record_type):
                raise RuntimeError(f"invalid SourceProgram codec record {name}")
            record_types[name] = record_type
    enum_types: dict[str, type[Enum]] = {}
    for name in ("SourceSyntaxClass", "SourceNodeKind", "SourceFieldName",
                 "SourceUnitBodyPhase",
                 "ConditionalArmKind", "MacroForm", "MacroCandidateSourceKind", "SourceIncludeKind"):
        enum_type = getattr(source_model, name, None)
        if not isinstance(enum_type, type) or not issubclass(enum_type, Enum):
            raise RuntimeError(f"invalid SourceProgram codec enum {name}")
        enum_types[name] = enum_type
    for name in ("EntityKind", "ScopeKind", "OperationKind", "StorageKind", "PlanFamily"):
        enum_type = getattr(semantic_values, name, None)
        if isinstance(enum_type, type) and issubclass(enum_type, Enum):
            enum_types[name] = enum_type

    def decode(value: object, expected: object) -> object:
        origin = get_origin(expected)
        args = get_args(expected)
        if origin in (Union, UnionType):
            if value is None and type(None) in args:
                return None
            if isinstance(value, dict):
                record_name = value.get("record")
                record_candidates = [candidate for candidate in args
                                     if isinstance(candidate, type)
                                     and is_dataclass(candidate)
                                     and candidate.__name__ == record_name]
                enum_candidates = [candidate for candidate in args
                                   if isinstance(candidate, type)
                                   and issubclass(candidate, Enum)
                                   and candidate.__name__ == record_name]
                if len(record_candidates) == 1:
                    return decode(value, record_candidates[0])
                if len(enum_candidates) == 1:
                    return decode(value, enum_candidates[0])
                raise ValueError(f"unregistered SourceProgram union tag {record_name!r}")
            for candidate in args:
                if isinstance(candidate, type) and type(value) is candidate and candidate in (str, int, float, bool):
                    return value
                if get_origin(candidate) is tuple and isinstance(value, list):
                    try:
                        return decode(value, candidate)
                    except (TypeError, ValueError):
                        continue
            raise ValueError("SourceProgram union value has no matching variant")
        if isinstance(expected, type) and issubclass(expected, Enum):
            if not isinstance(value, dict) or value.get("record") != expected.__name__:
                raise ValueError(f"expected tagged {expected.__name__}")
            return expected(value.get("value"))
        if origin is tuple:
            if not isinstance(value, list):
                raise ValueError("SourceProgram tuple field is not a list")
            if len(args) == 2 and args[1] is not Ellipsis:
                if len(value) != 2:
                    raise ValueError("fixed SourceProgram tuple has wrong length")
                return tuple(decode(item, item_type) for item, item_type in zip(value, args))
            item_type = args[0] if args else object
            return tuple(decode(item, item_type) for item in value)
        if isinstance(expected, type) and is_dataclass(expected):
            if not isinstance(value, dict) or value.get("record") != expected.__name__:
                raise ValueError(f"expected SourceProgram record {expected.__name__}")
            expected_fields = {field.name for field in fields(expected)}
            actual_fields = set(value) - {"record"}
            if actual_fields != expected_fields:
                raise ValueError(
                    f"malformed {expected.__name__}: missing={sorted(expected_fields - actual_fields)}, "
                    f"extra={sorted(actual_fields - expected_fields)}")
            hints = get_type_hints(expected)
            return expected(**{field.name: decode(value[field.name], hints[field.name])
                               for field in fields(expected)})
        if expected in (str, int, float, bool):
            if type(value) is not expected:
                raise ValueError(f"expected {expected.__name__} in SourceProgram")
            return value
        return value

    result = decode(data, source_model.SourceProgram)
    if not isinstance(result, SourceProgram):
        raise ValueError("SourceProgram codec returned the wrong root")
    validate_source_program(result, result.guard_domain)
    return result
