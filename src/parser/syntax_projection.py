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
    if type(value) is SyntaxAbsent:
        return None
    if type(value) is SyntaxScalar:
        return value.value
    if type(value) is SyntaxSequence:
        return [_project_value(item, allow_nested_choice=allow_nested_choice)
                for item in value.items]
    if type(value) is SyntaxActualArgumentSequence:
        expressions = [_project_value(
            item.expression, allow_nested_choice=allow_nested_choice)
            for item in value.items]
        keyword_args = [
            [item.keyword.token.value, index]
            for index, item in enumerate(value.items)
            if isinstance(item.keyword, SyntaxNameSyntax)
        ]
        paren_args = [
            index for index, item in enumerate(value.items) if item.parenthesized
        ]
        return expressions, keyword_args, paren_args
    if type(value) is SyntaxChoice:
        if allow_nested_choice:
            # Preserve the guarded typed value inside its ordinary AST carrier.
            # SourceProgram projection replaces the carrier through its exact
            # NativeExpressionSlot, so this object is never serialized as AST.
            return value
        raise SyntaxProjectionError(
            "a guarded syntax choice must be split before ordinary AST projection")
    if type(value) is SyntaxTokenValue:
        return value.value
    if type(value) is SyntaxNameSyntax:
        return (value.token.value.lower()
                if value.token.kind is TokenKind.KEYWORD else value.token.value)
    if type(value) in (
            NoKindSuffix, NumericKindSuffix, NamedKindSuffix,
            NumericCharacterKindPrefix, NamedCharacterKindPrefix):
        raise SyntaxProjectionError(
            "literal kind syntax is only projectable through its owning Literal")
    if type(value) is not SyntaxNode:
        raise TypeError("unregistered syntax value reached AST projection")

    if value.syntax_class is SourceSyntaxClass.MEMBERARRAYREF:
        fields = {field.key: field.value for field in value.fields}
        expected = ("target", "member", "indices", "keyword_args")
        actual = tuple(field.key for field in value.fields)
        if actual not in (expected, (*expected, "parenthesized")):
            raise SyntaxProjectionError("MemberArrayRef fields differ from its closed schema")
        if "parenthesized" in fields:
            marker = fields["parenthesized"]
            if type(marker) is not SyntaxScalar or marker.value is not True:
                raise SyntaxProjectionError("MemberArrayRef parenthesized marker must be true")
        target = _project_value(fields["target"])
        member = _project_value(fields["member"])
        indices = _project_value(fields["indices"])
        keyword_value = fields["keyword_args"]
        if type(keyword_value) is SyntaxAbsent:
            member_keyword_args: list[list[Any]] = []
        elif type(keyword_value) is SyntaxActualArgumentSequence:
            _, member_keyword_args, _ = _project_actual_arguments(keyword_value)
        else:
            raise SyntaxProjectionError("MemberArrayRef keyword args are not typed actuals")
        result: dict[str, Any] = {
            "__type__": "MemberArrayRef",
            "target": target,
            "member": str(member).lower(),
            "indices": indices,
        }
        if member_keyword_args:
            result["keyword_args"] = member_keyword_args
        return result

    node_type = _AST_NODE_TYPES.get(value.syntax_class)
    if node_type is None:
        raise SyntaxProjectionError(
            f"{value.syntax_class.value} has no ordinary AST projection")
    fields = {field.key: field.value for field in value.fields}
    allowed = _AST_FIELDS[value.syntax_class] | _AST_LOCATION_FIELDS | {"parenthesized"}
    if value.syntax_class is SourceSyntaxClass.LITERAL:
        allowed |= {"kind_syntax", "character_kind_prefix"}
    unknown = fields.keys() - allowed
    if unknown:
        raise SyntaxProjectionError(
            f"{value.syntax_class.value} has unprojectable fields: {sorted(unknown)}")

    kwargs: dict[str, Any] = {}
    for key in _AST_FIELDS[value.syntax_class] | _AST_LOCATION_FIELDS:
        if key in fields:
            if (value.syntax_class is SourceSyntaxClass.FUNCTIONCALL
                    and key == "args"
                    and type(fields[key]) is SyntaxActualArgumentSequence):
                arguments, keyword_args, paren_args = _project_actual_arguments(
                    cast(SyntaxActualArgumentSequence, fields[key]))
                kwargs[key] = arguments
                kwargs["keyword_args"] = keyword_args
                kwargs["paren_args"] = paren_args
                continue
            kwargs[key] = _project_value(fields[key], allow_nested_choice=True)
    if value.syntax_class is SourceSyntaxClass.LITERAL:
        literal_type = fields.get("lit_type")
        literal_value = fields.get("value")
        if (type(literal_type) is SyntaxScalar
                and cast(SyntaxScalar, literal_type).value
                in ("COMPLEX", "DOUBLE_COMPLEX")
                and type(literal_value) is SyntaxSequence):
            kwargs["value"] = tuple(
                _project_value(item)
                for item in cast(SyntaxSequence, literal_value).items)
        _project_literal_kind(fields, kwargs)
    projected = node_type(**kwargs)
    if "parenthesized" in fields:
        parenthesized = fields["parenthesized"]
        if type(parenthesized) is not SyntaxScalar or type(parenthesized.value) is not bool:
            raise SyntaxProjectionError("parenthesized marker must be a concrete boolean")
        projected.__dict__["parenthesized"] = parenthesized.value
    return projected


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
        return
    if isinstance(syntax, (NamedKindSuffix, NamedCharacterKindPrefix)):
        kwargs["kind"] = 0
        kwargs["kind_name"] = syntax.name.token.value.lower()
        return
    raise SyntaxProjectionError("literal kind syntax is not a registered kind form")
