"""One-way projection from immutable parser values to ordinary AST nodes."""

from __future__ import annotations

from contextvars import ContextVar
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
from src.hir.source_model import (
    NoSourceDiagnostic,
    SOURCE_AST_FIELD_REGISTRY,
    SourceDiagnostic,
    SourceSyntaxClass,
)
from src.lexer.lexer import TokenKind
from src.parser.production_cursor import SourceArmPathEntry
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
    SyntaxMapping,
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
            kwargs["length_specified"] = True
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
    elif isinstance(len_value, str) and len_value.isdecimal():
        kwargs["length"] = int(len_value)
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
    SourceSyntaxClass.DATAREPEATCOUNT: lambda **kw: {"__type__": "DataRepeatCount", **kw},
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
    SourceSyntaxClass.ALLOCATE: frozenset({"allocations", "stat_var", "source", "mold", "errmsg", "length_selector", "alloc_char_len", "alloc_type"}),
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
    SourceSyntaxClass.DATAREPEATCOUNT: frozenset({"count_name", "value"}),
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

_FIELD_VALUES: ContextVar[tuple[dict[str, Any], dict[str, int]] | None] = ContextVar(
    "_FIELD_VALUES", default=None)

_AST_LOCATION_FIELDS = frozenset({"line", "col", "source_file", "label"})

_ALLOWED_EXTRA_FIELDS: dict[SourceSyntaxClass, frozenset[str]] = {
    SourceSyntaxClass.DECLARATION: frozenset({"kind_selector", "length_selector", "derived_name", "type_parameters"}),
    SourceSyntaxClass.TYPEMEMBER: frozenset({"kind_selector", "length_selector"}),
    SourceSyntaxClass.VARIABLEINFO: frozenset({"kind_selector", "length_selector"}),
    SourceSyntaxClass.LITERAL: frozenset({"kind_syntax", "character_kind_prefix"}),
    SourceSyntaxClass.ASTNODE: frozenset({"loop_name"}),
    SourceSyntaxClass.STOP: frozenset({"message_expr"}),
    SourceSyntaxClass.ALLOCATE: frozenset({"length_selector", "alloc_char_len", "alloc_type"}),
    SourceSyntaxClass.IOSTATEMENT: frozenset({"extra_specs", "owned_spec_exprs"}),
    SourceSyntaxClass.SUBROUTINE: frozenset({"is_module_proc"}),
    SourceSyntaxClass.FUNCTION: frozenset({"return_kind_selector", "return_length_selector", "name_token"}),
    SourceSyntaxClass.INTERFACEBLOCK: frozenset({"proc_bodies"}),
}

_PROJECTION_EXTRA_FIELDS: dict[SourceSyntaxClass, frozenset[str]] = {
    SourceSyntaxClass.DECLARATION: frozenset({"kind_selector", "length_selector"}),
    SourceSyntaxClass.TYPEMEMBER: frozenset({"kind_selector", "length_selector"}),
    SourceSyntaxClass.VARIABLEINFO: frozenset({"kind_selector", "length_selector"}),
    SourceSyntaxClass.ALLOCATE: frozenset({"length_selector", "alloc_char_len", "alloc_type"}),
    SourceSyntaxClass.IOSTATEMENT: frozenset({"extra_specs"}),
    SourceSyntaxClass.FUNCTION: frozenset({"return_kind_selector", "return_length_selector"}),
}

_ALLOWED_FIELDS: dict[SourceSyntaxClass, frozenset[str]] = {
    sc: base | _AST_LOCATION_FIELDS | {"parenthesized"} | _ALLOWED_EXTRA_FIELDS.get(sc, frozenset())
    for sc, base in _AST_FIELDS.items()
}

_PROJECTION_FIELDS: dict[SourceSyntaxClass, frozenset[str]] = {
    sc: base | _AST_LOCATION_FIELDS | _PROJECTION_EXTRA_FIELDS.get(sc, frozenset())
    for sc, base in _AST_FIELDS.items()
}


def project_syntax(value: SyntaxBuildValue) -> Any:
    """Project one concrete syntax result; guarded choices require a caller split."""
    return _project_value(value)


