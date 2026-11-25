"""One-way projection from immutable parser values to ordinary AST nodes."""

from __future__ import annotations

from typing import Any, Callable, cast

from src.ast_nodes import (
    Allocate,
    ArithmeticIf,
    ArrayConstructor,
    ArrayRef,
    Assignment,
    AssociateConstruct,
    Association,
    ASTNode,
    BinaryOp,
    BlockConstruct,
    BlockData,
    Call,
    ComputedGoto,
    CppDirective,
    DataStmt,
    Deallocate,
    Declaration,
    DoLoop,
    ForallConstruct,
    Format,
    Function,
    FunctionCall,
    Goto,
    Identifier,
    IfBlock,
    ImpliedDo,
    ImportStmt,
    InterfaceBlock,
    IoStatement,
    Literal,
    MemberAccess,
    Module,
    NodeType,
    NullifyStmt,
    OmpDirective,
    PointerAssignment,
    Program,
    Return,
    SelectCase,
    SelectType,
    Stop,
    StructureDeclaration,
    Submodule,
    TypeBoundProcedure,
    TypeDeclaration,
    TypeMember,
    Subroutine,
    SubstringRef,
    UnaryOp,
    UseStmt,
    VariableInfo,
    WhereConstruct,
    AccessibilityStmt,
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
    StatementProductionResult,
    StatementResultKind,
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


_AST_NODE_TYPES: dict[SourceSyntaxClass, Callable[..., Any]] = {
    SourceSyntaxClass.ACCESSIBILITYSTMT: AccessibilityStmt,
    SourceSyntaxClass.ALLOCATE: Allocate,
    SourceSyntaxClass.ARITHMETICIF: ArithmeticIf,
    SourceSyntaxClass.ASTNODE: ASTNode,
    SourceSyntaxClass.ARRAYCONSTRUCTOR: ArrayConstructor,
    SourceSyntaxClass.ARRAYREF: ArrayRef,
    SourceSyntaxClass.ASSIGNMENT: Assignment,
    SourceSyntaxClass.ASSOCIATECONSTRUCT: AssociateConstruct,
    SourceSyntaxClass.ASSOCIATION: Association,
    SourceSyntaxClass.BINARYOP: BinaryOp,
    SourceSyntaxClass.BLOCKCONSTRUCT: BlockConstruct,
    SourceSyntaxClass.BLOCKDATA: BlockData,
    SourceSyntaxClass.CALL: Call,
    SourceSyntaxClass.COMPUTEDGOTO: ComputedGoto,
    SourceSyntaxClass.CPPDIRECTIVE: CppDirective,
    SourceSyntaxClass.DATASTMT: DataStmt,
    SourceSyntaxClass.DEALLOCATE: Deallocate,
    SourceSyntaxClass.DECLARATION: Declaration,
    SourceSyntaxClass.DOLOOP: DoLoop,
    SourceSyntaxClass.EQUIVALENCE: lambda **kw: {"__type__": "Equivalence", **kw},
    SourceSyntaxClass.FORALLCONSTRUCT: ForallConstruct,
    SourceSyntaxClass.FORMAT: Format,
    SourceSyntaxClass.FUNCTION: Function,
    SourceSyntaxClass.FUNCTIONCALL: FunctionCall,
    SourceSyntaxClass.GOTO: Goto,
    SourceSyntaxClass.IDENTIFIER: Identifier,
    SourceSyntaxClass.IFBLOCK: IfBlock,
    SourceSyntaxClass.IMPLIEDDO: ImpliedDo,
    SourceSyntaxClass.IMPORTSTMT: ImportStmt,
    SourceSyntaxClass.INTERFACEBLOCK: InterfaceBlock,
    SourceSyntaxClass.IOSTATEMENT: IoStatement,
    SourceSyntaxClass.LITERAL: Literal,
    SourceSyntaxClass.MEMBERACCESS: MemberAccess,
    SourceSyntaxClass.MODULE: Module,
    SourceSyntaxClass.NULLIFYSTMT: NullifyStmt,
    SourceSyntaxClass.OMPDIRECTIVE: OmpDirective,
    SourceSyntaxClass.POINTERASSIGNMENT: PointerAssignment,
    SourceSyntaxClass.POINTERSTMT: lambda **kw: {"__type__": "PointerStmt", **kw},
    SourceSyntaxClass.PROGRAM: Program,
    SourceSyntaxClass.RETURN: Return,
    SourceSyntaxClass.SELECTCASE: SelectCase,
    SourceSyntaxClass.SELECTTYPE: SelectType,
    SourceSyntaxClass.STOP: Stop,
    SourceSyntaxClass.STRUCTUREDECLARATION: StructureDeclaration,
    SourceSyntaxClass.SUBMODULE: Submodule,
    SourceSyntaxClass.SUBROUTINE: Subroutine,
    SourceSyntaxClass.SUBSTRINGREF: SubstringRef,
    SourceSyntaxClass.TYPEBOUNDPROCEDURE: TypeBoundProcedure,
    SourceSyntaxClass.TYPEDECLARATION: TypeDeclaration,
    SourceSyntaxClass.TYPEMEMBER: TypeMember,
    SourceSyntaxClass.UNARYOP: UnaryOp,
    SourceSyntaxClass.USESTMT: UseStmt,
    SourceSyntaxClass.VARIABLEINFO: VariableInfo,
    SourceSyntaxClass.WHERECONSTRUCT: WhereConstruct,
}

_AST_FIELDS: dict[SourceSyntaxClass, frozenset[str]] = {
    SourceSyntaxClass.ACCESSIBILITYSTMT: frozenset({"access", "names"}),
    SourceSyntaxClass.ALLOCATE: frozenset({"allocations", "stat_var", "source", "mold", "errmsg"}),
    SourceSyntaxClass.ARITHMETICIF: frozenset({"expression", "neg_label", "zero_label", "pos_label"}),
    SourceSyntaxClass.ASTNODE: frozenset({"node_type"}),
    SourceSyntaxClass.ARRAYCONSTRUCTOR: frozenset({"values", "type_spec"}),
    SourceSyntaxClass.ARRAYREF: frozenset({"name", "indices"}),
    SourceSyntaxClass.ASSIGNMENT: frozenset({"target", "value", "is_assign_stmt"}),
    SourceSyntaxClass.ASSOCIATECONSTRUCT: frozenset({"name", "associations", "body"}),
    SourceSyntaxClass.ASSOCIATION: frozenset({"name", "target", "selector_parenthesized"}),
    SourceSyntaxClass.BINARYOP: frozenset({"op", "left", "right"}),
    SourceSyntaxClass.BLOCKCONSTRUCT: frozenset({"name", "body"}),
    SourceSyntaxClass.BLOCKDATA: frozenset({"name", "body"}),
    SourceSyntaxClass.CALL: frozenset({
        "name", "args", "alternate_return_labels", "is_intrinsic",
        "keyword_args", "called_via", "paren_args", "by_val_args",
    }),
    SourceSyntaxClass.COMPUTEDGOTO: frozenset({"labels", "expression"}),
    SourceSyntaxClass.CPPDIRECTIVE: frozenset({"text"}),
    SourceSyntaxClass.DATASTMT: frozenset({
        "targets", "values", "groups", "target_groups", "value_groups",
    }),
    SourceSyntaxClass.DEALLOCATE: frozenset({"allocations", "stat_var", "errmsg"}),
    SourceSyntaxClass.DECLARATION: frozenset(
        SOURCE_AST_FIELD_REGISTRY[SourceSyntaxClass.DECLARATION]
    ) - frozenset({"node_type", "line", "col", "source_file", "label"}),
    SourceSyntaxClass.DOLOOP: frozenset({
        "var_name", "start", "end", "step", "body", "stmt_label",
        "is_do_while", "while_condition", "construct_name",
    }),
    SourceSyntaxClass.EQUIVALENCE: frozenset({"groups"}),
    SourceSyntaxClass.FORALLCONSTRUCT: frozenset({"indices", "mask", "body"}),
    SourceSyntaxClass.FORMAT: frozenset({"format_string", "items"}),
    SourceSyntaxClass.FUNCTION: frozenset({
        "name", "params", "body", "contains", "entries", "return_type",
        "return_kind", "is_elemental", "is_pure", "is_bind_c",
        "bind_c_name", "result_name", "module_scope",
    }),
    SourceSyntaxClass.FUNCTIONCALL: frozenset({
        "name", "args", "is_intrinsic", "keyword_args", "paren_args",
    }),
    SourceSyntaxClass.GOTO: frozenset({
        "target_label", "is_assigned", "label_variable", "allowed_labels",
    }),
    SourceSyntaxClass.IDENTIFIER: frozenset({"name"}),
    SourceSyntaxClass.IFBLOCK: frozenset({
        "condition", "then_body", "else_if_blocks", "else_body", "endif_label",
    }),
    SourceSyntaxClass.IMPLIEDDO: frozenset({"body", "var", "start", "end", "step"}),
    SourceSyntaxClass.IMPORTSTMT: frozenset({"mode", "names"}),
    SourceSyntaxClass.INTERFACEBLOCK: frozenset(
        SOURCE_AST_FIELD_REGISTRY[SourceSyntaxClass.INTERFACEBLOCK]
    ) - frozenset({"node_type", "line", "col", "source_file", "label"}),
    SourceSyntaxClass.IOSTATEMENT: frozenset(
        SOURCE_AST_FIELD_REGISTRY[SourceSyntaxClass.IOSTATEMENT]
    ) - frozenset({"node_type", "line", "col", "source_file", "label"}),
    SourceSyntaxClass.LITERAL: frozenset({
        "value", "lit_type", "raw", "kind", "kind_name",
    }),
    SourceSyntaxClass.MEMBERACCESS: frozenset({"target", "member"}),
    SourceSyntaxClass.MODULE: frozenset({
        "name", "body", "contains", "private_default", "private_names", "public_names",
    }),
    SourceSyntaxClass.NULLIFYSTMT: frozenset({"targets"}),
    SourceSyntaxClass.OMPDIRECTIVE: frozenset({"payload"}),
    SourceSyntaxClass.POINTERASSIGNMENT: frozenset({"target", "value"}),
    SourceSyntaxClass.POINTERSTMT: frozenset({"pairs"}),
    SourceSyntaxClass.PROGRAM: frozenset({"name", "body", "contains"}),
    SourceSyntaxClass.RETURN: frozenset({"alternate_index", "alternate_var"}),
    SourceSyntaxClass.SELECTCASE: frozenset({"expression", "cases", "default_body", "end_label"}),
    SourceSyntaxClass.SELECTTYPE: frozenset({"selector", "name", "branches", "default_body", "is_rank"}),
    SourceSyntaxClass.STOP: frozenset({"message", "code_expr"}),
    SourceSyntaxClass.STRUCTUREDECLARATION: frozenset({"name", "members"}),
    SourceSyntaxClass.SUBMODULE: frozenset(
        SOURCE_AST_FIELD_REGISTRY[SourceSyntaxClass.SUBMODULE]
    ) - frozenset({"node_type", "line", "col", "source_file", "label"}),
    SourceSyntaxClass.SUBROUTINE: frozenset({
        "name", "params", "body", "contains", "entries", "alternate_returns",
        "is_entry", "result_name", "is_elemental", "is_pure", "is_bind_c",
        "bind_c_name", "module_scope", "body_pos",
    }),
    SourceSyntaxClass.SUBSTRINGREF: frozenset({"target", "start", "end"}),
    SourceSyntaxClass.TYPEBOUNDPROCEDURE: frozenset(
        SOURCE_AST_FIELD_REGISTRY[SourceSyntaxClass.TYPEBOUNDPROCEDURE]
    ),
    SourceSyntaxClass.TYPEDECLARATION: frozenset(
        SOURCE_AST_FIELD_REGISTRY[SourceSyntaxClass.TYPEDECLARATION]
    ) - frozenset({"node_type", "line", "col", "source_file", "label"}),
    SourceSyntaxClass.TYPEMEMBER: frozenset(
        SOURCE_AST_FIELD_REGISTRY[SourceSyntaxClass.TYPEMEMBER]
    ),
    SourceSyntaxClass.UNARYOP: frozenset({"op", "operand"}),
    SourceSyntaxClass.USESTMT: frozenset({
        "module_name", "only_flag", "rename_pairs", "module_nature",
    }),
    SourceSyntaxClass.VARIABLEINFO: frozenset({
        "name", "dimension", "initial_value", "char_len", "fortran_type",
    }),
    SourceSyntaxClass.WHERECONSTRUCT: frozenset({"mask_expr", "body", "elsewhere_body"}),
}

_AST_LOCATION_FIELDS = frozenset({"line", "col", "source_file", "label"})


def project_syntax(value: SyntaxBuildValue) -> Any:
    """Project one concrete syntax result; guarded choices require a caller split."""
    return _project_value(value)


def project_guarded_syntax(
    value: ProductionPortValue | SyntaxBuildValue,
    *,
    choice_factory: Callable[
        [tuple[str | int, ...], tuple[tuple[Any, tuple[Any, ...]], ...]],
        Any,
    ],
    source_file: str = "",
) -> Any:
    """Project a ProductionMachine result preserving SyntaxChoice as guarded choices."""
    if type(value) is StatementProductionResult:
        if value.kind is StatementResultKind.STATEMENT_SEGMENT:
            return tuple(
                project_guarded_syntax(item, choice_factory=choice_factory, source_file=source_file)
                for item in cast(SyntaxSequence, value.value).items
            )
        if value.kind is StatementResultKind.NO_STATEMENT:
            return ()
        return _project_value(
            value.value, allow_nested_choice=True,
            choice_factory=choice_factory, source_file=source_file,
        )
    return _project_value(
        cast(SyntaxBuildValue, value),
        allow_nested_choice=True,
        choice_factory=choice_factory,
        source_file=source_file,
    )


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
    if type(value) is StatementProductionResult:
        return project_syntax(value.value)
    if type(value) in (
            ExpressionProductionResult, ActualArgumentProductionResult,
            SelectorProductionResult, StatementProductionResult):
        raise TypeError("unregistered production port result reached projection")
    return project_syntax(cast(SyntaxBuildValue, value))


def _project_value(
    value: SyntaxBuildValue,
    *,
    allow_nested_choice: bool = False,
    choice_factory: Callable[
        [tuple[str | int, ...], tuple[tuple[Any, tuple[Any, ...]], ...]],
        Any,
    ] | None = None,
    source_file: str = "",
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
                    elif (node.syntax_class in (SourceSyntaxClass.FUNCTIONCALL, SourceSyntaxClass.CALL)
                            and key == "args"
                            and type(fields[key]) is SyntaxActualArgumentSequence):
                        args, keywords, parens = child
                        kwargs[key] = args
                        kwargs["keyword_args"] = keywords
                        kwargs["paren_args"] = parens
                    elif (node.syntax_class in (SourceSyntaxClass.FUNCTIONCALL, SourceSyntaxClass.CALL)
                            and key in ("keyword_args", "paren_args")
                            and type(fields.get("args")) is SyntaxActualArgumentSequence):
                        continue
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
                if node.syntax_class is SourceSyntaxClass.ASTNODE and isinstance(
                        kwargs.get("node_type"), str):
                    nt_name = kwargs["node_type"]
                    kwargs["node_type"] = NodeType[nt_name]
                if node.syntax_class is SourceSyntaxClass.IFBLOCK and "else_if_blocks" in kwargs:
                    kwargs["else_if_blocks"] = [
                        (b[0], b[1]) for b in kwargs["else_if_blocks"]
                    ]
                if node.syntax_class is SourceSyntaxClass.SELECTCASE and "cases" in kwargs:
                    kwargs["cases"] = [
                        ([{"low": s[0], "high": s[1]} for s in c[0]], c[1])
                        for c in kwargs["cases"]
                    ]
                if node.syntax_class is SourceSyntaxClass.SELECTTYPE and "branches" in kwargs:
                    kwargs["branches"] = [
                        {
                            "guard": {
                                "kind": b[0],
                                "spec": b[1],
                                "rank": b[2],
                                "is_default": b[3],
                            },
                            "body": b[4],
                        }
                        for b in kwargs["branches"]
                    ]
                if node.syntax_class is SourceSyntaxClass.FORALLCONSTRUCT and "indices" in kwargs:
                    kwargs["indices"] = [
                        (idx[0], idx[1], idx[2], idx[3])
                        for idx in kwargs["indices"]
                    ]
                if node.syntax_class in (SourceSyntaxClass.DEALLOCATE, SourceSyntaxClass.ALLOCATE) and "allocations" in kwargs:
                    kwargs["allocations"] = [
                        {"name": a[0], "shape": a[1], "target": a[2]}
                        for a in kwargs["allocations"]
                    ]
                if node.syntax_class is SourceSyntaxClass.USESTMT and "rename_pairs" in kwargs:
                    kwargs["rename_pairs"] = [
                        (p[0], p[1]) for p in kwargs["rename_pairs"]
                    ]
                if node.syntax_class is SourceSyntaxClass.POINTERSTMT and "pairs" in kwargs:
                    kwargs["pairs"] = [
                        {"pointer": p[0], "pointee": p[1], "dims": p[2]}
                        for p in kwargs["pairs"]
                    ]
                if (node.syntax_class in (SourceSyntaxClass.SUBROUTINE, SourceSyntaxClass.FUNCTION)
                        and "params" in kwargs):
                    kwargs["params"] = [
                        {"name": p, "type": ""} if isinstance(p, str) else p
                        for p in kwargs["params"]
                    ]
                if (node.syntax_class is SourceSyntaxClass.DECLARATION
                        and node.projection_source_file):
                    kwargs["source_file"] = node.projection_source_file
                elif source_file and "source_file" not in kwargs and isinstance(node_type, type) and issubclass(node_type, ASTNode):
                    kwargs["source_file"] = source_file
                projected = node_type(**kwargs)
                if source_file and isinstance(projected, ASTNode):
                    if not projected.source_file:
                        projected.source_file = source_file
                    if not projected.line:
                        projected.line = 1
                if node.syntax_class is SourceSyntaxClass.ASTNODE:
                    if kwargs.get("node_type") is NodeType.PAUSE:
                        projected.__dict__["__type__"] = "PAUSE"
                    if "loop_name" in fields:
                        lname = fields["loop_name"]
                        if isinstance(lname, SyntaxScalar) and isinstance(lname.value, str) and lname.value:
                            projected.__dict__["loop_name"] = lname.value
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
            if choice_factory is not None:
                projected_arms: list[tuple[Any, tuple[Any, ...]]] = []
                for arm in current.alternatives:
                    av = arm.value
                    if type(av) is StatementProductionResult:
                        if av.kind is StatementResultKind.NO_STATEMENT:
                            arm_items: tuple[Any, ...] = ()
                        elif av.kind is StatementResultKind.STATEMENT_SEGMENT:
                            arm_items = tuple(
                                project_guarded_syntax(
                                    it, choice_factory=choice_factory, source_file=source_file)
                                for it in cast(SyntaxSequence, av.value).items
                            )
                        else:
                            arm_items = (project_guarded_syntax(
                                av.value, choice_factory=choice_factory, source_file=source_file),)
                    elif type(av) is SyntaxSequence:
                        arm_items = tuple(
                            project_guarded_syntax(
                                it, choice_factory=choice_factory, source_file=source_file)
                            for it in av.items
                        )
                    else:
                        arm_items = (project_guarded_syntax(
                            av, choice_factory=choice_factory, source_file=source_file),)
                    projected_arms.append((arm.guard, arm_items))
                results.append(choice_factory(current.continuation_key, tuple(projected_arms)))
            else:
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
                if current.syntax_class is SourceSyntaxClass.ASTNODE:
                    allowed |= {"loop_name"}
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
                        current.syntax_class in (SourceSyntaxClass.FUNCTIONCALL, SourceSyntaxClass.CALL)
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
