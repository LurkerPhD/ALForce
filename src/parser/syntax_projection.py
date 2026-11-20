"""One-way projection from immutable parser values to ordinary AST nodes."""

from __future__ import annotations

from typing import Any, cast

from src.ast_nodes import (
    ArrayConstructor,
    ArrayRef,
    ASTNode,
    BinaryOp,
    Declaration,
    FunctionCall,
    Identifier,
    ImpliedDo,
    Literal,
    MemberAccess,
    SubstringRef,
    UnaryOp,
)
from src.hir.source_model import SOURCE_AST_FIELD_REGISTRY, SourceSyntaxClass
from src.lexer.lexer import TokenKind
from src.parser.production_values import (
    ActualArgumentProductionResult,
    ExpressionProductionResult,
    NamedCharacterKindPrefix,
    NamedKindSuffix,
    NoKindSuffix,
    NumericCharacterKindPrefix,
    NumericKindSuffix,
    SyntaxAbsent,
    SyntaxActualArgumentSequence,
    SyntaxBuildValue,
    SyntaxChoice,
    SyntaxNameSyntax,
    SyntaxNode,
    SyntaxScalar,
    SyntaxSequence,
    SyntaxTokenValue,
    ProductionPortValue,
    SelectorProductionResult,
)


class SyntaxProjectionError(ValueError):
    """The build value cannot be represented as one ordinary AST value."""


def _is_bare_inquiry_call(value: Any, allowed_names: tuple[str, ...]) -> bool:
    return (
        isinstance(value, FunctionCall)
        and (value.name or "").upper() in allowed_names
        and not value.keyword_args
        and len(value.args) == 1
        and isinstance(value.args[0], Identifier)
        and not getattr(value, "parenthesized", False)
    )


def _apply_kind_selector(kwargs: dict[str, Any], value: Any) -> None:
    if isinstance(value, Literal) and value.lit_type == "INTEGER":
        kwargs["kind"] = int(value.value)
        kwargs["kind_name"] = ""
        kwargs["kind_inquiry"] = ""
        kwargs["kind_expr"] = None
    elif isinstance(value, Identifier):
        kwargs["kind"] = 0
        kwargs["kind_name"] = value.name
        kwargs["kind_inquiry"] = ""
        kwargs["kind_expr"] = None
    elif _is_bare_inquiry_call(value, ("KIND", "LEN")):
        kwargs["kind"] = 0
        kwargs["kind_name"] = value.args[0].name
        kwargs["kind_inquiry"] = value.name.upper()
        kwargs["kind_expr"] = None
    else:
        kwargs["kind"] = 0
        kwargs["kind_name"] = ""
        kwargs["kind_inquiry"] = ""
        kwargs["kind_expr"] = value


def _length_selector_marker(selector: Any) -> str:
    if isinstance(selector, SelectorProductionResult) and isinstance(
            selector.syntax, SyntaxSequence):
        for item in selector.syntax.items:
            if (isinstance(item, SyntaxSequence) and len(item.items) == 1
                    and isinstance(item.items[0], SyntaxTokenValue)
                    and item.items[0].value in ("*", ":")):
                return item.items[0].value
    return ""


def _apply_length_selector(
    kwargs: dict[str, Any], raw_selector: Any, len_value: Any, kind_value: Any,
) -> None:
    if kind_value is not None:
        _apply_kind_selector(kwargs, kind_value)
    if len_value is None:
        marker = _length_selector_marker(raw_selector)
        if marker == "*":
            kwargs["length"] = -1
            kwargs["length_name"] = ""
            kwargs["length_inquiry"] = False
            kwargs["length_expr"] = None
            kwargs["length_deferred"] = False
        elif marker == ":":
            kwargs["length"] = 0
            kwargs["length_name"] = ""
            kwargs["length_inquiry"] = False
            kwargs["length_expr"] = None
            kwargs["length_deferred"] = True
        return
    kwargs["length_specified"] = True
    kwargs["length_deferred"] = False
    if isinstance(len_value, Literal) and len_value.lit_type == "INTEGER":
        kwargs["length"] = int(len_value.value)
        kwargs["length_name"] = ""
        kwargs["length_inquiry"] = False
        kwargs["length_expr"] = None
    elif isinstance(len_value, Identifier):
        kwargs["length"] = 0
        kwargs["length_name"] = len_value.name
        kwargs["length_inquiry"] = False
        kwargs["length_expr"] = None
    elif _is_bare_inquiry_call(len_value, ("LEN",)):
        kwargs["length"] = 0
        kwargs["length_name"] = len_value.args[0].name
        kwargs["length_inquiry"] = True
        kwargs["length_expr"] = None
    else:
        kwargs["length"] = 0
        kwargs["length_name"] = ""
        kwargs["length_inquiry"] = False
        kwargs["length_expr"] = len_value