def project_guarded_syntax(
    value: ProductionPortValue | SyntaxBuildValue,
    *,
    choice_factory: Callable[
        [tuple[str | int, ...], tuple[tuple[Any, tuple[Any, ...], SourceDiagnostic], ...]],
        Any,
    ],
    source_file: str = "",
    slot_sink: Callable[..., None] | None = None,
    active_guard: Any = None,
    active_arm_path: tuple[Any, ...] = (),
    record_expr_slots: bool = True,
) -> Any:
    """Project a ProductionMachine result preserving SyntaxChoice as guarded choices."""
    if type(value) is StatementProductionResult:
        if value.kind is StatementResultKind.STATEMENT_SEGMENT:
            return tuple(
                project_guarded_syntax(
                    item, choice_factory=choice_factory, source_file=source_file,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path,
                    record_expr_slots=record_expr_slots,
                )
                for item in cast(SyntaxSequence, value.value).items
            )
        if value.kind is StatementResultKind.NO_STATEMENT:
            return ()
        return _project_value(
            value.value, allow_nested_choice=True,
            choice_factory=choice_factory, source_file=source_file,
            slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path,
            record_expr_slots=record_expr_slots,
        )
    return _project_value(
        cast(SyntaxBuildValue, value),
        allow_nested_choice=True,
        choice_factory=choice_factory,
        source_file=source_file,
        slot_sink=slot_sink,
        active_guard=active_guard,
        active_arm_path=active_arm_path,
        record_expr_slots=record_expr_slots,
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


_EXPRESSION_SYNTAX_CLASSES = frozenset({
    SourceSyntaxClass.ARRAYCONSTRUCTOR,
    SourceSyntaxClass.ARRAYREF,
    SourceSyntaxClass.BINARYOP,
    SourceSyntaxClass.FUNCTIONCALL,
    SourceSyntaxClass.IDENTIFIER,
    SourceSyntaxClass.IMPLIEDDO,
    SourceSyntaxClass.LITERAL,
    SourceSyntaxClass.MEMBERACCESS,
    SourceSyntaxClass.MEMBERARRAYREF,
    SourceSyntaxClass.SUBSTRINGREF,
    SourceSyntaxClass.UNARYOP,
})


def _scalar_dim_compat_value(ast_val: Any) -> tuple[bool, Any]:
    if isinstance(ast_val, Literal) and ast_val.lit_type == "INTEGER":
        return True, int(ast_val.value)
    if isinstance(ast_val, Identifier):
        return True, ast_val.name
    if (isinstance(ast_val, UnaryOp) and ast_val.op in ("-", "+")
            and isinstance(ast_val.operand, Literal) and ast_val.operand.lit_type == "INTEGER"):
        n = int(ast_val.operand.value)
        return True, (-n if ast_val.op == "-" else n)
    return False, ast_val


def _selector_source_paths(
    selector: SelectorProductionResult,
    active_arm_path: tuple[Any, ...],
) -> tuple[tuple[SourceArmPathEntry, ...], ...] | None:
    """Collect correlated SourceArmPathEntry tuples for syntax-only choices inside a selector."""
    def _find_choices(root: Any) -> list[SyntaxChoice]:
        found: list[SyntaxChoice] = []
        seen_keys: set[tuple[str | int, ...]] = set()
        stack: list[Any] = [root]
        while stack:
            cur = stack.pop()
            t = type(cur)
            if t is SyntaxChoice:
                if cur.continuation_key not in seen_keys:
                    seen_keys.add(cur.continuation_key)
                    found.append(cur)
            elif t is SyntaxSequence:
                stack.extend(reversed(cur.items))
            elif t is SyntaxNode:
                stack.extend(reversed([f.value for f in cur.fields]))
            elif t is SyntaxMapping:
                stack.extend(reversed([v for _k, v in cur.entries]))
            elif t is SyntaxActualArgumentSequence:
                stack.extend(reversed([it.expression for it in cur.items]))
            elif t is SelectorProductionResult:
                stack.append(cur.expression)
                stack.append(cur.syntax)
        return found

    if _find_choices(selector.expression):
        return None
    choices = _find_choices(selector.syntax)
    if not choices:
        return None
    paths: list[tuple[SourceArmPathEntry, ...]] = [
        tuple(SourceArmPathEntry(aid, ag) for aid, ag in active_arm_path),
    ]
    for choice in choices:
        paths = [
            (*base, SourceArmPathEntry(arm.arm_id, arm.guard))
            for base in paths
            for arm in choice.alternatives
        ]
    return tuple(dict.fromkeys(paths))


def _project_dim_slots(
    shape_seq: SyntaxSequence,
    target_2d: list[list[Any]],
    owner: Any,
    field_key: str,
    prefix_path: tuple[str | int, ...],
    slot_sink: Callable[..., None],
    active_guard: Any,
    active_arm_path: tuple[Any, ...],
    source_file: str,
) -> None:
    for i, row_syntax in enumerate(shape_seq.items):
        if type(row_syntax) is not SyntaxSequence or i >= len(target_2d):
            continue
        row_list = target_2d[i]
        for j, cell_syntax in enumerate(row_syntax.items):
            if j >= len(row_list) or type(cell_syntax) is not SyntaxNode:
                continue
            cell_ast = _project_value(cell_syntax, allow_nested_choice=False, source_file=source_file)
            is_scalar, compat = _scalar_dim_compat_value(cell_ast)
            if is_scalar:
                row_list[j] = compat
                slot_sink(
                    "expr", cell_ast, cell_syntax, active_guard, active_arm_path,
                    owner, field_key, field_path=(*prefix_path, i, j),
                )
            else:
                slot_sink(
                    "expr", row_list[j], cell_syntax, active_guard, active_arm_path,
                    None, None,
                )


_SPECIAL_PROJECT_CLASSES: frozenset[SourceSyntaxClass] = frozenset((
    SourceSyntaxClass.LITERAL,
    SourceSyntaxClass.ASTNODE,
    SourceSyntaxClass.IFBLOCK,
    SourceSyntaxClass.SELECTCASE,
    SourceSyntaxClass.SELECTTYPE,
    SourceSyntaxClass.FORALLCONSTRUCT,
    SourceSyntaxClass.ALLOCATE,
    SourceSyntaxClass.DEALLOCATE,
    SourceSyntaxClass.USESTMT,
    SourceSyntaxClass.POINTERSTMT,
    SourceSyntaxClass.SUBROUTINE,
    SourceSyntaxClass.FUNCTION,
    SourceSyntaxClass.DECLARATION,
    SourceSyntaxClass.INTERFACEBLOCK,
    SourceSyntaxClass.IOSTATEMENT,
))


_NON_TYPE_DECLS = frozenset({
    "COMMON", "NAMELIST", "PARAMETER", "IMPLICIT", "EXTERNAL",
    "EQUIVALENCE", "DATA", "SAVE", "INTRINSIC", "USE", "",
})


_LEAF_SENTINEL = object()


def _project_leaf_ast(val: Any) -> Any:
    """Project simple leaf AST values without pushing onto the work stack (AST-only mode)."""
    vt = type(val)
    if vt is SyntaxScalar:
        return val.value
    if vt is SyntaxAbsent:
        return None
    if vt is SyntaxTokenValue:
        return val.value
    if vt is SyntaxNameSyntax:
        tok = val.token
        return tok.value.lower() if tok.kind is TokenKind.KEYWORD else tok.value
    if vt is SyntaxNode:
        sc = val.syntax_class
        if sc is SourceSyntaxClass.IDENTIFIER and len(val.fields) == 1:
            f0 = val.fields[0]
            if f0.key == "name":
                fv = f0.value
                if type(fv) is SyntaxNameSyntax:
                    tok = fv.token
                    res = Identifier(name=tok.value.lower() if tok.kind is TokenKind.KEYWORD else tok.value)
                elif type(fv) is SyntaxScalar and isinstance(fv.value, str):
                    res = Identifier(name=fv.value)
                else:
                    return _LEAF_SENTINEL
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    res.line = sp.start_line
                    res.col = sp.start_column
                return res
        elif sc is SourceSyntaxClass.LITERAL:
            lv: Any = None
            lt: Any = None
            lr: Any = None
            lk: Any = None
            ok = True
            for f in val.fields:
                fk = f.key
                if fk == "value":
                    lv = f.value
                elif fk == "lit_type":
                    lt = f.value
                elif fk == "raw":
                    lr = f.value
                elif fk == "kind_syntax":
                    lk = f.value
                else:
                    ok = False
                    break
            if (ok and type(lt) is SyntaxScalar and isinstance(lt.value, str)
                    and lt.value not in ("COMPLEX", "DOUBLE_COMPLEX")
                    and type(lv) is SyntaxScalar
                    and (lk is None or type(lk) is NoKindSuffix)
                    and (lr is None or type(lr) is SyntaxAbsent or type(lr) is SyntaxScalar)):
                res_lit = Literal(
                    value=lv.value,
                    lit_type=lt.value,
                    raw=cast(str, lr.value if type(lr) is SyntaxScalar else None),
                )
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    res_lit.line = sp.start_line
                    res_lit.col = sp.start_column
                return res_lit
    return _LEAF_SENTINEL


def _project_actuals_ast_only(
    actuals: SyntaxActualArgumentSequence,
    source_file: str,
    depth: int,
    allow_nested_choice: bool,
    choice_factory: Any,
    slot_sink: Any = None,
    active_guard: Any = None,
    active_arm_path: tuple[Any, ...] = (),
) -> tuple[list[Any], list[Any], list[int], list[int]]:
    aitems = actuals.items
    if not aitems:
        return [], [], [], []
    args: list[Any] = []
    keywords: list[Any] = []
    parens: list[int] = []
    by_val: list[int] = []
    for idx, ait in enumerate(aitems):
        args.append(_project_ast_only_fast(
            ait.expression, source_file, depth + 1,
            allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
            slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path))
        if isinstance(ait.keyword, SyntaxNameSyntax):
            keywords.append([ait.keyword.token.value, idx])
        if ait.parenthesized:
            parens.append(idx)
        if isinstance(ait.by_val, SyntaxTokenValue):
            by_val.append(idx)
    return args, keywords, parens, by_val


def _project_ast_only_fast(
    val: Any,
    source_file: str,
    depth: int,
    *,
    allow_nested_choice: bool = False,
    choice_factory: Any = None,
    slot_sink: Any = None,
    active_guard: Any = None,
    active_arm_path: tuple[Any, ...] = (),
) -> Any:
    """Direct recursive AST-only projector; delegates unhandled sub-nodes to _project_value."""
    if depth > 180:
        return _project_value(
            val, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
            source_file=source_file, slot_sink=slot_sink, active_guard=active_guard,
            active_arm_path=active_arm_path, record_expr_slots=False,
            _skip_ast_fast=True, _ast_depth=depth)
    vt = type(val)
    if vt is SyntaxScalar:
        return val.value
    if vt is SyntaxAbsent:
        return None
    if vt is SyntaxTokenValue:
        return val.value
    if vt is SyntaxNameSyntax:
        tok = val.token
        return tok.value.lower() if tok.kind is TokenKind.KEYWORD else tok.value
    if vt is SyntaxMapping:
        return {
            k: _project_ast_only_fast(
                v, source_file, depth + 1,
                allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            for k, v in val.entries
        }
    if vt is SyntaxSequence:
        items = val.items
        if not items:
            return []
        return [
            _project_ast_only_fast(
                it, source_file, depth + 1,
                allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            for it in items
        ]
    if vt is SyntaxNode:
        sc = val.syntax_class
        fields = val.fields
        if sc is SourceSyntaxClass.IDENTIFIER:
            if len(fields) == 1 and fields[0].key == "name":
                fv = fields[0].value
                if type(fv) is SyntaxNameSyntax:
                    tok = fv.token
                    res = Identifier(name=tok.value.lower() if tok.kind is TokenKind.KEYWORD else tok.value)
                elif type(fv) is SyntaxScalar and isinstance(fv.value, str):
                    res = Identifier(name=fv.value)
                else:
                    return _project_value(
                        val, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                        source_file=source_file, slot_sink=slot_sink, active_guard=active_guard,
                        active_arm_path=active_arm_path, record_expr_slots=False, _skip_ast_fast=True)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    res.line = sp.start_line
                    res.col = sp.start_column
                return res
        elif sc is SourceSyntaxClass.LITERAL:
            lv: Any = None
            lt: Any = None
            lr: Any = None
            lk: Any = None
            ckp: Any = None
            k_v: Any = None
            kn_v: Any = None
            lparen_v: Any = None
            ok = True
            for f in fields:
                fk = f.key
                if fk == "value":
                    lv = f.value
                elif fk == "lit_type":
                    lt = f.value
                elif fk == "raw":
                    lr = f.value
                elif fk == "kind_syntax":
                    lk = f.value
                elif fk == "character_kind_prefix":
                    ckp = f.value
                elif fk == "kind":
                    k_v = f.value
                elif fk == "kind_name":
                    kn_v = f.value
                elif fk == "parenthesized":
                    lparen_v = f.value
                else:
                    ok = False
                    break
            if (ok and type(lt) is SyntaxScalar and isinstance(lt.value, str)
                    and lt.value not in ("COMPLEX", "DOUBLE_COMPLEX")
                    and type(lv) is SyntaxScalar
                    and (lparen_v is None or (type(lparen_v) is SyntaxScalar and type(lparen_v.value) is bool))
                    and (k_v is None or type(k_v) is SyntaxScalar)
                    and (kn_v is None or type(kn_v) is SyntaxScalar)
                    and (lr is None or type(lr) is SyntaxAbsent or type(lr) is SyntaxScalar)):
                lit_val = lv.value
                lit_k = cast(int, k_v.value) if type(k_v) is SyntaxScalar else 0
                lit_kn = cast(str, kn_v.value) if type(kn_v) is SyntaxScalar else ""
                ks_ok = True
                if not ((lk is None or type(lk) is NoKindSuffix) and (ckp is None or type(ckp) is NoKindSuffix)):
                    if (lk is not None and type(lk) is not NoKindSuffix) and (ckp is not None and type(ckp) is not NoKindSuffix):
                        ks_ok = False
                    else:
                        ks_obj = ckp if (ckp is not None and type(ckp) is not NoKindSuffix) else lk
                        if isinstance(ks_obj, (NumericKindSuffix, NumericCharacterKindPrefix)) and ks_obj.token.value.isdecimal():
                            lit_k = int(ks_obj.token.value)
                            lit_kn = ""
                            if isinstance(ks_obj, NumericKindSuffix) and lt.value in ("REAL", "DOUBLE") and isinstance(lit_val, str):
                                lit_val = lit_val + "_" + ks_obj.token.value
                        elif isinstance(ks_obj, (NamedKindSuffix, NamedCharacterKindPrefix)):
                            lit_k = 0
                            lit_kn = ks_obj.name.token.value.lower()
                        else:
                            ks_ok = False
                if ks_ok:
                    res_lit = Literal(
                        value=lit_val,
                        lit_type=lt.value,
                        raw=cast(str, lr.value if type(lr) is SyntaxScalar else None),
                        kind=lit_k,
                        kind_name=lit_kn,
                    )
                    if val.source_tokens:
                        sp = val.source_tokens[0].origin.source_span
                        res_lit.line = sp.start_line
                        res_lit.col = sp.start_column
                    if lparen_v is not None:
                        res_lit.__dict__["parenthesized"] = lparen_v.value
                    return res_lit
        elif sc is SourceSyntaxClass.BINARYOP:
            op_v: Any = None
            left_v: Any = None
            right_v: Any = None
            paren_v: Any = None
            ok = True
            for f in fields:
                fk = f.key
                if fk == "op":
                    op_v = f.value
                elif fk == "left":
                    left_v = f.value
                elif fk == "right":
                    right_v = f.value
                elif fk == "parenthesized":
                    paren_v = f.value
                else:
                    ok = False
                    break
            if (ok and type(op_v) is SyntaxScalar and left_v is not None and right_v is not None
                    and (paren_v is None or (type(paren_v) is SyntaxScalar and type(paren_v.value) is bool))):
                lp = _project_ast_only_fast(left_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                rp = _project_ast_only_fast(right_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                bin_p = BinaryOp(op=cast(str, op_v.value), left=lp, right=rp)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    bin_p.line = sp.start_line
                    bin_p.col = sp.start_column
                if paren_v is not None:
                    bin_p.__dict__["parenthesized"] = paren_v.value
                return bin_p
        elif sc is SourceSyntaxClass.UNARYOP:
            op_v = None
            operand_v: Any = None
            paren_v = None
            ok = True
            for f in fields:
                fk = f.key
                if fk == "op":
                    op_v = f.value
                elif fk == "operand":
                    operand_v = f.value
                elif fk == "parenthesized":
                    paren_v = f.value
                else:
                    ok = False
                    break
            if (ok and type(op_v) is SyntaxScalar and operand_v is not None
                    and (paren_v is None or (type(paren_v) is SyntaxScalar and type(paren_v.value) is bool))):
                op_p = _project_ast_only_fast(operand_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                un_p = UnaryOp(op=cast(str, op_v.value), operand=op_p)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    un_p.line = sp.start_line
                    un_p.col = sp.start_column
                if paren_v is not None:
                    un_p.__dict__["parenthesized"] = paren_v.value
                return un_p
        elif sc is SourceSyntaxClass.MEMBERACCESS:
            tgt_v: Any = None
            mem_v: Any = None
            paren_v = None
            ok = True
            for f in fields:
                fk = f.key
                if fk == "target":
                    tgt_v = f.value
                elif fk == "member":
                    mem_v = f.value
                elif fk == "parenthesized":
                    paren_v = f.value
                else:
                    ok = False
                    break
            if (ok and tgt_v is not None and mem_v is not None
                    and (paren_v is None or (type(paren_v) is SyntaxScalar and type(paren_v.value) is bool))):
                tp = _project_ast_only_fast(tgt_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                mp = _project_ast_only_fast(mem_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                ma_p = MemberAccess(target=tp, member=mp)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    ma_p.line = sp.start_line
                    ma_p.col = sp.start_column
                if paren_v is not None:
                    ma_p.__dict__["parenthesized"] = paren_v.value
                return ma_p
        elif sc is SourceSyntaxClass.ARRAYREF:
            name_v: Any = None
            idx_v: Any = None
            paren_v = None
            ok = True
            for f in fields:
                fk = f.key
                if fk == "name":
                    name_v = f.value
                elif fk == "indices":
                    idx_v = f.value
                elif fk == "parenthesized":
                    paren_v = f.value
                else:
                    ok = False
                    break
            if (ok and name_v is not None and idx_v is not None
                    and (paren_v is None or (type(paren_v) is SyntaxScalar and type(paren_v.value) is bool))):
                np = _project_ast_only_fast(name_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                if type(idx_v) is SyntaxActualArgumentSequence:
                    idx_p = _project_actuals_ast_only(idx_v, source_file, depth, allow_nested_choice, choice_factory, slot_sink, active_guard, active_arm_path)[0]
                else:
                    idx_p = _project_ast_only_fast(idx_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                ar_p = ArrayRef(name=np, indices=idx_p)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    ar_p.line = sp.start_line
                    ar_p.col = sp.start_column
                if paren_v is not None:
                    ar_p.__dict__["parenthesized"] = paren_v.value
                return ar_p
        elif sc is SourceSyntaxClass.FUNCTIONCALL:
            if (len(fields) == 2 and fields[0].key == "name" and fields[1].key == "args"
                    and type(fields[1].value) is SyntaxActualArgumentSequence):
                np = _project_ast_only_fast(fields[0].value, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                act = _project_actuals_ast_only(fields[1].value, source_file, depth, allow_nested_choice, choice_factory, slot_sink, active_guard, active_arm_path)
                fc_p = FunctionCall(name=np, args=act[0], keyword_args=act[1], paren_args=act[2])
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    fc_p.line = sp.start_line
                    fc_p.col = sp.start_column
                return fc_p
        elif sc is SourceSyntaxClass.ASSIGNMENT:
            tgt_v = None
            val_v: Any = None
            is_asg = False
            lbl_v = 0
            ln_v = 0
            cl_v = 0
            ok = True
            for f in fields:
                fk = f.key
                if fk == "target":
                    tgt_v = f.value
                elif fk == "value":
                    val_v = f.value
                elif fk == "is_assign_stmt" and type(f.value) is SyntaxScalar:
                    is_asg = bool(f.value.value)
                elif fk == "label" and type(f.value) is SyntaxScalar:
                    lbl_v = cast(int, f.value.value)
                elif fk == "line" and type(f.value) is SyntaxScalar:
                    ln_v = cast(int, f.value.value)
                elif fk == "col" and type(f.value) is SyntaxScalar:
                    cl_v = cast(int, f.value.value)
                else:
                    ok = False
                    break
            if ok and tgt_v is not None and val_v is not None:
                tp = _project_ast_only_fast(tgt_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                vp = _project_ast_only_fast(val_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    if not ln_v:
                        ln_v = sp.start_line
                    if not cl_v:
                        cl_v = sp.start_column
                if source_file and not ln_v:
                    ln_v = 1
                return Assignment(
                    target=tp, value=vp, is_assign_stmt=is_asg,
                    label=lbl_v, line=ln_v, col=cl_v, source_file=source_file,
                )
        elif sc is SourceSyntaxClass.CALL:
            cname_v = None
            cargs_v: Any = None
            arl_v: Any = None
            is_intr_v: Any = None
            cv_v: Any = None
            lbl_v = 0
            ln_v = 0
            cl_v = 0
            ok = True
            for f in fields:
                fk = f.key
                if fk == "name":
                    cname_v = f.value
                elif fk == "args":
                    cargs_v = f.value
                elif fk == "alternate_return_labels":
                    arl_v = f.value
                elif fk == "is_intrinsic":
                    is_intr_v = f.value
                elif fk == "called_via":
                    cv_v = f.value
                elif fk in ("keyword_args", "paren_args", "by_val_args"):
                    pass
                elif fk == "label" and type(f.value) is SyntaxScalar:
                    lbl_v = cast(int, f.value.value)
                elif fk == "line" and type(f.value) is SyntaxScalar:
                    ln_v = cast(int, f.value.value)
                elif fk == "col" and type(f.value) is SyntaxScalar:
                    cl_v = cast(int, f.value.value)
                else:
                    ok = False
                    break
            if ok and cname_v is not None and type(cargs_v) is SyntaxActualArgumentSequence:
                np = _project_ast_only_fast(cname_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                act = _project_actuals_ast_only(cargs_v, source_file, depth, allow_nested_choice, choice_factory, slot_sink, active_guard, active_arm_path)
                ckw: dict[str, Any] = {
                    "name": np, "args": act[0], "keyword_args": act[1],
                    "paren_args": act[2], "by_val_args": act[3],
                    "label": lbl_v, "source_file": source_file,
                }
                if arl_v is not None:
                    ckw["alternate_return_labels"] = _project_ast_only_fast(arl_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                if is_intr_v is not None:
                    ckw["is_intrinsic"] = _project_ast_only_fast(is_intr_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                if cv_v is not None:
                    ckw["called_via"] = _project_ast_only_fast(cv_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    if not ln_v:
                        ln_v = sp.start_line
                    if not cl_v:
                        cl_v = sp.start_column
                if source_file and not ln_v:
                    ln_v = 1
                ckw["line"] = ln_v
                ckw["col"] = cl_v
                return Call(**ckw)
        elif sc is SourceSyntaxClass.IFBLOCK:
            cond_v = None
            then_v = None
            eib_v = None
            else_v = None
            elbl_v = None
            lbl_v = 0
            ln_v = 0
            cl_v = 0
            ok = True
            for f in fields:
                fk = f.key
                if fk == "condition":
                    cond_v = f.value
                elif fk == "then_body":
                    then_v = f.value
                elif fk == "else_if_blocks":
                    eib_v = f.value
                elif fk == "else_body":
                    else_v = f.value
                elif fk == "endif_label":
                    elbl_v = f.value
                elif fk == "label" and type(f.value) is SyntaxScalar:
                    lbl_v = cast(int, f.value.value)
                elif fk == "line" and type(f.value) is SyntaxScalar:
                    ln_v = cast(int, f.value.value)
                elif fk == "col" and type(f.value) is SyntaxScalar:
                    cl_v = cast(int, f.value.value)
                else:
                    ok = False
                    break
            if ok and cond_v is not None and then_v is not None and eib_v is not None and else_v is not None and elbl_v is not None:
                cond_p = _project_ast_only_fast(cond_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                then_p = _project_ast_only_fast(then_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                eib_raw = _project_ast_only_fast(eib_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                else_p = _project_ast_only_fast(else_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                elbl_p = _project_ast_only_fast(elbl_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                eib_p = [IfBlock(condition=b[0], then_body=list(b[1])) for b in eib_raw]
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    if not ln_v:
                        ln_v = sp.start_line
                    if not cl_v:
                        cl_v = sp.start_column
                if source_file and not ln_v:
                    ln_v = 1
                return IfBlock(
                    condition=cond_p, then_body=then_p, else_if_blocks=eib_p,
                    else_body=else_p, endif_label=elbl_p,
                    label=lbl_v, line=ln_v, col=cl_v, source_file=source_file,
                )
        elif sc is SourceSyntaxClass.DOLOOP:
            vn_v = None
            st_v = None
            en_v = None
            sp_v = None
            bd_v = None
            sl_v = None
            dw_v = None
            wc_v = None
            cn_v = None
            lbl_v = 0
            ln_v = 0
            cl_v = 0
            ok = True
            for f in fields:
                fk = f.key
                if fk == "var_name":
                    vn_v = f.value
                elif fk == "start":
                    st_v = f.value
                elif fk == "end":
                    en_v = f.value
                elif fk == "step":
                    sp_v = f.value
                elif fk == "body":
                    bd_v = f.value
                elif fk == "stmt_label":
                    sl_v = f.value
                elif fk == "is_do_while":
                    dw_v = f.value
                elif fk == "while_condition":
                    wc_v = f.value
                elif fk == "construct_name":
                    cn_v = f.value
                elif fk == "label" and type(f.value) is SyntaxScalar:
                    lbl_v = cast(int, f.value.value)
                elif fk == "line" and type(f.value) is SyntaxScalar:
                    ln_v = cast(int, f.value.value)
                elif fk == "col" and type(f.value) is SyntaxScalar:
                    cl_v = cast(int, f.value.value)
                else:
                    ok = False
                    break
            if ok and vn_v is not None and st_v is not None and en_v is not None and sp_v is not None and bd_v is not None and sl_v is not None and dw_v is not None and wc_v is not None and cn_v is not None:
                vn_p = _project_ast_only_fast(vn_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                st_p = _project_ast_only_fast(st_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                en_p = _project_ast_only_fast(en_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                sp_p = _project_ast_only_fast(sp_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                bd_p = _project_ast_only_fast(bd_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                sl_p = _project_ast_only_fast(sl_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                dw_p = _project_ast_only_fast(dw_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                wc_p = _project_ast_only_fast(wc_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                cn_p = _project_ast_only_fast(cn_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    if not ln_v:
                        ln_v = sp.start_line
                    if not cl_v:
                        cl_v = sp.start_column
                if source_file and not ln_v:
                    ln_v = 1
                return DoLoop(
                    var_name=vn_p, start=st_p, end=en_p, step=sp_p, body=bd_p,
                    stmt_label=sl_p, is_do_while=dw_p, while_condition=wc_p,
                    construct_name=cn_p, label=lbl_v, line=ln_v, col=cl_v,
                    source_file=source_file,
                )
        elif sc is SourceSyntaxClass.GOTO:
            tl_v = None
            ia_v = None
            lv_v = None
            al_v = None
            lbl_v = 0
            ln_v = 0
            cl_v = 0
            ok = True
            for f in fields:
                fk = f.key
                if fk == "target_label":
                    tl_v = f.value
                elif fk == "is_assigned":
                    ia_v = f.value
                elif fk == "label_variable":
                    lv_v = f.value
                elif fk == "allowed_labels":
                    al_v = f.value
                elif fk == "label" and type(f.value) is SyntaxScalar:
                    lbl_v = cast(int, f.value.value)
                elif fk == "line" and type(f.value) is SyntaxScalar:
                    ln_v = cast(int, f.value.value)
                elif fk == "col" and type(f.value) is SyntaxScalar:
                    cl_v = cast(int, f.value.value)
                else:
                    ok = False
                    break
            if ok and tl_v is not None and ia_v is not None and lv_v is not None and al_v is not None:
                tl_p = _project_ast_only_fast(tl_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                ia_p = _project_ast_only_fast(ia_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                lv_p = _project_ast_only_fast(lv_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                al_p = _project_ast_only_fast(al_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    if not ln_v:
                        ln_v = sp.start_line
                    if not cl_v:
                        cl_v = sp.start_column
                if source_file and not ln_v:
                    ln_v = 1
                return Goto(
                    target_label=tl_p, is_assigned=ia_p, label_variable=lv_p,
                    allowed_labels=al_p, label=lbl_v, line=ln_v, col=cl_v,
                    source_file=source_file,
                )
        elif sc is SourceSyntaxClass.STOP:
            msg_v = None
            ce_v = None
            lbl_v = 0
            ln_v = 0
            cl_v = 0
            ok = True
            for f in fields:
                fk = f.key
                if fk == "message":
                    msg_v = f.value
                elif fk == "code_expr":
                    ce_v = f.value
                elif fk == "message_expr":
                    pass
                elif fk == "label" and type(f.value) is SyntaxScalar:
                    lbl_v = cast(int, f.value.value)
                elif fk == "line" and type(f.value) is SyntaxScalar:
                    ln_v = cast(int, f.value.value)
                elif fk == "col" and type(f.value) is SyntaxScalar:
                    cl_v = cast(int, f.value.value)
                else:
                    ok = False
                    break
            if ok and msg_v is not None and ce_v is not None:
                msg_p = _project_ast_only_fast(msg_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                ce_p = _project_ast_only_fast(ce_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    if not ln_v:
                        ln_v = sp.start_line
                    if not cl_v:
                        cl_v = sp.start_column
                if source_file and not ln_v:
                    ln_v = 1
                return Stop(
                    message=msg_p, code_expr=ce_p,
                    label=lbl_v, line=ln_v, col=cl_v, source_file=source_file,
                )
        elif sc is SourceSyntaxClass.VARIABLEINFO:
            name_v = None
            dim_v: Any = None
            init_v: Any = None
            clen_v: Any = 0
            ok = True
            for f in fields:
                fk = f.key
                if fk == "name":
                    name_v = f.value
                elif fk == "dimension":
                    dim_v = f.value
                elif fk == "initial_value":
                    init_v = f.value
                elif fk == "char_len":
                    clen_v = f.value
                elif fk == "fortran_type":
                    pass
                else:
                    ok = False
                    break
            if (ok and name_v is not None and dim_v is not None and init_v is not None
                    and (slot_sink is None or (type(dim_v) is SyntaxSequence and not dim_v.items))):
                np = _project_ast_only_fast(name_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                dp = _project_ast_only_fast(dim_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                ip = _project_ast_only_fast(init_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                cp = _project_ast_only_fast(clen_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path) if isinstance(clen_v, SyntaxBuildValue) else clen_v
                return VariableInfo(name=np, dimension=dp, initial_value=ip, char_len=cp, fortran_type=None)
        elif sc is SourceSyntaxClass.RETURN:
            ai_v = None
            av_v = None
            lbl_v = 0
            ln_v = 0
            cl_v = 0
            ok = True
            for f in fields:
                fk = f.key
                if fk == "alternate_index":
                    ai_v = f.value
                elif fk == "alternate_var":
                    av_v = f.value
                elif fk == "label" and type(f.value) is SyntaxScalar:
                    lbl_v = cast(int, f.value.value)
                elif fk == "line" and type(f.value) is SyntaxScalar:
                    ln_v = cast(int, f.value.value)
                elif fk == "col" and type(f.value) is SyntaxScalar:
                    cl_v = cast(int, f.value.value)
                else:
                    ok = False
                    break
            if ok and ai_v is not None and av_v is not None:
                ai = _project_ast_only_fast(ai_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                av = _project_ast_only_fast(av_v, source_file, depth + 1, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory, slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    if not ln_v:
                        ln_v = sp.start_line
                    if not cl_v:
                        cl_v = sp.start_column
                if source_file and not ln_v:
                    ln_v = 1
                return Return(
                    alternate_index=ai, alternate_var=av,
                    label=lbl_v, line=ln_v, col=cl_v, source_file=source_file,
                )
        elif sc is SourceSyntaxClass.DECLARATION:
            dkw: dict[str, Any] = {}
            ok = True
            for f in fields:
                fk = f.key
                if fk in ("kind_selector", "length_selector", "derived_name", "type_parameters"):
                    ok = False
                    break
                if fk == "dimension" and slot_sink is not None and type(f.value) is SyntaxSequence and f.value.items:
                    ok = False
                    break
                dkw[fk] = _project_ast_only_fast(
                    f.value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            if ok:
                eff_src = val.projection_source_file or source_file
                if eff_src:
                    dkw["source_file"] = eff_src
                decl_p = Declaration(**dkw)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    if not decl_p.line:
                        decl_p.line = sp.start_line
                    if not decl_p.col:
                        decl_p.col = sp.start_column
                if eff_src and not decl_p.line:
                    decl_p.line = 1
                vt_d = str(dkw.get("var_type", ""))
                if vt_d == "CHARACTER" and dkw.get("length", 0):
                    for vi in decl_p.variables:
                        if isinstance(vi, VariableInfo) and vi.char_len == 0:
                            vi.char_len = dkw["length"]
                if vt_d not in _NON_TYPE_DECLS and decl_p.fortran_type is None:
                    from src.ast_nodes import FortranType
                    kv_d = int(dkw.get("kind", 0) or 0)
                    ln_d = int(dkw.get("length", 0) or 0)
                    ldef_d = bool(dkw.get("length_deferred", False))
                    decl_p.fortran_type = FortranType.from_decl(
                        vt_d, kv_d, ln_d, decl_p.dimension, deferred=ldef_d)
                    for vi in decl_p.variables:
                        if isinstance(vi, VariableInfo) and vi.fortran_type is None:
                            vi_ln = vi.char_len if isinstance(vi.char_len, int) and vi.char_len else ln_d
                            vi.fortran_type = FortranType.from_decl(
                                vt_d, kv_d, vi_ln, vi.dimension, deferred=ldef_d)
                return decl_p
        elif sc is SourceSyntaxClass.IOSTATEMENT:
            ikw: dict[str, Any] = {}
            ok = True
            for f in fields:
                fk = f.key
                if fk == "extra_specs":
                    if type(f.value) is SyntaxMapping and not f.value.entries:
                        continue
                    ok = False
                    break
                if fk == "owned_spec_exprs":
                    if type(f.value) is SyntaxSequence and not f.value.items:
                        continue
                    ok = False
                    break
                ikw[fk] = _project_ast_only_fast(
                    f.value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            if ok:
                if source_file and "source_file" not in ikw:
                    ikw["source_file"] = source_file
                io_p = IoStatement(**ikw)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    if not io_p.line:
                        io_p.line = sp.start_line
                    if not io_p.col:
                        io_p.col = sp.start_column
                if source_file and not io_p.line:
                    io_p.line = 1
                return io_p
        elif sc is SourceSyntaxClass.SUBROUTINE:
            if _FIELD_VALUES.get() is None:
                skw: dict[str, Any] = {}
                ok = True
                for f in fields:
                    fk = f.key
                    if fk == "is_module_proc":
                        continue
                    if fk in ("kind_selector", "length_selector"):
                        ok = False
                        break
                    skw[fk] = _project_ast_only_fast(
                        f.value, source_file, depth + 1,
                        allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                        slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                if ok and "params" in skw:
                    res_p: list[Any] = []
                    alt_r = 0
                    for p in skw["params"]:
                        if p == "*":
                            alt_r += 1
                            res_p.append({"type": "alt_return", "index": alt_r})
                        elif isinstance(p, str):
                            res_p.append({"type": "variable", "name": p.upper()})
                        else:
                            res_p.append(p)
                    skw["params"] = res_p
                    skw["alternate_returns"] = alt_r
                    if source_file and "source_file" not in skw:
                        skw["source_file"] = source_file
                    sub_p = Subroutine(**skw)
                    if val.source_tokens:
                        sp = val.source_tokens[0].origin.source_span
                        if not sub_p.line:
                            sub_p.line = sp.start_line
                        if not sub_p.col:
                            sub_p.col = sp.start_column
                    if source_file and not sub_p.line:
                        sub_p.line = 1
                    return sub_p
        elif sc is SourceSyntaxClass.PROGRAM:
            pkw: dict[str, Any] = {}
            ok = True
            for f in fields:
                fk = f.key
                if fk not in ("name", "body", "contains", "label", "line", "col", "source_file"):
                    ok = False
                    break
                pkw[fk] = _project_ast_only_fast(
                    f.value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            if ok and "name" in pkw and "body" in pkw and "contains" in pkw:
                if source_file and "source_file" not in pkw:
                    pkw["source_file"] = source_file
                prog_p = Program(**pkw)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    if not prog_p.line:
                        prog_p.line = sp.start_line
                    if not prog_p.col:
                        prog_p.col = sp.start_column
                if source_file and not prog_p.line:
                    prog_p.line = 1
                return prog_p
        elif sc is SourceSyntaxClass.MODULE:
            mkw: dict[str, Any] = {}
            for f in fields:
                mkw[f.key] = _project_ast_only_fast(
                    f.value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            if source_file and "source_file" not in mkw:
                mkw["source_file"] = source_file
            mod_p = Module(**mkw)
            if val.source_tokens:
                sp = val.source_tokens[0].origin.source_span
                if not mod_p.line:
                    mod_p.line = sp.start_line
                if not mod_p.col:
                    mod_p.col = sp.start_column
            if source_file and not mod_p.line:
                mod_p.line = 1
            return mod_p
        elif sc is SourceSyntaxClass.USESTMT:
            ukw: dict[str, Any] = {}
            for f in fields:
                ukw[f.key] = _project_ast_only_fast(
                    f.value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            if "rename_pairs" in ukw:
                ukw["rename_pairs"] = [(p[0], p[1]) for p in ukw["rename_pairs"]]
            if source_file and "source_file" not in ukw:
                ukw["source_file"] = source_file
            use_p = UseStmt(**ukw)
            if val.source_tokens:
                sp = val.source_tokens[0].origin.source_span
                if not use_p.line:
                    use_p.line = sp.start_line
                if not use_p.col:
                    use_p.col = sp.start_column
            if source_file and not use_p.line:
                use_p.line = 1
            return use_p
        elif sc is SourceSyntaxClass.ASTNODE:
            akw: dict[str, Any] = {}
            loop_name_v = None
            for f in fields:
                if f.key == "loop_name":
                    loop_name_v = _project_ast_only_fast(
                        f.value, source_file, depth + 1,
                        allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                        slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                else:
                    akw[f.key] = _project_ast_only_fast(
                        f.value, source_file, depth + 1,
                        allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                        slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            if isinstance(akw.get("node_type"), str):
                nt_name = akw["node_type"]
                if nt_name != "PAUSE":
                    akw["node_type"] = NodeType[nt_name]
                    if source_file and "source_file" not in akw:
                        akw["source_file"] = source_file
                    ast_p = ASTNode(**akw)
                    if val.source_tokens:
                        sp = val.source_tokens[0].origin.source_span
                        if not ast_p.line:
                            ast_p.line = sp.start_line
                        if not ast_p.col:
                            ast_p.col = sp.start_column
                    if source_file and not ast_p.line:
                        ast_p.line = 1
                    if isinstance(loop_name_v, str) and loop_name_v:
                        ast_p.__dict__["loop_name"] = loop_name_v
                    return ast_p
        elif sc is SourceSyntaxClass.ARRAYCONSTRUCTOR:
            if len(fields) == 2 and fields[0].key == "values" and fields[1].key == "type_spec" and type(fields[1].value) is SyntaxAbsent:
                vals_p = _project_ast_only_fast(
                    fields[0].value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                ac_p = ArrayConstructor(values=vals_p, type_spec=None)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    ac_p.line = sp.start_line
                    ac_p.col = sp.start_column
                return ac_p
        elif sc is SourceSyntaxClass.ALLOCATE:
            alkw: dict[str, Any] = {}
            alloc_type_s = ""
            alloc_clen: Any = None
            ok = True
            for f in fields:
                fk = f.key
                if fk == "length_selector":
                    ok = False
                    break
                if fk == "alloc_char_len":
                    alloc_clen = _project_ast_only_fast(
                        f.value, source_file, depth + 1,
                        allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                        slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                    continue
                if fk == "alloc_type":
                    alloc_type_s = cast(str, f.value.value) if type(f.value) is SyntaxScalar else ""
                    continue
                alkw[fk] = _project_ast_only_fast(
                    f.value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            if ok and "allocations" in alkw:
                alkw["allocations"] = [
                    {"name": a[0], "shape": a[1], "target": a[2],
                     "char_len": alloc_clen, "alloc_type": alloc_type_s}
                    for a in alkw["allocations"]
                ]
                if source_file and "source_file" not in alkw:
                    alkw["source_file"] = source_file
                al_p = Allocate(**alkw)
                if val.source_tokens:
                    sp = val.source_tokens[0].origin.source_span
                    if not al_p.line:
                        al_p.line = sp.start_line
                    if not al_p.col:
                        al_p.col = sp.start_column
                if source_file and not al_p.line:
                    al_p.line = 1
                return al_p
        elif sc is SourceSyntaxClass.DEALLOCATE:
            dakw: dict[str, Any] = {}
            for f in fields:
                dakw[f.key] = _project_ast_only_fast(
                    f.value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            if "allocations" in dakw:
                dakw["allocations"] = [
                    {"name": a[0], "shape": a[1], "target": a[2]}
                    for a in dakw["allocations"]
                ]
            if source_file and "source_file" not in dakw:
                dakw["source_file"] = source_file
            da_p = Deallocate(**dakw)
            if val.source_tokens:
                sp = val.source_tokens[0].origin.source_span
                if not da_p.line:
                    da_p.line = sp.start_line
                if not da_p.col:
                    da_p.col = sp.start_column
            if source_file and not da_p.line:
                da_p.line = 1
            return da_p
        elif sc is SourceSyntaxClass.FUNCTION:
            if _FIELD_VALUES.get() is None:
                fkw: dict[str, Any] = {}
                ok = True
                for f in fields:
                    fk = f.key
                    if fk in ("is_module_proc", "name_token"):
                        continue
                    if fk in ("return_kind_selector", "return_length_selector", "kind_selector", "length_selector"):
                        ok = False
                        break
                    fkw[fk] = _project_ast_only_fast(
                        f.value, source_file, depth + 1,
                        allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                        slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                if ok and "params" in fkw:
                    fkw["params"] = [
                        {"type": "variable", "name": p.upper()} if isinstance(p, str) else p
                        for p in fkw["params"]
                    ]
                    if source_file and "source_file" not in fkw:
                        fkw["source_file"] = source_file
                    fn_p = Function(**fkw)
                    if val.source_tokens:
                        sp = val.source_tokens[0].origin.source_span
                        if not fn_p.line:
                            fn_p.line = sp.start_line
                        if not fn_p.col:
                            fn_p.col = sp.start_column
                    if source_file and not fn_p.line:
                        fn_p.line = 1
                    return fn_p
        elif sc is SourceSyntaxClass.TYPEMEMBER:
            tmkw: dict[str, Any] = {}
            ok = True
            for f in fields:
                fk = f.key
                if fk in ("kind_selector", "length_selector"):
                    ok = False
                    break
                if fk == "dimension" and slot_sink is not None and type(f.value) is SyntaxSequence and f.value.items:
                    ok = False
                    break
                tmkw[fk] = _project_ast_only_fast(
                    f.value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            if ok:
                return TypeMember(**tmkw)
        elif sc is SourceSyntaxClass.TYPEDECLARATION:
            tdkw: dict[str, Any] = {}
            for f in fields:
                tdkw[f.key] = _project_ast_only_fast(
                    f.value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            if source_file and "source_file" not in tdkw:
                tdkw["source_file"] = source_file
            td_p = TypeDeclaration(**tdkw)
            if val.source_tokens:
                sp = val.source_tokens[0].origin.source_span
                if not td_p.line:
                    td_p.line = sp.start_line
                if not td_p.col:
                    td_p.col = sp.start_column
            if source_file and not td_p.line:
                td_p.line = 1
            return td_p
        elif sc is SourceSyntaxClass.SUBSTRINGREF:
            sskw: dict[str, Any] = {}
            ss_paren_v: Any = None
            for f in fields:
                if f.key == "parenthesized":
                    ss_paren_v = f.value
                    continue
                sskw[f.key] = _project_ast_only_fast(
                    f.value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            ss_p = SubstringRef(**sskw)
            if val.source_tokens:
                sp = val.source_tokens[0].origin.source_span
                ss_p.line = sp.start_line
                ss_p.col = sp.start_column
            if type(ss_paren_v) is SyntaxScalar and type(ss_paren_v.value) is bool:
                ss_p.__dict__["parenthesized"] = ss_paren_v.value
            return ss_p
        elif sc is SourceSyntaxClass.IMPLIEDDO:
            idkw: dict[str, Any] = {}
            for f in fields:
                idkw[f.key] = _project_ast_only_fast(
                    f.value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            id_p = ImpliedDo(**idkw)
            if val.source_tokens:
                sp = val.source_tokens[0].origin.source_span
                id_p.line = sp.start_line
                id_p.col = sp.start_column
            return id_p
        elif sc is SourceSyntaxClass.POINTERASSIGNMENT:
            pakw: dict[str, Any] = {}
            for f in fields:
                pakw[f.key] = _project_ast_only_fast(
                    f.value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            if source_file and "source_file" not in pakw:
                pakw["source_file"] = source_file
            pa_p = PointerAssignment(**pakw)
            if val.source_tokens:
                sp = val.source_tokens[0].origin.source_span
                if not pa_p.line:
                    pa_p.line = sp.start_line
                if not pa_p.col:
                    pa_p.col = sp.start_column
            if source_file and not pa_p.line:
                pa_p.line = 1
            return pa_p
        elif sc is SourceSyntaxClass.ACCESSIBILITYSTMT:
            ackw: dict[str, Any] = {}
            for f in fields:
                ackw[f.key] = _project_ast_only_fast(
                    f.value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            if source_file and "source_file" not in ackw:
                ackw["source_file"] = source_file
            acs_p = AccessibilityStmt(**ackw)
            if val.source_tokens:
                sp = val.source_tokens[0].origin.source_span
                if not acs_p.line:
                    acs_p.line = sp.start_line
                if not acs_p.col:
                    acs_p.col = sp.start_column
            if source_file and not acs_p.line:
                acs_p.line = 1
            return acs_p
        elif sc is SourceSyntaxClass.DATASTMT:
            dtkw: dict[str, Any] = {}
            for f in fields:
                dtkw[f.key] = _project_ast_only_fast(
                    f.value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            if source_file and "source_file" not in dtkw:
                dtkw["source_file"] = source_file
            dt_p = DataStmt(**dtkw)
            if val.source_tokens:
                sp = val.source_tokens[0].origin.source_span
                if not dt_p.line:
                    dt_p.line = sp.start_line
                if not dt_p.col:
                    dt_p.col = sp.start_column
            if source_file and not dt_p.line:
                dt_p.line = 1
            return dt_p
        elif sc is SourceSyntaxClass.EQUIVALENCE:
            eqkw: dict[str, Any] = {}
            for f in fields:
                eqkw[f.key] = _project_ast_only_fast(
                    f.value, source_file, depth + 1,
                    allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
                    slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
            return {"__type__": "Equivalence", **eqkw}
    return _project_value(
        val, allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
        source_file=source_file, slot_sink=slot_sink, active_guard=active_guard,
        active_arm_path=active_arm_path, record_expr_slots=False,
        _skip_ast_fast=True, _ast_depth=depth + 1)


def _project_value(
    value: SyntaxBuildValue,
    *,
    allow_nested_choice: bool = False,
    choice_factory: Callable[
        [tuple[str | int, ...], tuple[tuple[Any, tuple[Any, ...], SourceDiagnostic], ...]],
        Any,
    ] | None = None,
    source_file: str = "",
    slot_sink: Callable[..., None] | None = None,
    active_guard: Any = None,
    active_arm_path: tuple[Any, ...] = (),
    record_expr_slots: bool = True,
    _skip_ast_fast: bool = False,
    _ast_depth: int = 0,
) -> ASTNode | Any | None:
    if not record_expr_slots and not _skip_ast_fast:
        return _project_ast_only_fast(
            value, source_file, 0,
            allow_nested_choice=allow_nested_choice, choice_factory=choice_factory,
            slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
    expr_sink = slot_sink if record_expr_slots else None
    work: list[tuple[SyntaxBuildValue | SelectorProductionResult, bool, bool, Any, bool]] = [
        (value, allow_nested_choice, False, None, False),
    ]
    results: list[Any] = []
    lhs_member_array_ids: set[int] = set()
    while work:
        current, allow_choice, finishing, frame, in_expr = work.pop()
        if finishing:
            kind, count, metadata = frame
            children = results[-count:] if count else []
            if count:
                del results[-count:]
            projected: Any
            if kind == "binop":
                node_obj, op_s = metadata
                bin_p = BinaryOp(op=op_s, left=children[0], right=children[1])
                if node_obj.source_tokens:
                    first_span = node_obj.source_tokens[0].origin.source_span
                    bin_p.line = first_span.start_line
                    bin_p.col = first_span.start_column
                if expr_sink is not None and not in_expr:
                    expr_sink("expr", bin_p, node_obj, active_guard, active_arm_path, None, None)
                projected = bin_p
            elif kind == "unaryop":
                node_obj, op_s = metadata
                un_p = UnaryOp(op=op_s, operand=children[0])
                if node_obj.source_tokens:
                    first_span = node_obj.source_tokens[0].origin.source_span
                    un_p.line = first_span.start_line
                    un_p.col = first_span.start_column
                if expr_sink is not None and not in_expr:
                    expr_sink("expr", un_p, node_obj, active_guard, active_arm_path, None, None)
                projected = un_p
            elif kind == "arrayref":
                node_obj, name_s, idx_seq = metadata
                args, _kw, _pa, _bv = children[0]
                ar_p = ArrayRef(name=name_s, indices=args)
                if node_obj.source_tokens:
                    first_span = node_obj.source_tokens[0].origin.source_span
                    ar_p.line = first_span.start_line
                    ar_p.col = first_span.start_column
                if expr_sink is not None and not in_expr and id(node_obj) not in lhs_member_array_ids:
                    expr_sink(
                        "expr_list", ar_p.indices, idx_seq,
                        active_guard, active_arm_path, ar_p, "indices",
                    )
                projected = ar_p
            elif kind == "funccall":
                node_obj, name_s = metadata
                args, kw, parens, _bv = children[0]
                fc_p = FunctionCall(
                    name=name_s, args=args, keyword_args=kw, paren_args=parens)
                if node_obj.source_tokens:
                    first_span = node_obj.source_tokens[0].origin.source_span
                    fc_p.line = first_span.start_line
                    fc_p.col = first_span.start_column
                if expr_sink is not None and not in_expr:
                    expr_sink("expr", fc_p, node_obj, active_guard, active_arm_path, None, None)
                projected = fc_p
            elif kind == "assign":
                node_obj, is_assign_s, lbl_v, line_v, col_v = metadata
                asg_p = Assignment(
                    target=children[0], value=children[1], is_assign_stmt=is_assign_s,
                    label=lbl_v, line=line_v, col=col_v, source_file=source_file,
                )
                if node_obj.source_tokens:
                    first_span = node_obj.source_tokens[0].origin.source_span
                    if not asg_p.line:
                        asg_p.line = first_span.start_line
                    if not asg_p.col:
                        asg_p.col = first_span.start_column
                if source_file and not asg_p.line:
                    asg_p.line = 1
                projected = asg_p
            elif kind == "call":
                node_obj, cname, lbl_v, line_v, col_v = metadata
                cargs, keywords, parens, by_val = children[0]
                call_p = Call(
                    name=cname, args=cargs, keyword_args=keywords,
                    paren_args=parens, by_val_args=by_val,
                    label=lbl_v, line=line_v, col=col_v, source_file=source_file,
                )
                if node_obj.source_tokens:
                    first_span = node_obj.source_tokens[0].origin.source_span
                    if not call_p.line:
                        call_p.line = first_span.start_line
                    if not call_p.col:
                        call_p.col = first_span.start_column
                if source_file and not call_p.line:
                    call_p.line = 1
                projected = call_p
            elif kind == "doloop":
                node_obj, vname, has_start, has_end, has_step, dlbl, dslbl, cname, line_v, col_v = metadata
                ci = 0
                dstart = children[ci] if has_start else None
                if has_start:
                    ci += 1
                dend = children[ci] if has_end else None
                if has_end:
                    ci += 1
                dstep = children[ci] if has_step else None
                if has_step:
                    ci += 1
                dbody = children[ci]
                do_p = DoLoop(
                    var_name=vname, start=dstart, end=dend, step=dstep, body=dbody,
                    label=dlbl, stmt_label=dslbl, construct_name=cname,
                    line=line_v, col=col_v, source_file=source_file,
                )
                if node_obj.source_tokens:
                    first_span = node_obj.source_tokens[0].origin.source_span
                    if not do_p.line:
                        do_p.line = first_span.start_line
                    if not do_p.col:
                        do_p.col = first_span.start_column
                if source_file and not do_p.line:
                    do_p.line = 1
                projected = do_p
            elif kind == "ifblock":
                node_obj, has_else, ielbl, lbl_v, line_v, col_v = metadata
                if_p = IfBlock(
                    condition=children[0], then_body=children[1],
                    else_if_blocks=[], else_body=children[2] if has_else else [],
                    endif_label=ielbl, label=lbl_v, line=line_v, col=col_v,
                    source_file=source_file,
                )
                if node_obj.source_tokens:
                    first_span = node_obj.source_tokens[0].origin.source_span
                    if not if_p.line:
                        if_p.line = first_span.start_line
                    if not if_p.col:
                        if_p.col = first_span.start_column
                if source_file and not if_p.line:
                    if_p.line = 1
                projected = if_p
            elif kind == "arrayctor":
                node_obj = metadata
                ac_p = ArrayConstructor(values=children[0])
                if node_obj.source_tokens:
                    first_span = node_obj.source_tokens[0].origin.source_span
                    ac_p.line = first_span.start_line
                    ac_p.col = first_span.start_column
                if expr_sink is not None and not in_expr:
                    expr_sink("expr", ac_p, node_obj, active_guard, active_arm_path, None, None)
                projected = ac_p
            elif kind == "iostmt":
                (node_obj, io_t, has_unit, has_io_list, fmt_s, fmt_l,
                 iostat_v, end_l, err_l, nml_g, file_v, status_v,
                 form_v, access_v, advance_v, lbl_v, line_v, col_v) = metadata
                ci = 0
                unit_v = children[ci] if has_unit else None
                if has_unit:
                    ci += 1
                io_list_v = children[ci] if has_io_list else []
                io_p = IoStatement(
                    io_type=io_t, unit=unit_v, fmt=fmt_s, fmt_label=fmt_l,
                    io_list=io_list_v, iostat_var=iostat_v,
                    end_label=end_l, err_label=err_l, nml_group=nml_g,
                    file=file_v, status=status_v, form=form_v,
                    access=access_v, advance=advance_v,
                    label=lbl_v, line=line_v, col=col_v, source_file=source_file,
                )
                if node_obj.source_tokens:
                    first_span = node_obj.source_tokens[0].origin.source_span
                    if not io_p.line:
                        io_p.line = first_span.start_line
                    if not io_p.col:
                        io_p.col = first_span.start_column
                if source_file and not io_p.line:
                    io_p.line = 1
                projected = io_p
            elif kind == "decl":
                (node_obj, vt, kv, kn, ki, ln, lnm, linq, ldef,
                 attrs_v, cname, is_poly, lbl_v, line_v, col_v, eff_src) = metadata
                vars_v = children[0]
                decl_p = Declaration(
                    var_type=vt, kind=kv, kind_name=kn, kind_inquiry=ki,
                    length=ln, length_name=lnm, length_inquiry=linq, length_deferred=ldef,
                    attributes=attrs_v, variables=vars_v, common_name=cname,
                    is_polymorphic=is_poly,
                    label=lbl_v, line=line_v, col=col_v, source_file=eff_src,
                )
                if node_obj.source_tokens:
                    first_span = node_obj.source_tokens[0].origin.source_span
                    if not decl_p.line:
                        decl_p.line = first_span.start_line
                    if not decl_p.col:
                        decl_p.col = first_span.start_column
                if eff_src and not decl_p.line:
                    decl_p.line = 1
                if vt not in _NON_TYPE_DECLS:
                    from src.ast_nodes import FortranType
                    decl_p.fortran_type = FortranType.from_decl(
                        vt, kv, ln, decl_p.dimension, deferred=ldef)
                    for vi in decl_p.variables:
                        if isinstance(vi, VariableInfo) and vi.fortran_type is None:
                            vi_ln = vi.char_len if isinstance(vi.char_len, int) and vi.char_len else ln
                            vi.fortran_type = FortranType.from_decl(
                                vt, kv, vi_ln, vi.dimension, deferred=ldef)
                projected = decl_p
            elif kind == "varinfo":
                node_obj, name_s, char_len_v, dim_seq = metadata
                vi_p = VariableInfo(
                    name=name_s, dimension=children[0], initial_value=children[1],
                    char_len=char_len_v, fortran_type=None,
                )
                if slot_sink is not None and not in_expr and type(dim_seq) is SyntaxSequence and vi_p.dimension:
                    _project_dim_slots(
                        dim_seq, vi_p.dimension, vi_p, "dimension", (),
                        expr_sink if expr_sink is not None else (lambda *a, **kw: None),
                        active_guard, active_arm_path, source_file,
                    )
                projected = vi_p
            elif kind == "sequence":
                projected = children
            elif kind == "mapping":
                projected = dict(zip(metadata, children))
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
                by_val = [index for index, item in enumerate(actuals.items)
                          if isinstance(item.by_val, SyntaxTokenValue)]
                projected = children, keywords, parens, by_val
            elif kind == "member-array-ref":
                fields, keyword_is_actuals, is_lhs_target = metadata
                target, member, indices, keyword_value = children
                if type(fields["keyword_args"]) is SyntaxAbsent:
                    keywords = []
                elif keyword_is_actuals:
                    keyword_values, keyword_positions, _, _ = keyword_value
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
                if expr_sink is not None and not in_expr:
                    if is_lhs_target and type(fields["indices"]) is SyntaxSequence:
                        actual_seq = SyntaxActualArgumentSequence(tuple(
                            ActualArgumentProductionResult(it, SyntaxAbsent(), False)
                            for it in fields["indices"].items
                        ))
                        expr_sink(
                            "expr_list", projected["indices"], actual_seq,
                            active_guard, active_arm_path, projected, "indices",
                        )
                    else:
                        expr_sink("expr", projected, current, active_guard, active_arm_path, None, None)
            else:
                node, fields, node_type, keys, complex_value, slot_vals, pending_indices = metadata
                for p_idx, p_val in zip(pending_indices, children):
                    slot_vals[p_idx] = p_val
                children = slot_vals
                kwargs: dict[str, Any] = {}
                kind_selector_value: Any = None
                return_kind_selector_value: Any = None
                length_selector_args: tuple[Any, Any, Any] | None = None
                for key, child in zip(keys, children):
                    if key in ("kind_selector", "return_kind_selector"):
                        if child is not None:
                            if key == "kind_selector":
                                kind_selector_value = child
                            else:
                                return_kind_selector_value = child
                    elif key in ("length_selector", "return_length_selector"):
                        if not isinstance(child, list) or len(child) != 2:
                            raise SyntaxProjectionError("character selector lost its value ports")
                        if key == "length_selector":
                            length_selector_args = (fields[key], child[0], child[1])
                    elif (node.syntax_class in (SourceSyntaxClass.FUNCTIONCALL, SourceSyntaxClass.CALL)
                            and key == "args"
                            and type(fields[key]) is SyntaxActualArgumentSequence):
                        args, keywords, parens, by_val = child
                        kwargs[key] = args
                        kwargs["keyword_args"] = keywords
                        kwargs["paren_args"] = parens
                        if node.syntax_class is SourceSyntaxClass.CALL:
                            kwargs["by_val_args"] = by_val
                    elif (node.syntax_class is SourceSyntaxClass.ARRAYREF
                            and key == "indices"
                            and type(fields[key]) is SyntaxActualArgumentSequence):
                        args, _keywords, _parens, _by_val = child
                        kwargs[key] = args
                    elif (node.syntax_class in (SourceSyntaxClass.FUNCTIONCALL, SourceSyntaxClass.CALL)
                            and key in ("keyword_args", "paren_args", "by_val_args")
                            and type(fields.get("args")) is SyntaxActualArgumentSequence):
                        continue
                    elif key == "value" and complex_value:
                        kwargs[key] = tuple(child)
                    else:
                        kwargs[key] = child
                if return_kind_selector_value is not None:
                    tmp_rk: dict[str, Any] = {}
                    _apply_kind_selector(tmp_rk, return_kind_selector_value)
                    if tmp_rk.get("kind"):
                        kwargs["return_kind"] = tmp_rk["kind"]
                if kind_selector_value is not None:
                    if node.syntax_class is SourceSyntaxClass.TYPEMEMBER:
                        tmp_tm_k: dict[str, Any] = {}
                        _apply_kind_selector(tmp_tm_k, kind_selector_value)
                        kwargs["kind"] = tmp_tm_k.get("kind", 0)
                        kwargs["kind_name"] = tmp_tm_k.get("kind_name", "")
                    else:
                        _apply_kind_selector(kwargs, kind_selector_value)
                if length_selector_args is not None:
                    if node.syntax_class is SourceSyntaxClass.VARIABLEINFO:
                        tmp_vi: dict[str, Any] = {}
                        _apply_length_selector(tmp_vi, *length_selector_args)
                        if tmp_vi.get("length_deferred"):
                            kwargs["char_len"] = ":"
                        elif tmp_vi.get("length", 0) == -1:
                            kwargs["char_len"] = "*"
                        elif tmp_vi.get("length", 0) > 0:
                            kwargs["char_len"] = tmp_vi["length"]
                        elif tmp_vi.get("length_name"):
                            kwargs["char_len"] = Identifier(name=tmp_vi["length_name"])
                        elif tmp_vi.get("length_expr") is not None:
                            kwargs["char_len"] = 0
                    elif node.syntax_class is SourceSyntaxClass.TYPEMEMBER:
                        tmp_tm_l: dict[str, Any] = {}
                        _apply_length_selector(tmp_tm_l, *length_selector_args)
                        if "kind" in tmp_tm_l:
                            kwargs["kind"] = tmp_tm_l["kind"]
                        if "kind_name" in tmp_tm_l:
                            kwargs["kind_name"] = tmp_tm_l["kind_name"]
                        if tmp_tm_l.get("length_deferred"):
                            kwargs["char_len"] = ":"
                        elif tmp_tm_l.get("length", 0) == -1:
                            kwargs["char_len"] = "*"
                        elif tmp_tm_l.get("length", 0) > 0:
                            kwargs["char_len"] = tmp_tm_l["length"]
                        else:
                            kwargs["char_len"] = 0
                        kwargs["length_name"] = tmp_tm_l.get("length_name", "")
                        kwargs["length_inquiry"] = tmp_tm_l.get("length_inquiry", False)
                        kwargs["length_expr"] = tmp_tm_l.get("length_expr", None)
                    elif node.syntax_class is SourceSyntaxClass.ALLOCATE:
                        pass
                    else:
                        _apply_length_selector(kwargs, *length_selector_args)
                sc = node.syntax_class
                extra_io_attrs: dict[str, Any] = {}
                if sc in _SPECIAL_PROJECT_CLASSES:
                    if sc is SourceSyntaxClass.LITERAL:
                        _project_literal_kind(fields, kwargs)
                    if sc is SourceSyntaxClass.ASTNODE and isinstance(
                            kwargs.get("node_type"), str):
                        nt_name = kwargs["node_type"]
                        kwargs["node_type"] = NodeType[nt_name]
                    if sc is SourceSyntaxClass.IFBLOCK and "else_if_blocks" in kwargs:
                        kwargs["else_if_blocks"] = [
                            IfBlock(condition=b[0], then_body=list(b[1]))
                            for b in kwargs["else_if_blocks"]
                        ]
                    if sc is SourceSyntaxClass.SELECTCASE and "cases" in kwargs:
                        kwargs["cases"] = [
                            ([{"low": s[0], "high": (s[1] if len(s) > 1 else s[0])} for s in c[0]], c[1])
                            for c in kwargs["cases"]
                        ]
                    if sc is SourceSyntaxClass.SELECTTYPE and "branches" in kwargs:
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
                    if sc is SourceSyntaxClass.FORALLCONSTRUCT and "indices" in kwargs:
                        kwargs["indices"] = [
                            (idx[0], idx[1], idx[2], idx[3])
                            for idx in kwargs["indices"]
                        ]
                    alloc_char_len = kwargs.pop("alloc_char_len", None)
                    alloc_type = kwargs.pop("alloc_type", "")
                    if sc is SourceSyntaxClass.ALLOCATE and length_selector_args is not None:
                        tmp_kw: dict[str, Any] = {}
                        _apply_length_selector(tmp_kw, *length_selector_args)
                        if tmp_kw.get("length_name"):
                            alloc_char_len = Identifier(name=tmp_kw["length_name"])
                        elif tmp_kw.get("length_expr") is not None:
                            alloc_char_len = tmp_kw["length_expr"]
                        elif tmp_kw.get("length_deferred") or tmp_kw.get("length", 0) == -1:
                            alloc_char_len = Literal(value=0, lit_type="INTEGER")
                        elif tmp_kw.get("length", 0) > 0:
                            alloc_char_len = Literal(value=tmp_kw["length"], lit_type="INTEGER")
                        elif tmp_kw.get("length_specified"):
                            alloc_char_len = Literal(value=0, lit_type="INTEGER")
                        else:
                            alloc_char_len = Literal(value=1, lit_type="INTEGER")
                    if sc in (SourceSyntaxClass.DEALLOCATE, SourceSyntaxClass.ALLOCATE) and "allocations" in kwargs:
                        if sc is SourceSyntaxClass.ALLOCATE:
                            kwargs["allocations"] = [
                                {"name": a[0], "shape": a[1], "target": a[2],
                                 "char_len": alloc_char_len, "alloc_type": alloc_type}
                                for a in kwargs["allocations"]
                            ]
                        else:
                            kwargs["allocations"] = [
                                {"name": a[0], "shape": a[1], "target": a[2]}
                                for a in kwargs["allocations"]
                            ]
                    if sc is SourceSyntaxClass.USESTMT and "rename_pairs" in kwargs:
                        kwargs["rename_pairs"] = [
                            (p[0], p[1]) for p in kwargs["rename_pairs"]
                        ]
                    if sc is SourceSyntaxClass.POINTERSTMT and "pairs" in kwargs:
                        kwargs["pairs"] = [
                            {"pointer": p[0], "pointee": p[1], "dims": p[2]}
                            for p in kwargs["pairs"]
                        ]
                    if (sc in (SourceSyntaxClass.SUBROUTINE, SourceSyntaxClass.FUNCTION)
                            and "params" in kwargs):
                        resolved_params: list[Any] = []
                        alt_running = 0
                        fv = _FIELD_VALUES.get()
                        for p in kwargs["params"]:
                            if isinstance(p, str) and fv is not None and p in fv[0]:
                                resolved_params.append(fv[0][p])
                                alt_running = max(alt_running, fv[1].get(p, alt_running))
                            elif p == "*":
                                alt_running += 1
                                resolved_params.append({"type": "alt_return", "index": alt_running})
                            elif isinstance(p, str):
                                resolved_params.append({"type": "variable", "name": p.upper()})
                            else:
                                resolved_params.append(p)
                        kwargs["params"] = resolved_params
                        if sc is SourceSyntaxClass.SUBROUTINE:
                            kwargs["alternate_returns"] = alt_running
                    if sc is SourceSyntaxClass.INTERFACEBLOCK:
                        if "proc_params" in kwargs and isinstance(kwargs["proc_params"], dict):
                            kwargs["proc_params"] = {
                                pn: [(item[0], list(item[1])) for item in plist]
                                for pn, plist in kwargs["proc_params"].items()
                            }
                        if "uses" in kwargs and isinstance(kwargs["uses"], list):
                            kwargs["uses"] = set(kwargs["uses"])
                    if sc is SourceSyntaxClass.IOSTATEMENT and "extra_specs" in kwargs:
                        extra = kwargs.pop("extra_specs")
                        if isinstance(extra, dict):
                            dc_fields = IoStatement.__dataclass_fields__
                            for ek, ev in extra.items():
                                if ek in dc_fields:
                                    kwargs[ek] = ev
                                else:
                                    extra_io_attrs[ek] = ev
                if (sc is SourceSyntaxClass.DECLARATION
                        and node.projection_source_file):
                    kwargs["source_file"] = node.projection_source_file
                elif (source_file and "source_file" not in kwargs
                      and sc not in _EXPRESSION_SYNTAX_CLASSES
                      and isinstance(node_type, type) and issubclass(node_type, ASTNode)):
                    kwargs["source_file"] = source_file
                projected = node_type(**kwargs)
                for ek, ev in extra_io_attrs.items():
                    setattr(projected, ek, ev)
                if isinstance(projected, ASTNode):
                    if node.source_tokens:
                        first_span = node.source_tokens[0].origin.source_span
                        if not projected.line:
                            projected.line = first_span.start_line
                        if not projected.col:
                            projected.col = first_span.start_column
                    if source_file and sc not in _EXPRESSION_SYNTAX_CLASSES:
                        if not projected.source_file:
                            projected.source_file = source_file
                        if not projected.line:
                            projected.line = 1
                if sc is SourceSyntaxClass.DECLARATION:
                    vt = str(kwargs.get("var_type", ""))
                    if vt == "CHARACTER" and kwargs.get("length", 0):
                        for vi in kwargs.get("variables", ()):
                            if isinstance(vi, VariableInfo) and vi.char_len == 0:
                                vi.char_len = kwargs["length"]
                    _meta = {"COMMON", "NAMELIST", "PARAMETER", "IMPLICIT", "EXTERNAL", "EQUIVALENCE", "DATA", "SAVE", "INTRINSIC", "USE", ""}
                    if vt not in _meta and projected.fortran_type is None:
                        from src.ast_nodes import FortranType
                        k = int(kwargs.get("kind", 0) or 0)
                        ln = int(kwargs.get("length", 0) or 0)
                        ldef = bool(kwargs.get("length_deferred", False))
                        projected.fortran_type = FortranType.from_decl(
                            vt, k, ln, projected.dimension, deferred=ldef)
                        for vi in projected.variables:
                            if isinstance(vi, VariableInfo) and vi.fortran_type is None:
                                vi_ln = vi.char_len if isinstance(vi.char_len, int) and vi.char_len else ln
                                vi.fortran_type = FortranType.from_decl(
                                    vt, k, vi_ln, vi.dimension, deferred=ldef)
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
                if slot_sink is not None and not in_expr:
                    if (node.syntax_class is SourceSyntaxClass.ARRAYREF
                            and type(fields.get("indices")) is SyntaxActualArgumentSequence):
                        if expr_sink is not None:
                            expr_sink(
                                "expr_list", projected.indices, fields["indices"],
                                active_guard, active_arm_path, projected, "indices",
                            )
                    elif node.syntax_class is SourceSyntaxClass.ARRAYREF and id(node) in lhs_member_array_ids:
                        pass
                    elif node.syntax_class in _EXPRESSION_SYNTAX_CLASSES and (
                            node.syntax_class is not SourceSyntaxClass.LITERAL or bool(node.source_tokens)):
                        if expr_sink is not None:
                            expr_sink("expr", projected, node, active_guard, active_arm_path, None, None)
                    elif (node.syntax_class is SourceSyntaxClass.STOP
                            and "message_expr" in fields):
                        if expr_sink is not None:
                            msg_node = fields["message_expr"]
                            msg_proj = _project_value(
                                msg_node, allow_nested_choice=False, source_file=source_file)
                            expr_sink(
                                "expr", msg_proj, msg_node,
                                active_guard, active_arm_path, projected, "message",
                            )
                    elif node.syntax_class is SourceSyntaxClass.ALLOCATE:
                        ls = fields.get("length_selector")
                        if type(ls) is SelectorProductionResult and length_selector_args is not None:
                            tmp_ls: dict[str, Any] = {}
                            _apply_length_selector(tmp_ls, *length_selector_args)
                            slot_sink(
                                "type_selector",
                                (tmp_ls.get("length", 0), tmp_ls.get("length_name", ""),
                                 tmp_ls.get("length_inquiry", False), tmp_ls.get("length_expr")),
                                ls, active_guard, active_arm_path, projected, "length_selector",
                                source_paths=_selector_source_paths(ls, active_arm_path),
                            )
                    elif node.syntax_class in (SourceSyntaxClass.ASSIGNMENT, SourceSyntaxClass.POINTERASSIGNMENT):
                        if expr_sink is not None:
                            val_node = fields.get("value")
                            if type(val_node) is SyntaxChoice:
                                expr_sink(
                                    "expr", projected.value, val_node,
                                    active_guard, active_arm_path, None, None,
                                )
                    elif node.syntax_class is SourceSyntaxClass.IOSTATEMENT:
                        owned_map = fields.get("owned_spec_exprs")
                        if type(owned_map) is SyntaxMapping:
                            from src.ast_nodes import ast_node_to_dict
                            for skey, snode in owned_map.entries:
                                sproj = _project_value(
                                    snode, allow_nested_choice=False, source_file=source_file)
                                setattr(projected, skey, ast_node_to_dict(sproj))
                                if expr_sink is not None:
                                    expr_sink(
                                        "expr", sproj, snode,
                                        active_guard, active_arm_path, projected, skey,
                                    )
                    elif node.syntax_class is SourceSyntaxClass.FUNCTION:
                        rks = fields.get("return_kind_selector")
                        if type(rks) is SelectorProductionResult:
                            rk_node = _project_value(
                                rks.expression, allow_nested_choice=True,
                                choice_factory=choice_factory, source_file=source_file)
                            tmp_rk2: dict[str, Any] = {}
                            _apply_kind_selector(tmp_rk2, rk_node)
                            slot_sink(
                                "type_selector",
                                (tmp_rk2.get("kind", 0), tmp_rk2.get("kind_name", ""),
                                 tmp_rk2.get("kind_inquiry", ""), tmp_rk2.get("kind_expr")),
                                rks, active_guard, active_arm_path, projected, "return_kind_selector",
                                source_paths=_selector_source_paths(rks, active_arm_path),
                            )
                        rls = fields.get("return_length_selector")
                        if isinstance(rls, SelectorProductionResult):
                            rl_seq = _project_value(
                                rls.expression, allow_nested_choice=True,
                                choice_factory=choice_factory, source_file=source_file)
                            assert isinstance(rl_seq, (list, tuple))
                            tmp_rl2: dict[str, Any] = {}
                            _apply_length_selector(tmp_rl2, rls, rl_seq[0], rl_seq[1])
                            slot_sink(
                                "type_selector",
                                (tmp_rl2.get("length", 0), tmp_rl2.get("length_name", ""),
                                 tmp_rl2.get("length_inquiry", False), tmp_rl2.get("length_expr")),
                                rls, active_guard, active_arm_path, projected, "return_length_selector",
                                source_paths=_selector_source_paths(rls, active_arm_path),
                            )
                    elif node.syntax_class is SourceSyntaxClass.INTERFACEBLOCK:
                        pb_seq = fields.get("proc_bodies")
                        if isinstance(pb_seq, SyntaxSequence):
                            for pnode in pb_seq.items:
                                if isinstance(pnode, SyntaxNode) and pnode.syntax_class is SourceSyntaxClass.FUNCTION:
                                    pf = {f.key: f.value for f in pnode.fields}
                                    rks = pf.get("return_kind_selector")
                                    ntok = pf.get("name_token")
                                    if isinstance(rks, SelectorProductionResult) and isinstance(ntok, SyntaxNameSyntax):
                                        rk_node = _project_value(
                                            rks.expression, allow_nested_choice=True,
                                            choice_factory=choice_factory, source_file=source_file)
                                        tmp_rk3: dict[str, Any] = {}
                                        _apply_kind_selector(tmp_rk3, rk_node)
                                        slot_sink(
                                            "type_selector",
                                            (tmp_rk3.get("kind", 0), tmp_rk3.get("kind_name", ""),
                                             tmp_rk3.get("kind_inquiry", ""), tmp_rk3.get("kind_expr")),
                                            rks, active_guard, active_arm_path, projected,
                                            "proc_return_kind_selector",
                                            site_anchor=ntok,
                                            source_paths=_selector_source_paths(rks, active_arm_path),
                                        )
                        pdims_map = fields.get("proc_param_dims")
                        if type(pdims_map) is SyntaxMapping and isinstance(projected.proc_param_dims, dict):
                            sink_d = expr_sink if expr_sink is not None else (lambda *a, **kw: None)
                            for pname, pdict_val in pdims_map.entries:
                                if type(pdict_val) is not SyntaxMapping or pname not in projected.proc_param_dims:
                                    continue
                                for dname, shape_seq in pdict_val.entries:
                                    if type(shape_seq) is not SyntaxSequence or dname not in projected.proc_param_dims[pname]:
                                        continue
                                    _project_dim_slots(
                                        shape_seq, projected.proc_param_dims[pname][dname],
                                        projected, "proc_param_dims", (pname, dname),
                                        sink_d, active_guard, active_arm_path, source_file,
                                    )
                    elif node.syntax_class in (SourceSyntaxClass.TYPEMEMBER, SourceSyntaxClass.VARIABLEINFO):
                        dim_seq = fields.get("dimension")
                        if type(dim_seq) is SyntaxSequence and getattr(projected, "dimension", None):
                            _project_dim_slots(
                                dim_seq, projected.dimension, projected, "dimension", (),
                                expr_sink if expr_sink is not None else (lambda *a, **kw: None),
                                active_guard, active_arm_path, source_file,
                            )
                        ks = fields.get("kind_selector")
                        if type(ks) is SelectorProductionResult:
                            slot_sink(
                                "type_selector",
                                (kwargs.get("kind", 0), kwargs.get("kind_name", ""),
                                 kwargs.get("kind_inquiry", ""), kwargs.get("kind_expr")),
                                ks, active_guard, active_arm_path, projected, "kind_selector",
                                source_paths=_selector_source_paths(ks, active_arm_path),
                            )
                        ls = fields.get("length_selector")
                        if type(ls) is SelectorProductionResult and length_selector_args is not None:
                            tmp_ls2: dict[str, Any] = {}
                            _apply_length_selector(tmp_ls2, *length_selector_args)
                            slot_sink(
                                "type_selector",
                                (tmp_ls2.get("length", 0), tmp_ls2.get("length_name", ""),
                                 tmp_ls2.get("length_inquiry", False), tmp_ls2.get("length_expr")),
                                ls, active_guard, active_arm_path, projected, "length_selector",
                                source_paths=_selector_source_paths(ls, active_arm_path),
                            )
                    elif node.syntax_class is SourceSyntaxClass.DECLARATION:
                        dim_seq = fields.get("dimension")
                        if type(dim_seq) is SyntaxSequence and getattr(projected, "dimension", None):
                            _project_dim_slots(
                                dim_seq, projected.dimension, projected, "dimension", (),
                                expr_sink if expr_sink is not None else (lambda *a, **kw: None),
                                active_guard, active_arm_path, source_file,
                            )
                        ks = fields.get("kind_selector")
                        if type(ks) is SelectorProductionResult:
                            slot_sink(
                                "type_selector",
                                (kwargs.get("kind", 0), kwargs.get("kind_name", ""),
                                 kwargs.get("kind_inquiry", ""), kwargs.get("kind_expr")),
                                ks, active_guard, active_arm_path, projected, "kind_selector",
                                source_paths=_selector_source_paths(ks, active_arm_path),
                            )
                        ls = fields.get("length_selector")
                        if type(ls) is SelectorProductionResult:
                            slot_sink(
                                "type_selector",
                                (kwargs.get("length", 0), kwargs.get("length_name", ""),
                                 kwargs.get("length_inquiry", False), kwargs.get("length_expr")),
                                ls, active_guard, active_arm_path, projected, "length_selector",
                                source_paths=_selector_source_paths(ls, active_arm_path),
                            )
            results.append(projected)
            continue

        if type(current) is SelectorProductionResult:
            work.append((current, allow_choice, True, ("selector", 1, None), in_expr))
            work.append((current.expression, allow_choice, False, None, in_expr))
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
                arm_slot_sink = None if in_expr else slot_sink
                projected_arms: list[tuple[Any, tuple[Any, ...], SourceDiagnostic]] = []
                for arm in current.alternatives:
                    arm_path_next = (*active_arm_path, (arm.arm_id, arm.guard))
                    arm_guard_next = arm.guard
                    av = arm.value
                    if type(av) is StatementProductionResult:
                        if av.kind is StatementResultKind.NO_STATEMENT:
                            arm_items: tuple[Any, ...] = ()
                        elif av.kind is StatementResultKind.STATEMENT_SEGMENT:
                            arm_items = tuple(
                                project_guarded_syntax(
                                    it, choice_factory=choice_factory, source_file=source_file,
                                    slot_sink=arm_slot_sink, active_guard=arm_guard_next,
                                    active_arm_path=arm_path_next)
                                for it in cast(SyntaxSequence, av.value).items
                            )
                        else:
                            arm_items = (project_guarded_syntax(
                                av.value, choice_factory=choice_factory, source_file=source_file,
                                slot_sink=arm_slot_sink, active_guard=arm_guard_next,
                                active_arm_path=arm_path_next),)
                    elif type(av) is SyntaxSequence:
                        arm_items = tuple(
                            project_guarded_syntax(
                                it, choice_factory=choice_factory, source_file=source_file,
                                slot_sink=arm_slot_sink, active_guard=arm_guard_next,
                                active_arm_path=arm_path_next)
                            for it in av.items
                        )
                    else:
                        arm_items = (project_guarded_syntax(
                            av, choice_factory=choice_factory, source_file=source_file,
                            slot_sink=arm_slot_sink, active_guard=arm_guard_next,
                            active_arm_path=arm_path_next),)
                    projected_arms.append((arm.guard, arm_items, arm.diagnostic))
                results.append(choice_factory(current.continuation_key, tuple(projected_arms)))
            else:
                results.append(current)
        elif type(current) in (
                NoKindSuffix, NumericKindSuffix, NamedKindSuffix,
                NumericCharacterKindPrefix, NamedCharacterKindPrefix):
            raise SyntaxProjectionError(
                "literal kind syntax is only projectable through its owning Literal")
        elif type(current) is SyntaxMapping:
            # A registered untyped dictionary: its values are source data of
            # the owning statement, never independent expression slots.
            work.append((current, allow_choice, True,
                         ("mapping", len(current.entries),
                          tuple(key for key, _value in current.entries)), in_expr))
            work.extend((value, allow_choice, False, None, in_expr)
                        for _key, value in reversed(current.entries))
        elif type(current) is SyntaxSequence:
            items = current.items
            if not items:
                results.append([])
                continue
            if expr_sink is None and _ast_depth < 180:
                results.append([
                    _project_ast_only_fast(
                        item, source_file, _ast_depth + 1,
                        allow_nested_choice=allow_choice, choice_factory=choice_factory,
                        slot_sink=slot_sink, active_guard=active_guard, active_arm_path=active_arm_path)
                    for item in items
                ])
                continue
            work.append((current, allow_choice, True,
                         ("sequence", len(items), None), in_expr))
            work.extend((item, allow_choice, False, None, in_expr)
                        for item in reversed(items))
        elif type(current) is SyntaxActualArgumentSequence:
            aitems = current.items
            if not aitems:
                results.append(([], [], [], []))
                continue
            if expr_sink is None:
                a_out: list[Any] = []
                all_leaf = True
                for ait in aitems:
                    leaf = _project_leaf_ast(ait.expression)
                    if leaf is _LEAF_SENTINEL:
                        all_leaf = False
                        break
                    a_out.append(leaf)
                if all_leaf:
                    keywords = [
                        [item.keyword.token.value, index]
                        for index, item in enumerate(aitems)
                        if isinstance(item.keyword, SyntaxNameSyntax)
                    ]
                    parens = [index for index, item in enumerate(aitems) if item.parenthesized]
                    by_val = [index for index, item in enumerate(aitems) if isinstance(item.by_val, SyntaxTokenValue)]
                    results.append((a_out, keywords, parens, by_val))
                    continue
            work.append((current, allow_choice, True,
                         ("actuals", len(aitems), None), in_expr))
            work.extend((item.expression, allow_choice, False, None, in_expr)
                        for item in reversed(aitems))
        elif type(current) is SyntaxNode:
            sc = current.syntax_class
            if sc is SourceSyntaxClass.IDENTIFIER and len(current.fields) == 1:
                f0 = current.fields[0]
                if f0.key == "name":
                    name_fv = f0.value
                    if type(name_fv) is SyntaxNameSyntax:
                        tok = name_fv.token
                        projected_id = Identifier(
                            name=tok.value.lower() if tok.kind is TokenKind.KEYWORD else tok.value)
                        if current.source_tokens:
                            first_span = current.source_tokens[0].origin.source_span
                            projected_id.line = first_span.start_line
                            projected_id.col = first_span.start_column
                        if expr_sink is not None and not in_expr:
                            expr_sink("expr", projected_id, current, active_guard, active_arm_path, None, None)
                        results.append(projected_id)
                        continue
                    if type(name_fv) is SyntaxScalar and isinstance(name_fv.value, str):
                        projected_id = Identifier(name=name_fv.value)
                        if current.source_tokens:
                            first_span = current.source_tokens[0].origin.source_span
                            projected_id.line = first_span.start_line
                            projected_id.col = first_span.start_column
                        if expr_sink is not None and not in_expr:
                            expr_sink("expr", projected_id, current, active_guard, active_arm_path, None, None)
                        results.append(projected_id)
                        continue
            if sc is SourceSyntaxClass.LITERAL:
                lit_ok = True
                lit_val_node: Any = None
                lit_type_node: Any = None
                lit_raw_node: Any = None
                lit_ks_node: Any = None
                for f in current.fields:
                    fk = f.key
                    if fk == "value":
                        lit_val_node = f.value
                    elif fk == "lit_type":
                        lit_type_node = f.value
                    elif fk == "raw":
                        lit_raw_node = f.value
                    elif fk == "kind_syntax":
                        lit_ks_node = f.value
                    else:
                        lit_ok = False
                        break
                if (lit_ok and type(lit_type_node) is SyntaxScalar
                        and isinstance(lit_type_node.value, str)
                        and lit_type_node.value not in ("COMPLEX", "DOUBLE_COMPLEX")
                        and type(lit_val_node) is SyntaxScalar
                        and (lit_ks_node is None or type(lit_ks_node) is NoKindSuffix)
                        and (lit_raw_node is None or type(lit_raw_node) is SyntaxAbsent
                             or type(lit_raw_node) is SyntaxScalar)):
                    raw_v = lit_raw_node.value if type(lit_raw_node) is SyntaxScalar else None
                    projected_lit = Literal(
                        value=lit_val_node.value,
                        lit_type=lit_type_node.value,
                        raw=cast(str, raw_v),
                    )
                    if current.source_tokens:
                        first_span = current.source_tokens[0].origin.source_span
                        projected_lit.line = first_span.start_line
                        projected_lit.col = first_span.start_column
                        if expr_sink is not None and not in_expr:
                            expr_sink("expr", projected_lit, current, active_guard, active_arm_path, None, None)
                    results.append(projected_lit)
                    continue
            if sc is SourceSyntaxClass.BINARYOP and len(current.fields) == 3:
                f0, f1, f2 = current.fields
                if (f0.key == "op" and f1.key == "left" and f2.key == "right"
                        and type(f0.value) is SyntaxScalar):
                    if expr_sink is None:
                        l_leaf = _project_leaf_ast(f1.value)
                        if l_leaf is not _LEAF_SENTINEL:
                            r_leaf = _project_leaf_ast(f2.value)
                            if r_leaf is not _LEAF_SENTINEL:
                                bin_p = BinaryOp(op=cast(str, f0.value.value), left=l_leaf, right=r_leaf)
                                if current.source_tokens:
                                    first_span = current.source_tokens[0].origin.source_span
                                    bin_p.line = first_span.start_line
                                    bin_p.col = first_span.start_column
                                results.append(bin_p)
                                continue
                    work.append((current, allow_choice, True,
                                 ("binop", 2, (current, f0.value.value)), in_expr))
                    work.append((f2.value, allow_choice, False, None, True))
                    work.append((f1.value, allow_choice, False, None, True))
                    continue
            if sc is SourceSyntaxClass.UNARYOP and len(current.fields) == 2:
                f0, f1 = current.fields
                if (f0.key == "op" and f1.key == "operand"
                        and type(f0.value) is SyntaxScalar):
                    if expr_sink is None:
                        op_leaf = _project_leaf_ast(f1.value)
                        if op_leaf is not _LEAF_SENTINEL:
                            un_p = UnaryOp(op=cast(str, f0.value.value), operand=op_leaf)
                            if current.source_tokens:
                                first_span = current.source_tokens[0].origin.source_span
                                un_p.line = first_span.start_line
                                un_p.col = first_span.start_column
                            results.append(un_p)
                            continue
                    work.append((current, allow_choice, True,
                                 ("unaryop", 1, (current, f0.value.value)), in_expr))
                    work.append((f1.value, allow_choice, False, None, True))
                    continue
            if sc is SourceSyntaxClass.MEMBERACCESS and len(current.fields) == 2:
                f0, f1 = current.fields
                if (f0.key == "target" and f1.key == "member"
                        and type(f1.value) is SyntaxScalar):
                    if expr_sink is None:
                        t_leaf = _project_leaf_ast(f0.value)
                        if t_leaf is not _LEAF_SENTINEL:
                            ma_p = MemberAccess(target=t_leaf, member=cast(str, f1.value.value))
                            if current.source_tokens:
                                first_span = current.source_tokens[0].origin.source_span
                                ma_p.line = first_span.start_line
                                ma_p.col = first_span.start_column
                            results.append(ma_p)
                            continue
            if sc is SourceSyntaxClass.ARRAYREF and len(current.fields) == 2:
                f0, f1 = current.fields
                if (f0.key == "name" and f1.key == "indices"
                        and type(f0.value) is SyntaxScalar
                        and type(f1.value) is SyntaxActualArgumentSequence):
                    work.append((current, allow_choice, True,
                                 ("arrayref", 1, (current, f0.value.value, f1.value)), in_expr))
                    work.append((f1.value, True, False, None, True))
                    continue
            if sc is SourceSyntaxClass.FUNCTIONCALL and len(current.fields) in (2, 4):
                f0, f1 = current.fields[0], current.fields[1]
                if (f0.key == "name" and f1.key == "args"
                        and type(f0.value) is SyntaxScalar
                        and type(f1.value) is SyntaxActualArgumentSequence
                        and (len(current.fields) == 2 or (
                            current.fields[2].key == "keyword_args"
                            and current.fields[3].key == "paren_args"))):
                    work.append((current, allow_choice, True,
                                 ("funccall", 1, (current, f0.value.value)), in_expr))
                    work.append((f1.value, False, False, None, True))
                    continue
            if sc is SourceSyntaxClass.ASSIGNMENT and 3 <= len(current.fields) <= 6:
                f0, f1, f2 = current.fields[0], current.fields[1], current.fields[2]
                if (f0.key == "target" and f1.key == "value" and f2.key == "is_assign_stmt"
                        and type(f1.value) is not SyntaxChoice
                        and type(f2.value) is SyntaxScalar):
                    lbl_val = 0
                    line_v = 0
                    col_v = 0
                    extra_ok = True
                    for ef in current.fields[3:]:
                        if type(ef.value) is not SyntaxScalar:
                            extra_ok = False
                            break
                        if ef.key == "label":
                            lbl_val = cast(int, ef.value.value)
                        elif ef.key == "line":
                            line_v = cast(int, ef.value.value)
                        elif ef.key == "col":
                            col_v = cast(int, ef.value.value)
                        else:
                            extra_ok = False
                            break
                    if extra_ok:
                        tgt = f0.value
                        if (type(tgt) is SyntaxNode
                                and tgt.syntax_class in (SourceSyntaxClass.ARRAYREF, SourceSyntaxClass.MEMBERARRAYREF)):
                            lhs_member_array_ids.add(id(tgt))
                        tgt_in_expr = in_expr or (
                            type(tgt) is SyntaxNode and tgt.syntax_class is SourceSyntaxClass.IDENTIFIER)
                        work.append((current, allow_choice, True,
                                     ("assign", 2, (current, f2.value.value, lbl_val, line_v, col_v)), in_expr))
                        work.append((f1.value, allow_choice, False, None, in_expr))
                        work.append((tgt, allow_choice, False, None, tgt_in_expr))
                        continue
            if sc is SourceSyntaxClass.RETURN and 2 <= len(current.fields) <= 5:
                alt_i = 0
                alt_v = ""
                lbl_v = 0
                line_v = 0
                col_v = 0
                ret_ok = True
                for f in current.fields:
                    if type(f.value) is not SyntaxScalar:
                        ret_ok = False
                        break
                    fk = f.key
                    if fk == "alternate_index":
                        alt_i = cast(int, f.value.value)
                    elif fk == "alternate_var":
                        alt_v = cast(str, f.value.value)
                    elif fk == "label":
                        lbl_v = cast(int, f.value.value)
                    elif fk == "line":
                        line_v = cast(int, f.value.value)
                    elif fk == "col":
                        col_v = cast(int, f.value.value)
                    else:
                        ret_ok = False
                        break
                if ret_ok:
                    if current.source_tokens:
                        first_span = current.source_tokens[0].origin.source_span
                        if not line_v:
                            line_v = first_span.start_line
                        if not col_v:
                            col_v = first_span.start_column
                    if source_file and not line_v:
                        line_v = 1
                    results.append(Return(
                        alternate_index=alt_i, alternate_var=alt_v,
                        label=lbl_v, line=line_v, col=col_v, source_file=source_file,
                    ))
                    continue
            if sc is SourceSyntaxClass.GOTO and 4 <= len(current.fields) <= 7:
                tl = 0
                lbl_v = 0
                line_v = 0
                col_v = 0
                goto_ok = True
                for f in current.fields:
                    fk = f.key
                    fval = f.value
                    if fk == "target_label" and type(fval) is SyntaxScalar:
                        tl = cast(int, fval.value)
                    elif fk == "is_assigned" and type(fval) is SyntaxScalar and fval.value is False:
                        pass
                    elif fk == "label_variable" and type(fval) is SyntaxScalar and fval.value == "":
                        pass
                    elif fk == "allowed_labels" and type(fval) is SyntaxSequence and not fval.items:
                        pass
                    elif fk == "label" and type(fval) is SyntaxScalar:
                        lbl_v = cast(int, fval.value)
                    elif fk == "line" and type(fval) is SyntaxScalar:
                        line_v = cast(int, fval.value)
                    elif fk == "col" and type(fval) is SyntaxScalar:
                        col_v = cast(int, fval.value)
                    else:
                        goto_ok = False
                        break
                if goto_ok:
                    if current.source_tokens:
                        first_span = current.source_tokens[0].origin.source_span
                        if not line_v:
                            line_v = first_span.start_line
                        if not col_v:
                            col_v = first_span.start_column
                    if source_file and not line_v:
                        line_v = 1
                    results.append(Goto(
                        target_label=tl, label=lbl_v, line=line_v, col=col_v,
                        source_file=source_file,
                    ))
                    continue
            if sc is SourceSyntaxClass.ASTNODE and 1 <= len(current.fields) <= 5:
                nt_name = ""
                loop_n = ""
                lbl_v = 0
                line_v = 0
                col_v = 0
                ast_ok = True
                for f in current.fields:
                    fk = f.key
                    fval = f.value
                    if type(fval) is not SyntaxScalar:
                        ast_ok = False
                        break
                    if fk == "node_type" and isinstance(fval.value, str) and fval.value in ("CONTINUE", "CYCLE", "EXIT"):
                        nt_name = fval.value
                    elif fk == "loop_name" and isinstance(fval.value, str):
                        loop_n = fval.value
                    elif fk == "label":
                        lbl_v = cast(int, fval.value)
                    elif fk == "line":
                        line_v = cast(int, fval.value)
                    elif fk == "col":
                        col_v = cast(int, fval.value)
                    else:
                        ast_ok = False
                        break
                if ast_ok and nt_name:
                    if current.source_tokens:
                        first_span = current.source_tokens[0].origin.source_span
                        if not line_v:
                            line_v = first_span.start_line
                        if not col_v:
                            col_v = first_span.start_column
                    if source_file and not line_v:
                        line_v = 1
                    ast_p = ASTNode(
                        node_type=NodeType[nt_name], label=lbl_v,
                        line=line_v, col=col_v, source_file=source_file,
                    )
                    if loop_n:
                        ast_p.__dict__["loop_name"] = loop_n
                    results.append(ast_p)
                    continue
            if sc is SourceSyntaxClass.USESTMT and 4 <= len(current.fields) <= 7:
                mname = ""
                only_f = False
                mnat = ""
                lbl_v = 0
                line_v = 0
                col_v = 0
                use_ok = True
                for f in current.fields:
                    fk = f.key
                    fval = f.value
                    if fk == "module_name" and type(fval) is SyntaxScalar:
                        mname = cast(str, fval.value)
                    elif fk == "only_flag" and type(fval) is SyntaxScalar:
                        only_f = cast(bool, fval.value)
                    elif fk == "rename_pairs" and type(fval) is SyntaxSequence and not fval.items:
                        pass
                    elif fk == "module_nature" and type(fval) is SyntaxScalar:
                        mnat = cast(str, fval.value)
                    elif fk == "label" and type(fval) is SyntaxScalar:
                        lbl_v = cast(int, fval.value)
                    elif fk == "line" and type(fval) is SyntaxScalar:
                        line_v = cast(int, fval.value)
                    elif fk == "col" and type(fval) is SyntaxScalar:
                        col_v = cast(int, fval.value)
                    else:
                        use_ok = False
                        break
                if use_ok:
                    if current.source_tokens:
                        first_span = current.source_tokens[0].origin.source_span
                        if not line_v:
                            line_v = first_span.start_line
                        if not col_v:
                            col_v = first_span.start_column
                    if source_file and not line_v:
                        line_v = 1
                    results.append(UseStmt(
                        module_name=mname, only_flag=only_f, module_nature=mnat,
                        label=lbl_v, line=line_v, col=col_v, source_file=source_file,
                    ))
                    continue
            if sc is SourceSyntaxClass.CALL and 8 <= len(current.fields) <= 11:
                cname = ""
                c_args: Any = None
                lbl_v = 0
                line_v = 0
                col_v = 0
                call_ok = True
                for f in current.fields:
                    fk = f.key
                    fval = f.value
                    if fk == "name" and type(fval) is SyntaxScalar:
                        cname = cast(str, fval.value)
                    elif fk == "args" and (type(fval) is SyntaxActualArgumentSequence or (type(fval) is SyntaxSequence and not fval.items)):
                        c_args = fval
                    elif fk in ("alternate_return_labels", "keyword_args", "paren_args", "by_val_args") and type(fval) is SyntaxSequence and not fval.items:
                        pass
                    elif fk == "is_intrinsic" and type(fval) is SyntaxScalar and fval.value is False:
                        pass
                    elif fk == "called_via" and type(fval) is SyntaxAbsent:
                        pass
                    elif fk == "label" and type(fval) is SyntaxScalar:
                        lbl_v = cast(int, fval.value)
                    elif fk == "line" and type(fval) is SyntaxScalar:
                        line_v = cast(int, fval.value)
                    elif fk == "col" and type(fval) is SyntaxScalar:
                        col_v = cast(int, fval.value)
                    else:
                        call_ok = False
                        break
                if call_ok and c_args is not None:
                    if type(c_args) is SyntaxSequence:
                        if current.source_tokens:
                            first_span = current.source_tokens[0].origin.source_span
                            if not line_v:
                                line_v = first_span.start_line
                            if not col_v:
                                col_v = first_span.start_column
                        if source_file and not line_v:
                            line_v = 1
                        results.append(Call(
                            name=cname, label=lbl_v, line=line_v, col=col_v,
                            source_file=source_file,
                        ))
                        continue
                    work.append((current, allow_choice, True,
                                 ("call", 1, (current, cname, lbl_v, line_v, col_v)), in_expr))
                    work.append((c_args, allow_choice, False, None, in_expr))
                    continue
            if sc is SourceSyntaxClass.DOLOOP and 10 <= len(current.fields) <= 12:
                vname = ""
                d_start: Any = None
                d_end: Any = None
                d_step: Any = None
                d_body: Any = None
                dlbl = 0
                dslbl = 0
                cname = ""
                line_v = 0
                col_v = 0
                do_ok = True
                for f in current.fields:
                    fk = f.key
                    fval = f.value
                    if fk == "var_name" and type(fval) is SyntaxScalar:
                        vname = cast(str, fval.value)
                    elif fk == "start":
                        d_start = fval
                    elif fk == "end":
                        d_end = fval
                    elif fk == "step":
                        d_step = fval
                    elif fk == "body" and type(fval) is SyntaxSequence:
                        d_body = fval
                    elif fk == "label" and type(fval) is SyntaxScalar:
                        dlbl = cast(int, fval.value)
                    elif fk == "stmt_label" and type(fval) is SyntaxScalar:
                        dslbl = cast(int, fval.value)
                    elif fk == "is_do_while" and type(fval) is SyntaxScalar and fval.value is False:
                        pass
                    elif fk == "while_condition" and type(fval) is SyntaxAbsent:
                        pass
                    elif fk == "construct_name" and type(fval) is SyntaxScalar:
                        cname = cast(str, fval.value)
                    elif fk == "line" and type(fval) is SyntaxScalar:
                        line_v = cast(int, fval.value)
                    elif fk == "col" and type(fval) is SyntaxScalar:
                        col_v = cast(int, fval.value)
                    else:
                        do_ok = False
                        break
                if do_ok and d_body is not None and d_start is not None and d_end is not None and d_step is not None:
                    has_start = type(d_start) is not SyntaxAbsent
                    has_end = type(d_end) is not SyntaxAbsent
                    has_step = type(d_step) is not SyntaxAbsent
                    cnt = 1 + int(has_start) + int(has_end) + int(has_step)
                    work.append((current, allow_choice, True,
                                 ("doloop", cnt, (current, vname, has_start, has_end, has_step,
                                                  dlbl, dslbl, cname, line_v, col_v)), in_expr))
                    work.append((d_body, allow_choice, False, None, in_expr))
                    if has_step:
                        work.append((d_step, allow_choice, False, None, in_expr))
                    if has_end:
                        work.append((d_end, allow_choice, False, None, in_expr))
                    if has_start:
                        work.append((d_start, allow_choice, False, None, in_expr))
                    continue
            if sc is SourceSyntaxClass.IFBLOCK and 5 <= len(current.fields) <= 8:
                if_cond: Any = None
                if_then: Any = None
                if_else: Any = None
                ielbl = 0
                lbl_v = 0
                line_v = 0
                col_v = 0
                if_ok = True
                for f in current.fields:
                    fk = f.key
                    fval = f.value
                    if fk == "condition" and type(fval) is not SyntaxAbsent:
                        if_cond = fval
                    elif fk == "then_body" and type(fval) is SyntaxSequence:
                        if_then = fval
                    elif fk == "else_if_blocks" and type(fval) is SyntaxSequence and not fval.items:
                        pass
                    elif fk == "else_body" and type(fval) is SyntaxSequence:
                        if_else = fval
                    elif fk == "endif_label" and type(fval) is SyntaxScalar:
                        ielbl = cast(int, fval.value)
                    elif fk == "label" and type(fval) is SyntaxScalar:
                        lbl_v = cast(int, fval.value)
                    elif fk == "line" and type(fval) is SyntaxScalar:
                        line_v = cast(int, fval.value)
                    elif fk == "col" and type(fval) is SyntaxScalar:
                        col_v = cast(int, fval.value)
                    else:
                        if_ok = False
                        break
                if if_ok and if_cond is not None and if_then is not None and if_else is not None:
                    has_else = bool(if_else.items)
                    cnt = 2 + int(has_else)
                    work.append((current, allow_choice, True,
                                 ("ifblock", cnt, (current, has_else, ielbl, lbl_v, line_v, col_v)), in_expr))
                    if has_else:
                        work.append((if_else, allow_choice, False, None, in_expr))
                    work.append((if_then, allow_choice, False, None, in_expr))
                    work.append((if_cond, allow_choice, False, None, in_expr))
                    continue
            if sc is SourceSyntaxClass.IOSTATEMENT and 19 <= len(current.fields) <= 22:
                io_t = ""
                io_unit: Any = None
                fmt_s = ""
                fmt_l = 0
                io_list_val: Any = None
                iostat_v = ""
                end_l = 0
                err_l = 0
                nml_g = ""
                file_v = ""
                status_v = ""
                form_v = ""
                access_v = ""
                advance_v = ""
                lbl_v = 0
                line_v = 0
                col_v = 0
                io_ok = True
                for f in current.fields:
                    fk = f.key
                    fval = f.value
                    if fk == "io_type" and type(fval) is SyntaxScalar:
                        io_t = cast(str, fval.value)
                    elif fk == "unit":
                        io_unit = fval
                    elif fk in ("internal_file", "fmt_expr", "recl") and type(fval) is SyntaxAbsent:
                        pass
                    elif fk == "fmt" and type(fval) is SyntaxScalar:
                        fmt_s = cast(str, fval.value)
                    elif fk == "fmt_label" and type(fval) is SyntaxScalar:
                        fmt_l = cast(int, fval.value)
                    elif fk == "io_list" and type(fval) is SyntaxSequence:
                        io_list_val = fval
                    elif fk == "iostat_var" and type(fval) is SyntaxScalar:
                        iostat_v = cast(str, fval.value)
                    elif fk == "end_label" and type(fval) is SyntaxScalar:
                        end_l = cast(int, fval.value)
                    elif fk == "err_label" and type(fval) is SyntaxScalar:
                        err_l = cast(int, fval.value)
                    elif fk == "nml_group" and type(fval) is SyntaxScalar:
                        nml_g = cast(str, fval.value)
                    elif fk == "file" and type(fval) is SyntaxScalar:
                        file_v = cast(str, fval.value)
                    elif fk == "status" and type(fval) is SyntaxScalar:
                        status_v = cast(str, fval.value)
                    elif fk == "form" and type(fval) is SyntaxScalar:
                        form_v = cast(str, fval.value)
                    elif fk == "access" and type(fval) is SyntaxScalar:
                        access_v = cast(str, fval.value)
                    elif fk == "advance" and type(fval) is SyntaxScalar:
                        advance_v = cast(str, fval.value)
                    elif fk in ("extra_specs", "owned_spec_exprs") and type(fval) is SyntaxMapping and not fval.entries:
                        pass
                    elif fk == "label" and type(fval) is SyntaxScalar:
                        lbl_v = cast(int, fval.value)
                    elif fk == "line" and type(fval) is SyntaxScalar:
                        line_v = cast(int, fval.value)
                    elif fk == "col" and type(fval) is SyntaxScalar:
                        col_v = cast(int, fval.value)
                    else:
                        io_ok = False
                        break
                if io_ok and io_unit is not None and io_list_val is not None:
                    has_unit = type(io_unit) is not SyntaxAbsent
                    has_io_list = bool(io_list_val.items)
                    cnt = int(has_unit) + int(has_io_list)
                    if cnt == 0:
                        if current.source_tokens:
                            first_span = current.source_tokens[0].origin.source_span
                            if not line_v:
                                line_v = first_span.start_line
                            if not col_v:
                                col_v = first_span.start_column
                        if source_file and not line_v:
                            line_v = 1
                        results.append(IoStatement(
                            io_type=io_t, fmt=fmt_s, fmt_label=fmt_l,
                            iostat_var=iostat_v, end_label=end_l, err_label=err_l,
                            nml_group=nml_g, file=file_v, status=status_v,
                            form=form_v, access=access_v, advance=advance_v,
                            label=lbl_v, line=line_v, col=col_v, source_file=source_file,
                        ))
                        continue
                    work.append((current, allow_choice, True,
                                 ("iostmt", cnt, (
                                     current, io_t, has_unit, has_io_list, fmt_s, fmt_l,
                                     iostat_v, end_l, err_l, nml_g, file_v, status_v,
                                     form_v, access_v, advance_v, lbl_v, line_v, col_v,
                                 )), in_expr))
                    if has_io_list:
                        work.append((io_list_val, allow_choice, False, None, in_expr))
                    if has_unit:
                        work.append((io_unit, allow_choice, False, None, in_expr))
                    continue
            if (sc is SourceSyntaxClass.DECLARATION and expr_sink is None
                    and 10 <= len(current.fields) <= 22):
                vt = ""
                kv = 0
                kn = ""
                ki = ""
                ln = 0
                lnm = ""
                linq = False
                ldef = False
                attrs_seq: Any = None
                vars_seq: Any = None
                cname = ""
                is_poly = False
                lbl_v = 0
                line_v = 0
                col_v = 0
                eff_src = current.projection_source_file or source_file
                decl_ok = True
                for f in current.fields:
                    fk = f.key
                    fval = f.value
                    if fk == "var_type" and type(fval) is SyntaxScalar:
                        vt = cast(str, fval.value)
                    elif fk == "kind" and type(fval) is SyntaxScalar:
                        kv = cast(int, fval.value)
                    elif fk == "kind_name" and type(fval) is SyntaxScalar:
                        kn = cast(str, fval.value)
                    elif fk == "kind_inquiry" and type(fval) is SyntaxScalar:
                        ki = cast(str, fval.value)
                    elif fk == "kind_expr" and type(fval) is SyntaxAbsent:
                        pass
                    elif fk == "length" and type(fval) is SyntaxScalar:
                        ln = cast(int, fval.value)
                    elif fk == "length_name" and type(fval) is SyntaxScalar:
                        lnm = cast(str, fval.value)
                    elif fk == "length_inquiry" and type(fval) is SyntaxScalar:
                        linq = cast(bool, fval.value)
                    elif fk == "length_deferred" and type(fval) is SyntaxScalar:
                        ldef = cast(bool, fval.value)
                    elif fk == "dimension" and type(fval) is SyntaxSequence and not fval.items:
                        pass
                    elif fk == "attributes" and type(fval) is SyntaxSequence:
                        attrs_seq = fval
                    elif fk == "variables" and type(fval) is SyntaxSequence:
                        vars_seq = fval
                    elif fk == "fortran_type" and type(fval) is SyntaxAbsent:
                        pass
                    elif fk == "common_name" and type(fval) is SyntaxScalar:
                        cname = cast(str, fval.value)
                    elif fk == "procedure_name" and type(fval) is SyntaxScalar and not fval.value:
                        pass
                    elif fk == "is_polymorphic" and type(fval) is SyntaxScalar:
                        is_poly = cast(bool, fval.value)
                    elif fk == "has_double_colon" and type(fval) is SyntaxScalar:
                        pass
                    elif fk == "source_file" and type(fval) is SyntaxScalar and fval.value:
                        eff_src = cast(str, fval.value)
                    elif fk == "label" and type(fval) is SyntaxScalar:
                        lbl_v = cast(int, fval.value)
                    elif fk == "line" and type(fval) is SyntaxScalar:
                        line_v = cast(int, fval.value)
                    elif fk == "col" and type(fval) is SyntaxScalar:
                        col_v = cast(int, fval.value)
                    else:
                        decl_ok = False
                        break
                if (decl_ok and vt != "CHARACTER" and vars_seq is not None and (
                        attrs_seq is None or all(type(a) is SyntaxScalar for a in attrs_seq.items))):
                    attrs_v = [cast(Any, a).value for a in attrs_seq.items] if attrs_seq is not None else []
                    work.append((current, allow_choice, True,
                                 ("decl", 1, (
                                     current, vt, kv, kn, ki, ln, lnm, linq, ldef,
                                     attrs_v, cname, is_poly,
                                     lbl_v, line_v, col_v, eff_src,
                                 )), in_expr))
                    work.append((vars_seq, allow_choice, False, None, in_expr))
                    continue
            if sc is SourceSyntaxClass.ARRAYCONSTRUCTOR and len(current.fields) == 2:
                f0, f1 = current.fields[0], current.fields[1]
                if (f0.key == "values" and f1.key == "type_spec"
                        and type(f0.value) is SyntaxSequence and type(f1.value) is SyntaxAbsent):
                    work.append((current, allow_choice, True, ("arrayctor", 1, current), in_expr))
                    work.append((f0.value, allow_choice, False, None, True))
                    continue
            if sc is SourceSyntaxClass.STOP and expr_sink is None and 2 <= len(current.fields) <= 6:
                msg_s = ""
                lbl_v = 0
                line_v = 0
                col_v = 0
                stop_ok = True
                for f in current.fields:
                    fk = f.key
                    fval = f.value
                    if fk == "message" and type(fval) is SyntaxScalar:
                        msg_s = cast(str, fval.value)
                    elif fk == "code_expr" and type(fval) is SyntaxAbsent:
                        pass
                    elif fk == "message_expr" and type(fval) is SyntaxNode and fval.syntax_class is SourceSyntaxClass.LITERAL:
                        pass
                    elif fk == "label" and type(fval) is SyntaxScalar:
                        lbl_v = cast(int, fval.value)
                    elif fk == "line" and type(fval) is SyntaxScalar:
                        line_v = cast(int, fval.value)
                    elif fk == "col" and type(fval) is SyntaxScalar:
                        col_v = cast(int, fval.value)
                    else:
                        stop_ok = False
                        break
                if stop_ok:
                    if current.source_tokens:
                        first_span = current.source_tokens[0].origin.source_span
                        if not line_v:
                            line_v = first_span.start_line
                        if not col_v:
                            col_v = first_span.start_column
                    if source_file and not line_v:
                        line_v = 1
                    results.append(Stop(
                        message=msg_s, label=lbl_v, line=line_v, col=col_v,
                        source_file=source_file,
                    ))
                    continue
            if sc is SourceSyntaxClass.VARIABLEINFO and len(current.fields) == 5:
                f0, f1, f2, f3, f4 = current.fields
                if (f0.key == "name" and f1.key == "dimension"
                        and f2.key == "initial_value" and f3.key == "char_len"
                        and f4.key == "fortran_type"
                        and type(f0.value) is SyntaxScalar
                        and type(f3.value) is SyntaxScalar
                        and type(f4.value) is SyntaxAbsent):
                    if (type(f1.value) is SyntaxSequence and not f1.value.items
                            and type(f2.value) is SyntaxAbsent
                            and isinstance(f0.value.value, str)
                            and isinstance(f3.value.value, int)):
                        vi_fast = VariableInfo(
                            name=f0.value.value, dimension=[], initial_value=None,
                            char_len=f3.value.value, fortran_type=None,
                        )
                        results.append(vi_fast)
                        continue
                    work.append((current, allow_choice, True,
                                 ("varinfo", 2, (current, f0.value.value, f3.value.value, f1.value)), in_expr))
                    work.append((f2.value, allow_choice, False, None, in_expr))
                    work.append((f1.value, allow_choice, False, None, True))
                    continue
            if sc is SourceSyntaxClass.MEMBERARRAYREF:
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
                              (fields, keyword_is_actuals, id(current) in lhs_member_array_ids)), in_expr))
                work.extend((fields[key], False, False, None, True)
                            for key in reversed(keys))
            else:
                node_type = _AST_NODE_TYPES.get(sc)
                if node_type is None:
                    raise SyntaxProjectionError(
                        f"{sc.value} has no ordinary AST projection")
                allowed = _ALLOWED_FIELDS[sc]
                fields = {}
                for f in current.fields:
                    if f.key not in allowed:
                        unknown = sorted(ff.key for ff in current.fields if ff.key not in allowed)
                        raise SyntaxProjectionError(
                            f"{sc.value} has unprojectable fields: {unknown}")
                    fields[f.key] = f.value
                projection_fields = _PROJECTION_FIELDS[sc]
                keys = tuple(f.key for f in current.fields if f.key in projection_fields)
                literal_type = fields.get("lit_type")
                literal_value = fields.get("value")
                complex_value = (
                    sc is SourceSyntaxClass.LITERAL
                    and isinstance(literal_type, SyntaxScalar)
                    and literal_type.value in ("COMPLEX", "DOUBLE_COMPLEX")
                    and isinstance(literal_value, SyntaxSequence))
                node_slot_vals: list[Any] = [None] * len(keys)
                pending_items: list[tuple[int, str, Any]] = []
                is_call_or_ref = sc in (
                    SourceSyntaxClass.FUNCTIONCALL, SourceSyntaxClass.CALL, SourceSyntaxClass.ARRAYREF)
                for idx, key in enumerate(keys):
                    child = fields[key]
                    if not (key in ("kind_selector", "return_kind_selector", "length_selector", "return_length_selector")
                            or (is_call_or_ref and key in ("args", "indices"))
                            or (key == "value" and complex_value)):
                        ct = type(child)
                        if ct is SyntaxAbsent:
                            continue
                        if isinstance(child, SyntaxScalar):
                            node_slot_vals[idx] = child.value
                            continue
                        if isinstance(child, SyntaxTokenValue):
                            node_slot_vals[idx] = child.value
                            continue
                        if isinstance(child, SyntaxNameSyntax):
                            node_slot_vals[idx] = (
                                child.token.value.lower()
                                if child.token.kind is TokenKind.KEYWORD
                                else child.token.value
                            )
                            continue
                        if isinstance(child, SyntaxSequence) and not child.items:
                            node_slot_vals[idx] = []
                            continue
                        if isinstance(child, SyntaxMapping) and not child.entries:
                            node_slot_vals[idx] = {}
                            continue
                    pending_items.append((idx, key, child))
                work.append((current, allow_choice, True,
                             ("node", len(pending_items),
                              (current, fields, node_type, keys, complex_value,
                               node_slot_vals, [idx for idx, _, _ in pending_items])), in_expr))
                child_in_expr = in_expr or (
                    sc in _EXPRESSION_SYNTAX_CLASSES
                    or sc is SourceSyntaxClass.DATASTMT
                )
                for _idx, key, child in reversed(pending_items):
                    is_call_actuals = (
                        sc in (SourceSyntaxClass.FUNCTIONCALL, SourceSyntaxClass.CALL)
                        and key == "args"
                        and type(child) is SyntaxActualArgumentSequence)
                    is_assign_lhs_ident = (
                        current.syntax_class in (SourceSyntaxClass.ASSIGNMENT, SourceSyntaxClass.POINTERASSIGNMENT)
                        and key == "target"
                        and type(child) is SyntaxNode
                        and child.syntax_class is SourceSyntaxClass.IDENTIFIER)
                    if (current.syntax_class in (SourceSyntaxClass.ASSIGNMENT, SourceSyntaxClass.POINTERASSIGNMENT)
                            and key == "target"
                            and type(child) is SyntaxNode
                            and child.syntax_class in (SourceSyntaxClass.ARRAYREF, SourceSyntaxClass.MEMBERARRAYREF)):
                        lhs_member_array_ids.add(id(child))
                    is_iface_pdims = (
                        (current.syntax_class is SourceSyntaxClass.INTERFACEBLOCK
                         and key == "proc_param_dims")
                        or (current.syntax_class in (
                            SourceSyntaxClass.DECLARATION, SourceSyntaxClass.VARIABLEINFO,
                            SourceSyntaxClass.TYPEMEMBER)
                            and key == "dimension")
                    )
                    is_decl_selector = (
                        ((current.syntax_class in (SourceSyntaxClass.DECLARATION, SourceSyntaxClass.TYPEMEMBER, SourceSyntaxClass.VARIABLEINFO)
                          and key in ("kind_selector", "length_selector"))
                         or (current.syntax_class is SourceSyntaxClass.FUNCTION
                             and key in ("return_kind_selector", "return_length_selector"))
                         or (current.syntax_class is SourceSyntaxClass.ALLOCATE
                             and key == "length_selector"))
                        and type(child) is SelectorProductionResult)
                    # A CALL statement's actuals are statement-level source
                    # fields: each actual keeps its own expression slot and may
                    # be a guarded choice. Function-call actuals live inside an
                    # enclosing expression and stay on the unguarded path.
                    is_expr_call_actuals = (
                        is_call_actuals
                        and current.syntax_class is SourceSyntaxClass.FUNCTIONCALL)
                    child_allow_choice = not is_expr_call_actuals
                    if key == "value" and complex_value:
                        child_allow_choice = False
                    is_assign_rhs_choice = (
                        current.syntax_class in (SourceSyntaxClass.ASSIGNMENT, SourceSyntaxClass.POINTERASSIGNMENT)
                        and key == "value"
                        and type(child) is SyntaxChoice)
                    work.append((
                        child, child_allow_choice, False, None,
                        child_in_expr or is_expr_call_actuals or is_assign_lhs_ident or is_assign_rhs_choice or is_decl_selector or is_iface_pdims,
                    ))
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