_AST_NODE_TYPES: dict[SourceSyntaxClass, type[ASTNode]] = {
    SourceSyntaxClass.ARRAYCONSTRUCTOR: ArrayConstructor,
    SourceSyntaxClass.ARRAYREF: ArrayRef,
    SourceSyntaxClass.BINARYOP: BinaryOp,
    SourceSyntaxClass.DECLARATION: Declaration,
    SourceSyntaxClass.FUNCTIONCALL: FunctionCall,
    SourceSyntaxClass.IDENTIFIER: Identifier,
    SourceSyntaxClass.IMPLIEDDO: ImpliedDo,
    SourceSyntaxClass.LITERAL: Literal,
    SourceSyntaxClass.MEMBERACCESS: MemberAccess,
    SourceSyntaxClass.SUBSTRINGREF: SubstringRef,
    SourceSyntaxClass.UNARYOP: UnaryOp,
}

_AST_FIELDS: dict[SourceSyntaxClass, frozenset[str]] = {
    SourceSyntaxClass.ARRAYCONSTRUCTOR: frozenset({"values", "type_spec"}),
    SourceSyntaxClass.ARRAYREF: frozenset({"name", "indices"}),
    SourceSyntaxClass.BINARYOP: frozenset({"op", "left", "right"}),
    SourceSyntaxClass.DECLARATION: frozenset(
        SOURCE_AST_FIELD_REGISTRY[SourceSyntaxClass.DECLARATION]
    ) - frozenset({"node_type", "line", "col", "source_file", "label"}),
    SourceSyntaxClass.FUNCTIONCALL: frozenset({
        "name", "args", "is_intrinsic", "keyword_args", "paren_args",
    }),
    SourceSyntaxClass.IDENTIFIER: frozenset({"name"}),
    SourceSyntaxClass.IMPLIEDDO: frozenset({"body", "var", "start", "end", "step"}),
    SourceSyntaxClass.LITERAL: frozenset({
        "value", "lit_type", "raw", "kind", "kind_name",
    }),
    SourceSyntaxClass.MEMBERACCESS: frozenset({"target", "member"}),
    SourceSyntaxClass.SUBSTRINGREF: frozenset({"target", "start", "end"}),
    SourceSyntaxClass.UNARYOP: frozenset({"op", "operand"}),
}

_AST_LOCATION_FIELDS = frozenset({"line", "col", "source_file", "label"})


def project_syntax(value: SyntaxBuildValue) -> Any:
    """Project one concrete syntax result; guarded choices require a caller split."""
    return _project_value(value)


def project_production_result(value: ProductionPortValue) -> Any:
    """Project a registered production return value for an ordinary caller."""
    if type(value) is ExpressionProductionResult:
        return project_syntax(value.expression)
    if type(value) is ActualArgumentProductionResult:
        keyword = (
            value.keyword.token.value
            if isinstance(value.keyword, SyntaxNameSyntax) else None
        )
        return project_syntax(value.expression), keyword, value.parenthesized
    if type(value) is SelectorProductionResult:
        return project_syntax(value.syntax), project_syntax(value.expression)
    if type(value) in (
            ExpressionProductionResult, ActualArgumentProductionResult,
            SelectorProductionResult):
        raise TypeError("unregistered production port result reached projection")
    return project_syntax(cast(SyntaxBuildValue, value))


def _project_value(
    value: SyntaxBuildValue, *, allow_nested_choice: bool = False,
) -> ASTNode | Any | None:
    work: list[tuple[SyntaxBuildValue | SelectorProductionResult, bool, bool, Any]] = [
        (value, allow_nested_choice, False, None),
    ]
    results: list[Any] = []
    while work:
        current, allow_choice, finishing, frame = work.pop()
        if finishing:
            kind, count, metadata = frame
            children = results[-count:] if count else []
            if count:
                del results[-count:]
            if kind == "sequence":
                projected: Any = children
            elif kind == "selector":
                projected = children[0]
            elif kind == "actuals":
                actuals = cast(SyntaxActualArgumentSequence, current)
                keywords = [
                    [item.keyword.token.value, index]
                    for index, item in enumerate(actuals.items)
                    if isinstance(item.keyword, SyntaxNameSyntax)
                ]
                parens = [index for index, item in enumerate(actuals.items)
                          if item.parenthesized]
                projected = children, keywords, parens
            elif kind == "member-array-ref":
                fields, keyword_is_actuals = metadata
                target, member, indices, keyword_value = children
                if type(fields["keyword_args"]) is SyntaxAbsent:
                    keywords = []
                elif keyword_is_actuals:
                    keyword_values, keyword_positions, _ = keyword_value
                    keywords = [[name, len(indices) + position]
                                for name, position in keyword_positions]
                    indices = [*indices, *keyword_values]
                else:
                    raise SyntaxProjectionError(
                        "MemberArrayRef keyword args are not typed actuals")
                projected = {
                    "__type__": "MemberArrayRef",
                    "target": target,
                    "member": str(member).lower(),
                    "indices": indices,
                }
                if keywords:
                    projected["keyword_args"] = keywords
            else:
                node, fields, node_type, keys, complex_value = metadata
                kwargs: dict[str, Any] = {}
                kind_selector_value: Any = None
                length_selector_args: tuple[Any, Any, Any] | None = None
                for key, child in zip(keys, children):
                    if key == "kind_selector":
                        if child is not None:
                            kind_selector_value = child
                    elif key == "length_selector":
                        if not isinstance(child, list) or len(child) != 2:
                            raise SyntaxProjectionError("character selector lost its value ports")
                        length_selector_args = (fields[key], child[0], child[1])
                    elif (node.syntax_class is SourceSyntaxClass.FUNCTIONCALL
                            and key == "args"
                            and type(fields[key]) is SyntaxActualArgumentSequence):
                        args, keywords, parens = child
                        kwargs[key] = args
                        kwargs["keyword_args"] = keywords
                        kwargs["paren_args"] = parens
                    elif key == "value" and complex_value:
                        kwargs[key] = tuple(child)
                    else:
                        kwargs[key] = child
                if kind_selector_value is not None:
                    _apply_kind_selector(kwargs, kind_selector_value)
                if length_selector_args is not None:
                    _apply_length_selector(kwargs, *length_selector_args)
                if node.syntax_class is SourceSyntaxClass.LITERAL:
                    _project_literal_kind(fields, kwargs)
                if (node.syntax_class is SourceSyntaxClass.DECLARATION
                        and node.projection_source_file):
                    kwargs["source_file"] = node.projection_source_file
                projected = node_type(**kwargs)
                if "parenthesized" in fields:
                    marker = fields["parenthesized"]
                    if type(marker) is not SyntaxScalar or type(marker.value) is not bool:
                        raise SyntaxProjectionError(
                            "parenthesized marker must be a concrete boolean")
                    projected.__dict__["parenthesized"] = marker.value
            results.append(projected)
            continue

        if type(current) is SelectorProductionResult:
            work.append((current, allow_choice, True, ("selector", 1, None)))
            work.append((current.expression, allow_choice, False, None))
        elif type(current) is SyntaxAbsent:
            results.append(None)
        elif type(current) is SyntaxScalar:
            results.append(current.value)
        elif type(current) is SyntaxTokenValue:
            results.append(current.value)
        elif type(current) is SyntaxNameSyntax:
            results.append(current.token.value.lower()
                           if current.token.kind is TokenKind.KEYWORD
                           else current.token.value)
        elif type(current) is SyntaxChoice:
            if not allow_choice:
                raise SyntaxProjectionError(
                    "a guarded syntax choice must be split before ordinary AST projection")
            results.append(current)
        elif type(current) in (
                NoKindSuffix, NumericKindSuffix, NamedKindSuffix,
                NumericCharacterKindPrefix, NamedCharacterKindPrefix):
            raise SyntaxProjectionError(
                "literal kind syntax is only projectable through its owning Literal")
        elif type(current) is SyntaxSequence:
            work.append((current, allow_choice, True,
                         ("sequence", len(current.items), None)))
            work.extend((item, allow_choice, False, None)
                        for item in reversed(current.items))
        elif type(current) is SyntaxActualArgumentSequence:
            work.append((current, allow_choice, True,
                         ("actuals", len(current.items), None)))
            work.extend((item.expression, allow_choice, False, None)
                        for item in reversed(current.items))
        elif type(current) is SyntaxNode:
            if current.syntax_class is SourceSyntaxClass.MEMBERARRAYREF:
                fields = {field.key: field.value for field in current.fields}
                expected = ("target", "member", "indices", "keyword_args")
                actual = tuple(field.key for field in current.fields)
                if actual not in (expected, (*expected, "parenthesized")):
                    raise SyntaxProjectionError(
                        "MemberArrayRef fields differ from its closed schema")
                if "parenthesized" in fields:
                    marker = fields["parenthesized"]
                    if type(marker) is not SyntaxScalar or marker.value is not True:
                        raise SyntaxProjectionError(
                            "MemberArrayRef parenthesized marker must be true")
                keys = expected
                keyword_is_actuals = type(
                    fields["keyword_args"]) is SyntaxActualArgumentSequence
                work.append((current, allow_choice, True,
                             ("member-array-ref", len(keys),
                              (fields, keyword_is_actuals))))
                work.extend((fields[key], False, False, None)
                            for key in reversed(keys))
            else:
                node_type = _AST_NODE_TYPES.get(current.syntax_class)
                if node_type is None:
                    raise SyntaxProjectionError(
                        f"{current.syntax_class.value} has no ordinary AST projection")
                fields = {field.key: field.value for field in current.fields}
                allowed = (_AST_FIELDS[current.syntax_class]
                           | _AST_LOCATION_FIELDS | {"parenthesized"})
                if current.syntax_class is SourceSyntaxClass.DECLARATION:
                    allowed |= {"kind_selector", "length_selector", "derived_name",
                                "type_parameters"}
                if current.syntax_class is SourceSyntaxClass.LITERAL:
                    allowed |= {"kind_syntax", "character_kind_prefix"}
                unknown = fields.keys() - allowed
                if unknown:
                    raise SyntaxProjectionError(
                        f"{current.syntax_class.value} has unprojectable fields: "
                        f"{sorted(unknown)}")
                projection_fields = _AST_FIELDS[current.syntax_class] | _AST_LOCATION_FIELDS
                if current.syntax_class is SourceSyntaxClass.DECLARATION:
                    projection_fields |= {"kind_selector", "length_selector"}
                keys = tuple(key for key in projection_fields if key in fields)
                literal_type = fields.get("lit_type")
                literal_value = fields.get("value")
                complex_value = (
                    current.syntax_class is SourceSyntaxClass.LITERAL
                    and type(literal_type) is SyntaxScalar
                    and literal_type.value in ("COMPLEX", "DOUBLE_COMPLEX")
                    and type(literal_value) is SyntaxSequence)
                work.append((current, allow_choice, True,
                             ("node", len(keys),
                              (current, fields, node_type, keys, complex_value))))
                for key in reversed(keys):
                    child = fields[key]
                    child_allow_choice = not (
                        current.syntax_class is SourceSyntaxClass.FUNCTIONCALL
                        and key == "args"
                        and type(child) is SyntaxActualArgumentSequence)
                    if key == "value" and complex_value:
                        child_allow_choice = False
                    work.append((child, child_allow_choice, False, None))
        else:
            raise TypeError("unregistered syntax value reached AST projection")
    if len(results) != 1:
        raise RuntimeError("iterative syntax projection left unmatched results")
    return results[0]


def _project_actual_arguments(
    value: SyntaxActualArgumentSequence,
) -> tuple[list[Any], list[list[Any]], list[int]]:
    expressions = [project_syntax(item.expression) for item in value.items]
    keyword_args = [
        [item.keyword.token.value, index]
        for index, item in enumerate(value.items)
        if isinstance(item.keyword, SyntaxNameSyntax)
    ]
    paren_args = [
        index for index, item in enumerate(value.items) if item.parenthesized
    ]
    return expressions, keyword_args, paren_args


def _project_literal_kind(
    fields: dict[str, SyntaxBuildValue],
    kwargs: dict[str, Any],
) -> None:
    kind_syntax = fields.get("kind_syntax", NoKindSuffix())
    character_prefix = fields.get("character_kind_prefix", NoKindSuffix())
    if type(kind_syntax) is not NoKindSuffix and type(character_prefix) is not NoKindSuffix:
        raise SyntaxProjectionError("literal cannot have both a kind suffix and prefix")
    syntax = character_prefix if type(character_prefix) is not NoKindSuffix else kind_syntax
    if type(syntax) is NoKindSuffix:
        return
    if isinstance(syntax, (NumericKindSuffix, NumericCharacterKindPrefix)):
        token = syntax.token
        if not token.value.isdecimal():
            raise SyntaxProjectionError("numeric kind syntax does not contain decimal digits")
        kwargs["kind"] = int(token.value)
        kwargs["kind_name"] = ""
        literal_type = fields.get("lit_type")
        if (isinstance(syntax, NumericKindSuffix)
                and isinstance(literal_type, SyntaxScalar)
                and literal_type.value in ("REAL", "DOUBLE")
                and isinstance(kwargs.get("value"), str)):
            kwargs["value"] += "_" + token.value
        return
    if isinstance(syntax, (NamedKindSuffix, NamedCharacterKindPrefix)):
        kwargs["kind"] = 0
        kwargs["kind_name"] = syntax.name.token.value.lower()
        return
    raise SyntaxProjectionError("literal kind syntax is not a registered kind form")
