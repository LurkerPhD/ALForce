"""WP2.5 Pass 5: synthesize implicit scalar entities on non-IMPLICIT-NONE guards."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from alforce.ast_nodes import NodeType
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (
    CellKey,
    CollectedDeclArm,
    CollectedCallRecord,
    SemanticBuilder,
    StageToken,
    is_assignment_shaped_data_stmt,
    source_array_subscripts,
    source_decl_dimensions,
    source_field,
    source_implied_do_all_parts,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
    source_substring_parts,
    unwrap_percent_val_node,
)
from alforce.hir.semantic_values import EntityID, EntityKind, GuardID, NodeID, ScopeID
from alforce.hir.source_model import (
    SourceActual,
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceMappingValue,
    SourceNode,
    SourceNodeKind,
    SourceScalarValue,
    SourceSequenceValue,
    SourceTypeSelectorSiteSyntax,
    SourceTypeSelectorSyntax,
    SourceUnitBodyPhase,
)
from alforce.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)
from alforce.passes.scope_collect import iter_unit_body_nodes

_SUPPORTED_CONSTRUCT_TAGS = frozenset({
    "IfBlock",
    "DoLoop",
    "SelectCase",
    "SelectType",
    "BlockConstruct",
    "WhereConstruct",
    "ForallConstruct",
    "AssociateConstruct",
})
_SUPPORTED_EXEC_STATEMENTS = frozenset({
    "Assignment",
    "IoStatement",
    "Stop",
    "Goto",
    "ComputedGoto",
    "ArithmeticIf",
    "Return",
    "Call",
    "EntryStmt",
    "Allocate",
    "Deallocate",
    "NullifyStmt",
    "PointerAssignment",
    "OmpDirective",
})
_SUPPORTED_ASTNODE_TYPES = frozenset({
    int(NodeType.CONTINUE.value),
    int(NodeType.CYCLE.value),
    int(NodeType.EXIT.value),
    int(NodeType.PAUSE.value),
})
_SUPPORTED_EXPR_TAGS = frozenset({"Literal", "Identifier", "BinaryOp", "UnaryOp"})
_SUPPORTED_INTRINSIC_FUNCTIONS = frozenset({
    "KIND",
    "SELECTED_INT_KIND",
    "SELECTED_REAL_KIND",
    "SELECTED_CHAR_KIND",
    "LEN",
    "LEN_TRIM",
    "TRIM",
    "REPEAT",
    "CHAR",
    "ACHAR",
    "ICHAR",
    "IACHAR",
    "INDEX",
    "SCAN",
    "VERIFY",
    "ADJUSTL",
    "ADJUSTR",
    "INT",
    "REAL",
    "DBLE",
    "SNGL",
    "FLOAT",
    "IFIX",
    "IDINT",
    "CMPLX",
    "DCMPLX",
    "AIMAG",
    "DIMAG",
    "CONJG",
    "DCONJG",
    "ABS",
    "IABS",
    "DABS",
    "CABS",
    "CDABS",
    "MOD",
    "MODULO",
    "MIN",
    "MAX",
    "MIN0",
    "MAX0",
    "AMIN1",
    "AMAX1",
    "DMIN1",
    "DMAX1",
    "SIGN",
    "DIM",
    "DPROD",
    "FLOOR",
    "CEILING",
    "SAME_TYPE_AS",
    "EXTENDS_TYPE_OF",
    "NINT",
    "ANINT",
    "DNINT",
    "SQRT",
    "DSQRT",
    "CSQRT",
    "EXP",
    "DEXP",
    "CEXP",
    "LOG",
    "ALOG",
    "DLOG",
    "CLOG",
    "LOG10",
    "ALOG10",
    "DLOG10",
    "SIN",
    "DSIN",
    "CSIN",
    "COS",
    "DCOS",
    "CCOS",
    "TAN",
    "DTAN",
    "ASIN",
    "ACOS",
    "ATAN",
    "ATAN2",
    "SINH",
    "COSH",
    "TANH",
    "IAND",
    "IOR",
    "IEOR",
    "ISHFT",
    "ISHFTC",
    "IBSET",
    "IBCLR",
    "BTEST",
    "IBITS",
    "NOT",
    "POPCNT",
    "POPPAR",
    "LEADZ",
    "TRAILZ",
    "SHIFTL",
    "SHIFTR",
    "SHIFTA",
    "MERGE",
    "HUGE",
    "TINY",
    "EPSILON",
    "DIGITS",
    "PRECISION",
    "RANGE",
    "RADIX",
    "MINEXPONENT",
    "MAXEXPONENT",
    "BIT_SIZE",
    "NEW_LINE",
    "SIZE",
    "SHAPE",
    "LBOUND",
    "UBOUND",
    "RANK",
    "SUM",
    "PRODUCT",
    "MINVAL",
    "MAXVAL",
    "ANY",
    "ALL",
    "COUNT",
    "DOT_PRODUCT",
    "MATMUL",
    "RESHAPE",
    "TRANSPOSE",
    "PACK",
    "UNPACK",
    "CSHIFT",
    "EOSHIFT",
    "SPREAD",
    "MAXLOC",
    "MINLOC",
    "PRESENT",
    "ETIME",
    "SECOND",
    "DSECND",
    "ISNAN",
    "HYPOT",
    "ERF",
    "ERFC",
    "ERFC_SCALED",
    "GAMMA",
    "LGAMMA",
    "LOG_GAMMA",
    "DGAMMA",
    "DLGAMA",
    "ALGAMA",
    "BESSEL_J0",
    "BESSEL_J1",
    "BESSEL_JN",
    "BESSEL_Y0",
    "BESSEL_Y1",
    "BESSEL_YN",
    "BESJ0",
    "BESJ1",
    "BESJN",
    "BESY0",
    "BESY1",
    "BESYN",
    "AND",
    "OR",
    "XOR",
    "BGE",
    "BGT",
    "BLE",
    "BLT",
    "LGE",
    "LGT",
    "LLE",
    "LLT",
    "IALL",
    "IANY",
    "IPARITY",
    "PARITY",
    "NORM2",
    "REDUCE",
    "FINDLOC",
    "EXPONENT",
    "FRACTION",
    "NEAREST",
    "RRSPACING",
    "SCALE",
    "SET_EXPONENT",
    "SPACING",
    "MASKL",
    "MASKR",
    "SIND",
    "COSD",
    "TAND",
    "ATAND",
    "ASINH",
    "ACOSH",
    "ATANH",
    "DACOS",
    "DACOSH",
    "DASIN",
    "DASINH",
    "DATAN",
    "DATAN2",
    "DATANH",
    "DCOSH",
    "DSINH",
    "DTANH",
    "DFLOAT",
    "DREAL",
    "DDIM",
    "DINT",
    "DMOD",
    "DSIGN",
    "AINT",
    "AMOD",
    "AMAX0",
    "AMIN0",
    "MAX1",
    "MIN1",
    "IDIM",
    "IDNINT",
    "ISIGN",
    "IMAG",
    "COMPLEX",
    "INT1",
    "INT2",
    "INT4",
    "INT8",
    "CDCOS",
    "CDEXP",
    "CDLOG",
    "CDSIN",
    "CDSQRT",
    "ZABS",
    "ZCOS",
    "ZEXP",
    "ZLOG",
    "ZSIN",
    "ZSQRT",
    "COMMAND_ARGUMENT_COUNT",
    "IARGC",
    "LNBLNK",
    "MCLOCK",
    "MCLOCK8",
    "TIME",
    "RAND",
    "RAN",
    "IRAND",
    "IS_CONTIGUOUS",
    "IS_IOSTAT_END",
    "IS_IOSTAT_EOR",
    "IEEE_IS_FINITE",
    "IEEE_IS_NAN",
    "IEEE_SUPPORT_INF",
    "IEEE_SUPPORT_NAN",
    "IEEE_VALUE",
    "C_LOC",
    "C_FUNLOC",
    "C_ASSOCIATED",
    "C_SIZEOF",
    "SIZEOF",
    "STORAGE_SIZE",
    "TRANSFER",
    "LOC",
    "MALLOC",
    "MVBITS",
    "ALLOCATED",
    "ASSOCIATED",
    "NULL",
    "FGETC",
    "FPUTC",
    "FTELL",
    "UNLINK",
    "FSEEK",
    "ETIME",
    "SECOND",
})
_SUPPORTED_INTRINSIC_SUBROUTINES = frozenset({
    "ETIME",
    "SECOND",
    "CPU_TIME",
    "RANDOM_NUMBER",
    "RANDOM_SEED",
    "RANDOM_INIT",
    "SYSTEM_CLOCK",
    "DATE_AND_TIME",
    "LTIME",
    "GMTIME",
    "MVBITS",
    "ITIME",
    "IDATE",
    "FLUSH",
    "ABORT",
    "TRACEBACKQQ",
    "GETENV",
    "GET_ENVIRONMENT_VARIABLE",
    "GETARG",
    "GET_COMMAND",
    "GET_COMMAND_ARGUMENT",
    "EXECUTE_COMMAND_LINE",
    "EXIT",
    "MOVE_ALLOC",
    "FREE",
    "FGETC",
    "FPUTC",
    "FTELL",
    "UNLINK",
    "FSEEK",
    "SLEEP",
    "SYSTEM",
    "PERROR",
})


def _collect_designators_in_node(
    builder: SemanticBuilder,
    node_id: NodeID,
    dc: DiagnosticCollector,
    out: list[tuple[NodeID, str]],
    seen: set[NodeID] | None = None,
    *,
    known_names: frozenset[str] = frozenset(),
    local_vars: frozenset[str] = frozenset(),
    in_array_ctor: bool = False,
) -> None:
    if seen is not None and not local_vars and not in_array_ctor:
        if node_id in seen:
            return
        seen.add(node_id)
    if not builder.has_source_node(node_id):
        return
    node = builder.source_node(node_id)
    st = node.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""
    if tag in ("VariableInfo", "InterfaceBlock") or node.kind is SourceNodeKind.INTERFACE_BLOCK:
        return

    if node.kind is SourceNodeKind.CONSTRUCT:
        if tag not in _SUPPORTED_CONSTRUCT_TAGS:
            err = builder.mark_unsupported(
                CellKey(node_id, "R5" if "Call" in tag else "R2", "construct"),
                "R2",
                f"control-flow construct '{tag or node.kind.value}' is not supported in M2",
                node_id,
            ).error
            dc.error("E_UNSUP", str(err))
            return
        if tag == "DoLoop":
            loop_var = source_scalar_str(node, "var_name").strip()
            if loop_var and loop_var.lower() not in local_vars:
                out.append((node_id, loop_var))
        if tag == "SelectType":
            sel_fld = source_single_field(node, "selector")
            if isinstance(sel_fld, SourceChild):
                _collect_designators_in_node(
                    builder, sel_fld.node_id, dc, out, seen,
                    known_names=known_names, local_vars=local_vars, in_array_ctor=in_array_ctor,
                )
            assoc_name = source_scalar_str(node, "name").strip().lower()
            branch_local = local_vars | {assoc_name} if assoc_name else local_vars

            def _walk_sel_item(val: object) -> None:
                if isinstance(val, SourceChild):
                    _collect_designators_in_node(
                        builder, val.node_id, dc, out, seen,
                        known_names=known_names, local_vars=branch_local, in_array_ctor=in_array_ctor,
                    )
                elif isinstance(val, SourceSequenceValue):
                    for s in val.items:
                        _walk_sel_item(s)
                elif isinstance(val, SourceChoice):
                    for alt in val.alternatives:
                        for s in alt.items:
                            _walk_sel_item(s)
                elif isinstance(val, SourceMappingValue):
                    for e in val.entries:
                        if e.key == "body":
                            _walk_sel_item(e.value)

            from alforce.hir.source_model import SOURCE_CONSTRUCT_BODY_FIELDS
            for fld_name in SOURCE_CONSTRUCT_BODY_FIELDS["SelectType"]:
                for item in source_field(node, fld_name):
                    _walk_sel_item(item)
            return
        if tag == "ForallConstruct":
            idx_names: set[str] = set()
            for item in source_field(node, "indices"):
                if isinstance(item, SourceSequenceValue):
                    parts = item.items
                    if parts and isinstance(parts[0], SourceScalarValue) and isinstance(parts[0].value, str):
                        vname = parts[0].value.strip().lower()
                        if vname:
                            idx_names.add(vname)
                    for part in parts[1:]:
                        if isinstance(part, SourceChild):
                            _collect_designators_in_node(
                                builder, part.node_id, dc, out, seen,
                                known_names=known_names, local_vars=local_vars, in_array_ctor=in_array_ctor,
                            )
            fa_locals = local_vars | idx_names
            for fld_name in ("mask", "body"):
                for item in source_field(node, fld_name):
                    if isinstance(item, SourceChild):
                        _collect_designators_in_node(
                            builder, item.node_id, dc, out, seen,
                            known_names=known_names, local_vars=fa_locals, in_array_ctor=in_array_ctor,
                        )
            return
        if tag == "AssociateConstruct":
            assoc_names: set[str] = set()
            for item in source_field(node, "associations"):
                if isinstance(item, SourceChild) and builder.has_source_node(item.node_id):
                    anode = builder.source_node(item.node_id)
                    aname = source_scalar_str(anode, "name").strip().lower()
                    tgt_f = source_single_field(anode, "target")
                    if isinstance(tgt_f, SourceChild):
                        if aname:
                            assoc_names.add(aname)
                        _collect_designators_in_node(
                            builder, tgt_f.node_id, dc, out, seen,
                            known_names=known_names, local_vars=local_vars, in_array_ctor=in_array_ctor,
                        )
            assoc_locals = local_vars | assoc_names
            for item in source_field(node, "body"):
                if isinstance(item, SourceChild):
                    _collect_designators_in_node(
                        builder, item.node_id, dc, out, seen,
                        known_names=known_names, local_vars=assoc_locals, in_array_ctor=in_array_ctor,
                    )
            return
        _walk_source_fields(
            builder, node, dc, out, seen,
            known_names=known_names, local_vars=local_vars, in_array_ctor=in_array_ctor,
        )
        return

    if tag == "SubstringRef":
        sub_parts = source_substring_parts(node)
        if sub_parts is None:
            err = builder.mark_unsupported(
                CellKey(node_id, "R3", "subscript"),
                "R3",
                "unsupported substring reference in M5.d",
                node_id,
            ).error
            dc.error("E_UNSUP", str(err))
            return
        base_name, base_target_id, lo_id, hi_id = sub_parts
        if base_name and base_name.lower() not in local_vars:
            out.append((node_id, base_name))
        for cid in (base_target_id, lo_id, hi_id):
            if cid is not None:
                _collect_designators_in_node(
                    builder, cid, dc, out, seen,
                    known_names=known_names, local_vars=local_vars, in_array_ctor=in_array_ctor,
                )
        return

    if tag == "ArrayRef":
        arr_parts = source_array_subscripts(node)
        if arr_parts is None:
            err = builder.mark_unsupported(
                CellKey(node_id, "R3", "subscript"),
                "R3",
                "unsupported array subscript syntax in M5.d",
                node_id,
            ).error
            dc.error("E_UNSUP", str(err))
            return
        base_name, specs = arr_parts
        if base_name and base_name.lower() not in local_vars:
            out.append((node_id, base_name))
        for spec in specs:
            for cid in (spec.expr_node, spec.lower_node, spec.upper_node, spec.step_node):
                if cid is not None:
                    _collect_designators_in_node(
                        builder, cid, dc, out, seen,
                        known_names=known_names, local_vars=local_vars, in_array_ctor=in_array_ctor,
                    )
        return

    if tag == "ArrayConstructor":
        _walk_source_fields(
            builder, node, dc, out, seen,
            known_names=known_names, local_vars=local_vars, in_array_ctor=True,
        )
        return

    if tag == "ImpliedDo":
        ido_all = source_implied_do_all_parts(node)
        if ido_all is None:
            err = builder.mark_unsupported(
                CellKey(node_id, "R3", "implied_do"),
                "R3",
                "unsupported implied-DO construct in M5.d",
                node_id,
            ).error
            dc.error("E_UNSUP", str(err))
            return
        var_name, body_ids, start_id, end_id, step_id = ido_all
        for cid in (start_id, end_id, step_id):
            if cid is not None:
                _collect_designators_in_node(
                    builder, cid, dc, out, seen,
                    known_names=known_names, local_vars=local_vars, in_array_ctor=False,
                )
        if in_array_ctor:
            next_lv = local_vars | {var_name.lower()}
            for body_id in body_ids:
                _collect_designators_in_node(
                    builder, body_id, dc, out, seen,
                    known_names=known_names,
                    local_vars=next_lv,
                    in_array_ctor=True,
                )
        else:
            if var_name.lower() not in local_vars:
                out.append((node_id, var_name))
            for body_id in body_ids:
                _collect_designators_in_node(
                    builder, body_id, dc, out, seen,
                    known_names=known_names, local_vars=local_vars, in_array_ctor=False,
                )
        return

    if tag in ("MemberAccess", "MemberArrayRef"):
        _walk_source_fields(
            builder, node, dc, out, seen,
            known_names=known_names, local_vars=local_vars, in_array_ctor=in_array_ctor,
        )
        return

    if node.kind is SourceNodeKind.DESIGNATOR:
        if source_field(node, "subscripts"):
            err = builder.mark_unsupported(
                CellKey(node_id, "R3", "subscript"),
                "R3",
                "array subscripts are not supported in M2",
                node_id,
            ).error
            dc.error("E_UNSUP", str(err))
            return
        if source_field(node, "components"):
            err = builder.mark_unsupported(
                CellKey(node_id, "R4", "component"),
                "R4",
                "derived-type component references are not supported in M2",
                node_id,
            ).error
            dc.error("E_UNSUP", str(err))
            return
        ident_name = source_scalar_str(node, "name").strip()
        if not ident_name:
            ident_name = source_scalar_str(node, "base_name").strip()
        if ident_name and ident_name.lower() not in local_vars:
            out.append((node_id, ident_name))
        return

    if node.kind is SourceNodeKind.EXPRESSION and tag not in _SUPPORTED_EXPR_TAGS:
        if tag == "FunctionCall":
            raw_fn = (
                source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            ).strip()
            fn_upper = raw_fn.upper()
            if fn_upper in _SUPPORTED_INTRINSIC_FUNCTIONS:
                if fn_upper == "REDUCE":
                    from alforce.hir.semantic_builder import source_actual_nodes
                    from alforce.hir.source_model import ActualKeywordToken
                    from alforce.intrinsics import KEYWORD_DUMMY_ORDER
                    from alforce.passes.solve_const import bind_intrinsic_args
                    _red_acts: list[tuple[str | None, NodeID]] = []
                    _act_stk: list[object] = list(reversed(source_field(node, "actuals")))
                    while _act_stk:
                        _ait = _act_stk.pop()
                        if isinstance(_ait, SourceActual):
                            _rkw = _ait.keyword.spelling.lower() if isinstance(_ait.keyword, ActualKeywordToken) else None
                            for _anid in source_actual_nodes(_ait):
                                _red_acts.append((_rkw, _anid))
                        elif isinstance(_ait, SourceSequenceValue):
                            _act_stk.extend(reversed(_ait.items))
                    _red_b, _ = bind_intrinsic_args(_red_acts, KEYWORD_DUMMY_ORDER["REDUCE"][0])
                    _op_skip = _red_b.get("operation")
                    for _rkw, _raid in _red_acts:
                        if _raid != _op_skip:
                            _collect_designators_in_node(
                                builder, _raid, dc, out, seen,
                                known_names=known_names, local_vars=local_vars, in_array_ctor=False,
                            )
                    return
                _walk_source_fields(
                    builder, node, dc, out, seen,
                    known_names=known_names, local_vars=local_vars, in_array_ctor=False,
                )
                return
            if raw_fn and (raw_fn.lower() in known_names or raw_fn.lower() in local_vars):
                if raw_fn.lower() not in local_vars:
                    out.append((node_id, raw_fn))
                _walk_source_fields(
                    builder, node, dc, out, seen,
                    known_names=known_names, local_vars=local_vars, in_array_ctor=False,
                )
                return
            if raw_fn:
                out.append((node_id, raw_fn))
                _walk_source_fields(
                    builder, node, dc, out, seen,
                    known_names=known_names, local_vars=local_vars, in_array_ctor=False,
                )
                return
        family = "R5" if "Call" in tag else "R3" if "Array" in tag else "R2"
        err = builder.mark_unsupported(
            CellKey(node_id, family, "expr"),
            family,
            f"expression form '{tag or node.kind.value}' is not supported in M2",
            node_id,
        ).error
        dc.error("E_UNSUP", str(err))
        return

    if node.kind is SourceNodeKind.STATEMENT:
        if tag == "PointerStmt":
            for fld in node.fields:
                for item in fld.items:
                    if not isinstance(item, SourceMappingValue):
                        continue
                    entries = {e.key: e.value for e in item.entries}
                    for k in ("pointer", "pointee"):
                        v = entries.get(k)
                        if isinstance(v, SourceScalarValue) and isinstance(v.value, str):
                            vn = v.value.strip()
                            if vn and vn.lower() not in local_vars:
                                out.append((node_id, vn))
                    dims_v = entries.get("dims")
                    if isinstance(dims_v, SourceSequenceValue):
                        for d_item in dims_v.items:
                            if isinstance(d_item, SourceSequenceValue):
                                for b in d_item.items:
                                    if isinstance(b, SourceChild):
                                        _collect_designators_in_node(
                                            builder, b.node_id, dc, out, seen,
                                            known_names=known_names, local_vars=local_vars, in_array_ctor=False,
                                        )
            return
        if tag == "Equivalence":
            for grp in source_field(node, "groups"):
                if not isinstance(grp, SourceSequenceValue):
                    continue
                for item in grp.items:
                    if not isinstance(item, SourceMappingValue):
                        continue
                    entries = {e.key: e.value for e in item.entries}
                    name_v = entries.get("name")
                    if isinstance(name_v, SourceScalarValue) and isinstance(name_v.value, str):
                        vname = name_v.value.strip()
                        if vname and vname.lower() not in local_vars:
                            out.append((node_id, vname))
                    idx_v = entries.get("indices")
                    if isinstance(idx_v, SourceSequenceValue):
                        for sub in idx_v.items:
                            if isinstance(sub, SourceChild):
                                _collect_designators_in_node(
                                    builder, sub.node_id, dc, out, seen,
                                    known_names=known_names, local_vars=local_vars, in_array_ctor=False,
                                )
                    for skey in ("substr_start", "substr_end"):
                        sv = entries.get(skey)
                        if isinstance(sv, SourceChild):
                            _collect_designators_in_node(
                                builder, sv.node_id, dc, out, seen,
                                known_names=known_names, local_vars=local_vars, in_array_ctor=False,
                            )
            return
        if tag == "Format":
            return
        if tag == "DataStmt":
            if is_assignment_shaped_data_stmt(node):
                tgt_items_d = source_field(node, "targets")
                _collect_designators_in_node(
                    builder, tgt_items_d[0].node_id, dc, out, seen,  # type: ignore[union-attr]
                    known_names=known_names, local_vars=local_vars, in_array_ctor=False,
                )
                _collect_designators_in_node(
                    builder, tgt_items_d[2].node_id, dc, out, seen,  # type: ignore[union-attr]
                    known_names=known_names, local_vars=local_vars, in_array_ctor=False,
                )
                return
            from alforce.hir.semantic_builder import source_implied_do_all_parts as _sidap
            def _walk_data_tgt(tid: NodeID, active_locals: frozenset[str]) -> None:
                tn = builder.source_node(tid)
                ttag = str(tn.node_id.structural_path[1]) if len(tn.node_id.structural_path) > 1 else ""
                if ttag == "ImpliedDo":
                    ido_all = _sidap(tn)
                    if ido_all is not None:
                        iv_name, body_ids, start_id, end_id, step_id = ido_all
                        for cid in (start_id, end_id, step_id):
                            if cid is not None:
                                _collect_designators_in_node(
                                    builder, cid, dc, out, seen,
                                    known_names=known_names, local_vars=active_locals, in_array_ctor=False,
                                )
                        next_locals = active_locals | {iv_name.lower()}
                        for bid in body_ids:
                            _walk_data_tgt(bid, next_locals)
                        return
                _collect_designators_in_node(
                    builder, tid, dc, out, seen,
                    known_names=known_names, local_vars=active_locals, in_array_ctor=True,
                )

            for item in source_field(node, "targets"):
                if isinstance(item, SourceChild):
                    _walk_data_tgt(item.node_id, local_vars)
            for item in source_field(node, "values"):
                if isinstance(item, SourceChild):
                    val_node = builder.source_node(item.node_id)
                    vtag = str(val_node.node_id.structural_path[1]) if len(val_node.node_id.structural_path) > 1 else ""
                    if vtag == "DataRepeatCount":
                        cname = source_scalar_str(val_node, "count_name").strip()
                        if cname and cname.lower() not in local_vars:
                            out.append((item.node_id, cname))
                        for vf in source_field(val_node, "value"):
                            if isinstance(vf, SourceChild):
                                _collect_designators_in_node(
                                    builder, vf.node_id, dc, out, seen,
                                    known_names=known_names, local_vars=local_vars, in_array_ctor=False,
                                )
                    else:
                        _collect_designators_in_node(
                            builder, item.node_id, dc, out, seen,
                            known_names=known_names, local_vars=local_vars, in_array_ctor=False,
                        )
            return
        if tag == "ASTNode" and source_scalar_int(node, "node_type", -1) in _SUPPORTED_ASTNODE_TYPES:
            return
        if tag == "Goto" and source_scalar_bool(node, "is_assigned", False):
            label_var = source_scalar_str(node, "label_variable").strip()
            if label_var and label_var.lower() not in local_vars:
                out.append((node_id, label_var))
            return
        if tag in ("Allocate", "Deallocate"):
            for item in source_field(node, "allocations"):
                if isinstance(item, SourceMappingValue):
                    entries = {e.key: e.value for e in item.entries}
                    tgt_v = entries.get("target")
                    if not isinstance(tgt_v, SourceChild):
                        name_v = entries.get("name")
                        if isinstance(name_v, SourceScalarValue) and isinstance(name_v.value, str):
                            aname = name_v.value.strip()
                            if aname and "%" not in aname and "." not in aname and aname.lower() not in local_vars:
                                out.append((node_id, aname))
            for fname in ("stat_var", "errmsg"):
                sval = source_scalar_str(node, fname).strip()
                if sval and sval.lower() not in local_vars:
                    out.append((node_id, sval))
            _walk_source_fields(
                builder, node, dc, out, seen,
                known_names=known_names, local_vars=local_vars, in_array_ctor=False,
            )
            return
        if tag == "Return":
            alternate_var = source_scalar_str(node, "alternate_var").strip()
            if alternate_var and alternate_var.lower() not in local_vars:
                out.append((node_id, alternate_var))
        if tag not in _SUPPORTED_EXEC_STATEMENTS:
            if "Call" in tag or tag in ("ExternalStmt", "IntrinsicStmt", "EntryStmt"):
                family = "R5"
            elif tag in (
                "DataStmt",
                "EquivalenceStmt",
                "SaveStmt",
                "CommonStmt",
                "AllocateStmt",
                "DeallocateStmt",
                "NullifyStmt",
                "PointerAssignment",
            ):
                family = "R3"
            elif tag in (
                "FormatStmt",
                "NamelistStmt",
                "OpenStmt",
                "CloseStmt",
                "InquireStmt",
                "RewindStmt",
                "BackspaceStmt",
                "EndfileStmt",
            ):
                family = "R7"
            else:
                family = "R2"
            err = builder.mark_unsupported(
                CellKey(node_id, family, "stmt"),
                family,
                f"statement '{tag or node.kind.value}' is not supported in M2",
                node_id,
            ).error
            dc.error("E_UNSUP", str(err))
            return

    if node.kind is SourceNodeKind.IO_STATEMENT:
        _IO_VAR_SPEC_KEYS = (
            "iostat_var", "iomsg_var", "size_out_var", "exist_var", "opened_var",
            "name_var", "named_var", "sequential_var", "direct_var", "number_var",
            "access_var", "blank_var", "recl_var", "nextrec_var", "formatted_var",
            "form_var", "pos_var", "size_var", "action_var", "position_var",
            "delim_var", "pad_var", "unformatted_var", "stream_var",
        )
        for spec_k in _IO_VAR_SPEC_KEYS:
            sv_str = source_scalar_str(node, spec_k).strip()
            if sv_str and sv_str.isidentifier() and sv_str.lower() not in local_vars:
                out.append((node_id, sv_str))
        for fld in node.fields:
            for sub in fld.items:
                if isinstance(sub, SourceMappingValue):
                    for me in sub.entries:
                        if me.key == "newunit" and isinstance(me.value, SourceScalarValue) and isinstance(me.value.value, str):
                            nu = me.value.value.strip()
                            if nu and nu.isidentifier() and nu.lower() not in local_vars:
                                out.append((node_id, nu))
                        elif isinstance(me.value, SourceChild):
                            _collect_designators_in_node(
                                builder, me.value.node_id, dc, out, seen,
                                known_names=known_names, local_vars=local_vars, in_array_ctor=False,
                            )
        _walk_source_fields(
            builder, node, dc, out, seen,
            known_names=known_names, local_vars=local_vars, in_array_ctor=False,
        )
        return

    _walk_source_fields(
        builder, node, dc, out, seen,
        known_names=known_names, local_vars=local_vars, in_array_ctor=in_array_ctor,
    )


def _walk_source_fields(
    builder: SemanticBuilder,
    node: SourceNode,
    dc: DiagnosticCollector,
    out: list[tuple[NodeID, str]],
    seen: set[NodeID] | None = None,
    *,
    known_names: frozenset[str] = frozenset(),
    local_vars: frozenset[str] = frozenset(),
    in_array_ctor: bool = False,
) -> None:
    stack: list[object] = [
        item for fld in reversed(node.fields) for item in reversed(fld.items)
    ]
    while stack:
        val = stack.pop()
        if isinstance(val, SourceChild):
            _collect_designators_in_node(
                builder, val.node_id, dc, out, seen,
                known_names=known_names, local_vars=local_vars, in_array_ctor=in_array_ctor,
            )
        elif isinstance(val, SourceActual):
            stack.append(val.value)
        elif hasattr(val, "choice") and isinstance(getattr(val, "choice"), SourceChoice):
            stack.append(getattr(val, "choice"))
        elif hasattr(val, "expression_node") and isinstance(getattr(val, "expression_node"), NodeID):
            _collect_designators_in_node(
                builder, getattr(val, "expression_node"), dc, out, seen,
                known_names=known_names, local_vars=local_vars, in_array_ctor=in_array_ctor,
            )
        elif isinstance(val, SourceChoice):
            for alt in reversed(val.alternatives):
                stack.extend(reversed(alt.items))
        elif isinstance(val, SourceFieldValueChoice):
            for val_alt in reversed(val.alternatives):
                stack.append(val_alt.value)
        elif hasattr(val, "entries") and isinstance(getattr(val, "entries"), tuple):
            for entry in reversed(getattr(val, "entries")):
                if hasattr(entry, "value"):
                    stack.append(getattr(entry, "value"))
        elif hasattr(val, "items") and isinstance(getattr(val, "items"), tuple):
            stack.extend(reversed(getattr(val, "items")))
        elif hasattr(val, "expression"):
            stack.append(getattr(val, "expression"))


def _collect_selector_designators(
    builder: SemanticBuilder,
    sel: object,
    dc: DiagnosticCollector,
    out: list[tuple[NodeID, str]],
    seen: set[NodeID],
    *,
    known_names: frozenset[str] = frozenset(),
) -> None:
    if not isinstance(sel, SourceTypeSelectorSyntax):
        return
    expr = sel.expression
    if isinstance(expr, SourceChild):
        _collect_designators_in_node(
            builder, expr.node_id, dc, out, seen, known_names=known_names
        )
    elif isinstance(expr, SourceSequenceValue):
        for sub in expr.items:
            if isinstance(sub, SourceChild):
                _collect_designators_in_node(
                    builder, sub.node_id, dc, out, seen, known_names=known_names
                )


def _default_implicit_type(
    name: str,
    ctx: PassContext,
    *,
    int_w: int | None = None,
    real_w: int | None = None,
) -> tuple[str, int]:
    first = name[:1].lower()
    if "i" <= first <= "n":
        return "INTEGER", int(int_w if int_w is not None else ctx.int_width)
    return "REAL", int(real_w if real_w is not None else ctx.real_width)


class ImplicitEntityPass(Pass):
    """Create implicit scalar entities only where IMPLICIT NONE does not cover a reference."""

    name = "implicit-entity"
    description = "Collect implicit scalar entities using Fortran default implicit rules"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "declarations_collected", "associations_closed"}
    produces = {"implicit_entities_collected"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "implicit-entity missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        arena: GuardArena = builder.guard_arena()

        stmt_funcs_all = builder.stmt_funcs()
        stmt_func_by_scope_node: dict[tuple[ScopeID, NodeID], Any] = {}
        stmt_funcs_by_scope: dict[ScopeID, list[Any]] = {}
        stmt_func_by_scope_name: dict[tuple[ScopeID, str], Any] = {}
        for sf in stmt_funcs_all:
            stmt_func_by_scope_node.setdefault((sf.scope_id, sf.stmt_node_id), sf)
            stmt_funcs_by_scope.setdefault(sf.scope_id, []).append(sf)
            stmt_func_by_scope_name.setdefault((sf.scope_id, sf.name), sf)

        ordered_units = sorted(
            builder.solve_unit_order(),
            key=lambda u: 1 if (u.is_internal_procedure or u.is_module_procedure) else 0,
        )
        for unit in ordered_units:
            unit_node = builder.source_node(unit.unit_node_id)
            existing = dict(builder.decl_arms_for_scope(unit.unit_scope))
            known_names = frozenset(existing.keys())
            designators: list[tuple[NodeID, str]] = []
            seen_nodes: set[NodeID] = set()
            if unit.unit_kind == "Function":
                for hdr_nid in (unit.prefix_return_kind_node, unit.prefix_return_len_node):
                    if hdr_nid is not None:
                        _collect_designators_in_node(
                            builder,
                            hdr_nid,
                            dc,
                            designators,
                            seen_nodes,
                            known_names=known_names,
                        )
            for phase, child_id in iter_unit_body_nodes(builder, unit_node):
                child = builder.source_node(child_id)
                stmt_func = stmt_func_by_scope_node.get((unit.unit_scope, child_id))
                if stmt_func is not None:
                    designators.append((child_id, stmt_func.name))
                    _collect_designators_in_node(
                        builder, stmt_func.body_node_id, dc, designators, seen_nodes,
                        known_names=known_names, local_vars=frozenset(stmt_func.dummy_names))
                    continue
                if child.kind is SourceNodeKind.DECLARATION and phase in (
                    SourceUnitBodyPhase.SPECIFICATION,
                    SourceUnitBodyPhase.GUARDED,
                ):
                    _collect_selector_designators(
                        builder,
                        source_single_field(child, "kind_selector"),
                        dc,
                        designators,
                        seen_nodes,
                        known_names=known_names,
                    )
                    _collect_selector_designators(
                        builder,
                        source_single_field(child, "length_selector"),
                        dc,
                        designators,
                        seen_nodes,
                        known_names=known_names,
                    )
                    is_common_or_nml = source_scalar_str(child, "var_type").strip().upper() in ("COMMON", "NAMELIST")
                    for var_item in source_field(child, "variables"):
                        if isinstance(var_item, SourceChild):
                            vnode = builder.source_node(var_item.node_id)
                            if is_common_or_nml:
                                vname = source_scalar_str(vnode, "name").strip()
                                if vname:
                                    designators.append((var_item.node_id, vname))
                            _collect_selector_designators(
                                builder,
                                source_single_field(vnode, "length_selector"),
                                dc,
                                designators,
                                seen_nodes,
                                known_names=known_names,
                            )
                            for dspec in source_decl_dimensions(vnode, child):
                                for cid in (dspec.lower_node, dspec.upper_node):
                                    if cid is not None:
                                        _collect_designators_in_node(
                                            builder,
                                            cid,
                                            dc,
                                            designators,
                                            seen_nodes,
                                            known_names=known_names,
                                        )
                            init_v = source_single_field(vnode, "initial_value")
                            if isinstance(init_v, SourceChild):
                                _collect_designators_in_node(
                                    builder,
                                    init_v.node_id,
                                    dc,
                                    designators,
                                    seen_nodes,
                                    known_names=known_names,
                                )
                    continue
                if phase is SourceUnitBodyPhase.SPECIFICATION:
                    if child.kind is not SourceNodeKind.DIRECTIVE:
                        _collect_designators_in_node(
                            builder,
                            child_id,
                            dc,
                            designators,
                            seen_nodes,
                            known_names=known_names,
                        )
                    continue
                if phase in (SourceUnitBodyPhase.EXECUTION, SourceUnitBodyPhase.GUARDED):
                    _collect_designators_in_node(
                        builder,
                        child_id,
                        dc,
                        designators,
                        seen_nodes,
                        known_names=known_names,
                    )

            for arms in existing.values():
                for arm in arms:
                    if arm.var_type in ("PARAMETER", "DIMENSION"):
                        designators.append((arm.decl_node_id, builder.entity_name(arm.entity_id)))
            for srec in builder.save_stmt_records_in_scope(unit.unit_scope):
                for vn in srec.var_names:
                    designators.append((srec.node_id, vn))
            stmt_func_names = {sf.name for sf in stmt_funcs_by_scope.get(unit.unit_scope, ())}
            function_call_names: set[str] = set()
            external_call_names: set[str] = set()
            external_call_scope_names: set[tuple[ScopeID, str]] = set()
            # Discover calls independently of the designator walk: statement
            # functions supply a local dummy-name environment and therefore
            # intentionally do not enter its shared ``seen_nodes`` set.
            call_nodes: set[tuple[NodeID, ScopeID]] = set()
            ptr_assign_rhs_idents: list[tuple[NodeID, str]] = []
            walked: set[NodeID] = set()
            pending: list[tuple[ScopeID, object]] = [
                *(
                    (unit.unit_scope, SourceChild(hdr_nid))
                    for hdr_nid in (
                        (unit.prefix_return_kind_node, unit.prefix_return_len_node)
                        if unit.unit_kind == "Function"
                        else ()
                    )
                    if hdr_nid is not None
                ),
                *((unit.unit_scope, SourceChild(child_id)) for _, child_id in iter_unit_body_nodes(builder, unit_node)),
            ]
            while pending:
                cur_scope, item = pending.pop()
                if isinstance(item, SourceChild):
                    nid = item.node_id
                    if nid in walked or not builder.has_source_node(nid):
                        continue
                    walked.add(nid)
                    n = builder.source_node(nid)
                    path = n.node_id.structural_path
                    if len(path) > 1 and path[1] == "InterfaceBlock":
                        continue
                    if len(path) > 1 and path[1] == "BlockConstruct":
                        blk_c = builder.block_for_node(nid)
                        next_scope = blk_c.block_scope if blk_c is not None else cur_scope
                    else:
                        next_scope = cur_scope
                    if len(path) > 1 and path[1] == "PointerAssignment":
                        rhs_f = source_single_field(n, "value")
                        if isinstance(rhs_f, SourceChild) and builder.has_source_node(rhs_f.node_id):
                            rhs_n = builder.source_node(rhs_f.node_id)
                            rhs_path = rhs_n.node_id.structural_path
                            if len(rhs_path) > 1 and rhs_path[1] == "Identifier":
                                rhs_nm = (
                                    source_scalar_str(rhs_n, "name") or source_scalar_str(rhs_n, "base_name")
                                ).strip()
                                if rhs_nm:
                                    ptr_assign_rhs_idents.append((rhs_f.node_id, rhs_nm))
                    if len(path) > 1 and path[1] == "FunctionCall":
                        inner_val_nid = unwrap_percent_val_node(builder, nid, builder.node_guard(nid))
                        if inner_val_nid is not None:
                            pending.append((next_scope, SourceChild(inner_val_nid)))
                            continue
                    if len(path) > 1 and path[1] in ("Call", "FunctionCall"):
                        call_nodes.add((nid, cur_scope))
                    for field in n.fields:
                        pending.extend((next_scope, f_it) for f_it in field.items)
                elif isinstance(item, SourceTypeSelectorSyntax):
                    pending.append((cur_scope, item.expression))
                    pending.append((cur_scope, item.syntax))
                elif isinstance(item, SourceTypeSelectorSiteSyntax):
                    pending.append((cur_scope, item.selector))
                elif isinstance(item, SourceActual):
                    pending.append((cur_scope, item.value))
                elif hasattr(item, "choice") and isinstance(getattr(item, "choice"), SourceChoice):
                    pending.append((cur_scope, getattr(item, "choice")))
                elif hasattr(item, "expression_node") and isinstance(getattr(item, "expression_node"), NodeID):
                    pending.append((cur_scope, SourceChild(getattr(item, "expression_node"))))
                elif isinstance(item, SourceChoice):
                    for alternative in item.alternatives:
                        pending.extend((cur_scope, a_it) for a_it in alternative.items)
                elif isinstance(item, SourceFieldValueChoice):
                    pending.extend((cur_scope, alternative.value) for alternative in item.alternatives)
                elif hasattr(item, "entries") and isinstance(getattr(item, "entries"), tuple):
                    pending.extend(
                        (cur_scope, entry.value)
                        for entry in getattr(item, "entries")
                        if hasattr(entry, "value")
                    )
                elif hasattr(item, "items") and isinstance(getattr(item, "items"), tuple):
                    pending.extend((cur_scope, s_it) for s_it in getattr(item, "items"))
            for nid, call_scope in sorted(call_nodes, key=lambda pair: (repr(pair[0]), repr(pair[1]))):
                source = builder.source_node(nid)
                path = source.node_id.structural_path
                tag = str(path[1]) if len(path) > 1 else ""
                if tag not in ("Call", "FunctionCall"):
                    continue
                name = (source_scalar_str(source, "name") or source_scalar_str(source, "base_name")).strip().lower()
                scope_arms_map = existing if call_scope == unit.unit_scope else builder.decl_arms_for_scope(call_scope)
                arms = scope_arms_map.get(name, ())
                explicit_external = any(arm.is_external or arm.is_procedure for arm in arms)
                explicit_intrinsic = any(arm.is_intrinsic for arm in arms)
                all_dummy_names = set(unit.dummy_names)
                for ent in unit.entries:
                    all_dummy_names.update(ent.dummy_names)
                is_array = any(arm.dim_specs for arm in arms) and not explicit_external
                if not is_array and not explicit_external:
                    resolved = builder.resolve_name_in_scope(
                        call_scope, name, builder.node_guard(nid)
                    )
                    for case in resolved.cases:
                        target_eid = case.entity_id
                        orig_name = (
                            case.edge.original_name.lower()
                            if case.edge is not None
                            else name
                        )
                        target_arms = builder.decl_arms_for_scope(target_eid.scope).get(
                            orig_name, ()
                        )
                        if not target_arms:
                            target_arms = tuple(
                                arm
                                for arms_v in builder.decl_arms_for_scope(target_eid.scope).values()
                                for arm in arms_v
                                if arm.entity_id == target_eid
                            )
                        if any(
                            arm.entity_id == target_eid and arm.dim_specs
                            for arm in target_arms
                        ):
                            is_array = True
                            break
                        if any(
                            arm.entity_id == target_eid and arm.is_intrinsic and not arm.is_external
                            for arm in target_arms
                        ):
                            explicit_intrinsic = True
                            break
                is_dummy_arg = name in all_dummy_names and not is_array
                has_visible_user_proc = (
                    tag == "Call"
                    and (
                        builder.resolve_procedure_unit(call_scope, name) is not None
                        or bool(builder.resolve_name_in_scope(call_scope, name.lower(), builder.node_guard(nid)).cases)
                    )
                )
                is_builtin_sub = (
                    tag == "Call"
                    and not explicit_external
                    and not is_dummy_arg
                    and (
                        explicit_intrinsic
                        or (
                            name.upper() in _SUPPORTED_INTRINSIC_SUBROUTINES
                            and not has_visible_user_proc
                        )
                    )
                )
                is_derived_type_ctor = (
                    tag == "FunctionCall"
                    and builder.resolve_derived_type_in_scope(
                        call_scope, name, builder.node_guard(nid)
                    ) is not None
                    and not builder.visible_generics_in_scope(call_scope, name)
                )
                is_via_call = (
                    tag == "Call"
                    and isinstance(source_single_field(source, "called_via"), SourceChild)
                )
                is_user = (
                    not is_derived_type_ctor
                    and not is_via_call
                    and (
                        (tag == "Call" and not is_builtin_sub)
                        or explicit_external
                        or name in stmt_func_names
                        or (
                            tag != "Call"
                            and not is_array
                            and not explicit_intrinsic
                            and (
                                is_dummy_arg
                                or name.upper() not in _SUPPORTED_INTRINSIC_FUNCTIONS
                                or bool(builder.visible_generics_in_scope(call_scope, name))
                            )
                        )
                    )
                )
                if name and is_user:
                    builder.add_call(CollectedCallRecord(nid, call_scope, builder.node_guard(nid),
                                                         name, tag == "Call", source.origin))
                    if is_dummy_arg and not explicit_intrinsic:
                        external_call_names.add(name)
                        external_call_scope_names.add((call_scope, name))
                    if tag == "FunctionCall" and name not in stmt_func_names:
                        function_call_names.add(name)
                        external_call_names.add(name)
                        external_call_scope_names.add((call_scope, name))
                        # EXTERNAL may override an intrinsic with no explicit
                        # result type; implicit typing still applies to calls.
                        if explicit_external:
                            designators.append((nid, name))
            for escope, ename in external_call_scope_names:
                if escope == unit.unit_scope and ename in existing:
                    updated = tuple(replace(arm, is_external=True) for arm in existing[ename])
                    builder.replace_decl_arms(unit.unit_scope, ename, list(updated))
                    existing[ename] = updated
                elif escope != unit.unit_scope:
                    blk_arms = builder.decl_arms_for_key(escope, ename)
                    if blk_arms:
                        builder.replace_decl_arms(
                            escope, ename, [replace(arm, is_external=True) for arm in blk_arms]
                        )
            scalar_desig_names = {raw_n.strip().lower() for _did, raw_n in designators}
            all_dummy_l = {d.lower() for d in unit.dummy_names}
            for ent_u in unit.entries:
                all_dummy_l.update(d.lower() for d in ent_u.dummy_names)
            fn_called_names = {
                (
                    source_scalar_str(builder.source_node(nid), "name")
                    or source_scalar_str(builder.source_node(nid), "base_name")
                ).strip().lower()
                for nid, _cscope in call_nodes
                if len(builder.source_node(nid).node_id.structural_path) > 1
                and builder.source_node(nid).node_id.structural_path[1] == "FunctionCall"
            }
            for name, arms in list(existing.items()):
                if (
                    name.upper() in _SUPPORTED_INTRINSIC_FUNCTIONS
                    and name in fn_called_names
                    and name not in all_dummy_l
                    and name not in stmt_func_names
                    and name not in scalar_desig_names
                    and arms
                    and not any(
                        a.dim_specs
                        or a.is_external
                        or a.is_procedure
                        or a.is_parameter
                        or a.is_allocatable
                        or a.is_pointer
                        or a.initializer_node is not None
                        or a.is_save
                        for a in arms
                    )
                ):
                    updated_intr = tuple(replace(a, is_intrinsic=True) for a in arms)
                    builder.replace_decl_arms(unit.unit_scope, name, list(updated_intr))
                    existing[name] = updated_intr
            local_only_names: set[str] = set()
            for nm_pd, e_arms_pd in existing.items():
                if any(a.var_type in ("PARAMETER", "DIMENSION") for a in e_arms_pd):
                    local_only_names.add(nm_pd)
            for raw_d in unit.dummy_names:
                designators.append((unit.unit_node_id, raw_d))
                local_only_names.add(raw_d.lower())
            if unit.unit_kind == "Function" and unit.result_name:
                designators.append((unit.unit_node_id, unit.result_name))
                local_only_names.add(unit.result_name.lower())
            for ent in unit.entries:
                for raw_d in ent.dummy_names:
                    designators.append((ent.node_id, raw_d))
                    local_only_names.add(raw_d.lower())
                if unit.unit_kind == "Function" and ent.result_name:
                    designators.append((ent.node_id, ent.result_name))
                    local_only_names.add(ent.result_name.lower())
            unit_cray_ptrs = builder.cray_pointers_for_scope(unit.unit_scope)
            cray_ptr_names = {cp.pointer_name for cp in unit_cray_ptrs}
            for cp in unit_cray_ptrs:
                designators.append((cp.node_id, cp.pointer_name))
                designators.append((cp.node_id, cp.pointee_name))
            covered_explicit: dict[str, GuardID] = {
                name: arena.or_(
                    *(
                        arm.guard
                        for arm in arms
                        if (not arm.is_attr_only or arm.is_procedure)
                        and arm.var_type not in ("PARAMETER", "DIMENSION")
                    )
                )
                for name, arms in existing.items()
                if any(
                    (not arm.is_attr_only or arm.is_procedure)
                    and arm.var_type not in ("PARAMETER", "DIMENSION")
                    for arm in arms
                )
            }
            local_none_guard = builder.implicit_none_guard(unit.unit_scope)
            host_none_guard = arena.false()
            local_rules = list(builder.implicit_rules_for_scope(unit.unit_scope))
            custom_rules = list(local_rules)
            parent_walk = builder.parent_scope_of(unit.unit_scope)
            while parent_walk is not None:
                host_none_guard = arena.or_(host_none_guard, builder.implicit_none_guard(parent_walk))
                if not custom_rules:
                    custom_rules = list(builder.implicit_rules_for_scope(parent_walk))
                parent_walk = builder.parent_scope_of(parent_walk)
            implicit_seen: dict[str, tuple[EntityID, str]] = {}
            next_pos_by_decl: dict[NodeID, int] = {}
            for arms_list in existing.values():
                for arm_item in arms_list:
                    dn = arm_item.entity_id.declaration_node
                    pos_after = arm_item.entity_id.item_position + 1
                    if pos_after > next_pos_by_decl.get(dn, 0):
                        next_pos_by_decl[dn] = pos_after

            from alforce.intrinsics import INTRINSIC_PROCEDURE_SIGNATURES as _INTR_PROC_SIGS

            _intr_type_map = {
                "real": ("REAL", 0),
                "dbl": ("DOUBLE PRECISION", 8),
                "int": ("INTEGER", 0),
                "cplx": ("COMPLEX", 0),
                "dcplx": ("DOUBLE COMPLEX", 8),
                "char": ("CHARACTER", 0),
                "log": ("LOGICAL", 0),
            }
            for rhs_nid, raw_rhs in ptr_assign_rhs_idents:
                key_rhs = raw_rhs.lower()
                up_rhs = raw_rhs.upper()
                if up_rhs not in _INTR_PROC_SIGS or key_rhs in local_only_names or key_rhs in stmt_func_names:
                    continue
                rhs_g = builder.node_guard(rhs_nid)
                exp_g = covered_explicit.get(key_rhs, arena.false())
                uncov_rhs = arena.and_(rhs_g, arena.not_(exp_g))
                if arena.satisfiable(uncov_rhs) is Proof.NO:
                    continue
                if builder.resolve_name_in_scope(unit.unit_scope, key_rhs, uncov_rhs).cases:
                    continue
                if builder.resolve_procedure_unit(unit.unit_scope, key_rhs) is not None:
                    continue
                if key_rhs in existing and any(
                    a.is_external or a.is_procedure or a.is_pointer or a.is_allocatable or a.dim_specs
                    for a in existing[key_rhs]
                ):
                    continue
                sig_entry = _INTR_PROC_SIGS[up_rhs]
                i_vt, i_kw = _intr_type_map.get(sig_entry[0], ("REAL", 0))
                if key_rhs in implicit_seen:
                    intr_eid = implicit_seen[key_rhs][0]
                else:
                    d_pos = next_pos_by_decl.get(rhs_nid, 0)
                    next_pos_by_decl[rhs_nid] = d_pos + 1
                    intr_eid = EntityID(
                        kind=EntityKind.PROCEDURE,
                        scope=unit.unit_scope,
                        declaration_node=rhs_nid,
                        item_position=d_pos,
                    )
                    implicit_seen[key_rhs] = (intr_eid, raw_rhs)
                    builder.set_entity_name(intr_eid, raw_rhs)
                builder.add_decl_arm(
                    CollectedDeclArm(
                        entity_id=intr_eid,
                        scope_id=unit.unit_scope,
                        var_name=key_rhs,
                        guard=uncov_rhs,
                        var_type=i_vt,
                        kind_value=i_kw,
                        kind_name="",
                        kind_selector_node=None,
                        kind_selector_token="",
                        is_parameter=False,
                        initializer_node=None,
                        decl_node_id=rhs_nid,
                        origin=builder.source_node(rhs_nid).origin,
                        is_intrinsic=True,
                        is_procedure=True,
                    )
                )
                covered_explicit[key_rhs] = arena.or_(exp_g, uncov_rhs)
                builder.register_local_entity(unit.unit_scope, key_rhs, intr_eid, uncov_rhs)

            for desig_id, raw_name in designators:
                key_name = raw_name.lower()
                ref_guard = builder.node_guard(desig_id)
                explicit_guard = covered_explicit.get(key_name, arena.false())
                uncovered = arena.and_(ref_guard, arena.not_(explicit_guard))
                if arena.satisfiable(uncovered) is Proof.NO:
                    continue
                if key_name not in local_only_names and not (key_name in cray_ptr_names and key_name in existing):
                    resolved_assoc = builder.resolve_name_in_scope(unit.unit_scope, key_name, uncovered)
                    uncovered = resolved_assoc.unresolved_guard
                    if arena.satisfiable(uncovered) is Proof.NO:
                        continue

                if key_name in cray_ptr_names:
                    if key_name in existing:
                        entity_id = existing[key_name][0].entity_id
                    elif key_name in implicit_seen:
                        entity_id = implicit_seen[key_name][0]
                    else:
                        decl_pos = next_pos_by_decl.get(desig_id, 0)
                        next_pos_by_decl[desig_id] = decl_pos + 1
                        entity_id = EntityID(
                            kind=EntityKind.DATA, scope=unit.unit_scope,
                            declaration_node=desig_id, item_position=decl_pos)
                        implicit_seen[key_name] = (entity_id, raw_name)
                        builder.set_entity_name(entity_id, raw_name)
                    desig_origin = builder.source_node(desig_id).origin
                    cp_guard = uncovered
                    builder.add_decl_arm(
                        CollectedDeclArm(
                            entity_id=entity_id,
                            scope_id=unit.unit_scope,
                            var_name=key_name,
                            guard=cp_guard,
                            var_type="INTEGER",
                            kind_value=8,
                            kind_name="",
                            kind_selector_node=None,
                            kind_selector_token="",
                            is_parameter=False,
                            initializer_node=None,
                            decl_node_id=desig_id,
                            origin=desig_origin,
                        )
                    )
                    builder.register_local_entity(unit.unit_scope, key_name, entity_id, cp_guard)
                    covered_explicit[key_name] = arena.or_(
                        covered_explicit.get(key_name, arena.false()), cp_guard
                    )
                    continue

                first_char = key_name[:1]
                local_rule_guards = [r.guard for r in local_rules if r.letter == first_char]
                local_rule_cov = arena.or_(*local_rule_guards) if local_rule_guards else arena.false()
                none_for_name = arena.or_(
                    local_none_guard,
                    arena.and_(host_none_guard, arena.not_(local_rule_cov)),
                )
                implicit_allowed = arena.and_(uncovered, arena.not_(none_for_name))
                if arena.satisfiable(implicit_allowed) is Proof.NO:
                    continue

                if key_name in existing:
                    entity_id = existing[key_name][0].entity_id
                elif key_name in implicit_seen:
                    entity_id = implicit_seen[key_name][0]
                else:
                    decl_pos = next_pos_by_decl.get(desig_id, 0)
                    next_pos_by_decl[desig_id] = decl_pos + 1
                    _sf_match = stmt_func_by_scope_name.get((unit.unit_scope, key_name))
                    stmt_entity = _sf_match.entity_id if _sf_match is not None else None
                    entity_id = stmt_entity or EntityID(
                        kind=EntityKind.DATA, scope=unit.unit_scope,
                        declaration_node=desig_id, item_position=decl_pos)
                    implicit_seen[key_name] = (entity_id, raw_name)
                    builder.set_entity_name(entity_id, raw_name)

                desig_origin = builder.source_node(desig_id).origin
                matching_rules = [r for r in custom_rules if r.letter == first_char]
                unit_fopts = builder.file_compile_options(unit.unit_scope.file_id)
                ext_flag = key_name in external_call_names
                covered_custom = arena.false()
                for rule in matching_rules:
                    rule_guard = arena.and_(implicit_allowed, rule.guard)
                    if arena.satisfiable(rule_guard) is Proof.NO:
                        continue
                    covered_custom = arena.or_(covered_custom, rule_guard)
                    is_char = rule.var_type == "CHARACTER"
                    r_vtype = "INTEGER" if rule.var_type == "BYTE" else rule.var_type
                    r_kind = (
                        rule.kind_or_len
                        if (not is_char and rule.kind_or_len > 0)
                        else (1 if rule.var_type == "BYTE" else 0)
                    )
                    is_assumed_char = (
                        is_char
                        and rule.kind_or_len == -1
                        and not rule.length_name
                        and rule.length_expr_node is None
                    )
                    r_clen = (
                        rule.kind_or_len
                        if (is_char and rule.kind_or_len > 0)
                        else (0 if (is_assumed_char or rule.length_name or rule.length_expr_node is not None) else (1 if is_char else 0))
                    )
                    builder.add_decl_arm(
                        CollectedDeclArm(
                            entity_id=entity_id,
                            scope_id=unit.unit_scope,
                            var_name=key_name,
                            guard=rule_guard,
                            var_type=r_vtype,
                            kind_value=r_kind,
                            kind_name="",
                            kind_selector_node=None,
                            kind_selector_token="",
                            is_parameter=False,
                            initializer_node=None,
                            decl_node_id=desig_id,
                            origin=desig_origin,
                            char_len_value=r_clen,
                            char_len_name=rule.length_name,
                            char_len_inquiry=rule.length_inquiry,
                            char_len_expr_node=rule.length_expr_node,
                            char_len_is_assumed=is_assumed_char,
                            is_external=ext_flag,
                        )
                    )

                remaining = arena.and_(implicit_allowed, arena.not_(covered_custom))
                if arena.satisfiable(remaining) is not Proof.NO:
                    var_type, kind_w = _default_implicit_type(
                        raw_name, ctx, int_w=unit_fopts.int_width, real_w=unit_fopts.real_width
                    )
                    builder.add_decl_arm(
                        CollectedDeclArm(
                            entity_id=entity_id,
                            scope_id=unit.unit_scope,
                            var_name=key_name,
                            guard=remaining,
                            var_type=var_type,
                            kind_value=kind_w,
                            kind_name="",
                            kind_selector_node=None,
                            kind_selector_token="",
                            is_parameter=False,
                            initializer_node=None,
                            decl_node_id=desig_id,
                            origin=desig_origin,
                            is_external=ext_flag,
                        )
                    )
                prev = covered_explicit.get(key_name, arena.false())
                covered_explicit[key_name] = arena.or_(prev, implicit_allowed)
                builder.register_local_entity(unit.unit_scope, key_name, entity_id, implicit_allowed)

            # Statement-function dummy names have local identities but inherit
            # the type of the same name in the enclosing scoping unit.
            outer_decls = builder.decl_arms_for_scope(unit.unit_scope)
            for sf in stmt_funcs_by_scope.get(unit.unit_scope, ()):
                for dummy_name, dummy_id, dummy_entity in zip(
                        sf.dummy_names, sf.dummy_node_ids, sf.dummy_entities):
                    inherited = [arm for arm in outer_decls.get(dummy_name, ())
                                 if not arm.is_attr_only and arm.var_type not in ("DIMENSION", "PARAMETER")]
                    covered_dummy = arena.false()
                    for arm in inherited:
                        guard = arena.and_(sf.guard, arm.guard)
                        if arena.satisfiable(guard) is Proof.NO:
                            continue
                        if arm.dim_specs:
                            err = builder.mark_conflict(
                                CellKey(dummy_id, "R4", "stmt_func_dummy_shape"),
                                "statement-function dummy must be scalar", node_id=dummy_id).error
                            dc.error("E_CONFLICT", str(err))
                            continue
                        builder.add_decl_arm(replace(
                            arm, entity_id=dummy_entity, scope_id=dummy_entity.scope,
                            guard=guard, decl_node_id=dummy_id, is_parameter=False,
                            initializer_node=None, is_optional=False, is_value=False,
                            intent="", is_external=False))
                        covered_dummy = arena.or_(covered_dummy, guard)
                    first_char_d = dummy_name[:1]
                    local_d_guards = [r.guard for r in local_rules if r.letter == first_char_d]
                    local_d_cov = arena.or_(*local_d_guards) if local_d_guards else arena.false()
                    none_for_dummy = arena.or_(
                        local_none_guard,
                        arena.and_(host_none_guard, arena.not_(local_d_cov)),
                    )
                    uncovered = arena.and_(sf.guard, arena.not_(covered_dummy), arena.not_(none_for_dummy))
                    for rule in custom_rules:
                        if rule.letter != dummy_name[:1]:
                            continue
                        active = arena.and_(uncovered, rule.guard)
                        if arena.satisfiable(active) is Proof.NO:
                            continue
                        is_char = rule.var_type == "CHARACTER"
                        is_assumed_sf_c = is_char and rule.kind_or_len == -1
                        builder.add_decl_arm(CollectedDeclArm(
                            dummy_entity, dummy_entity.scope, dummy_name, active, rule.var_type,
                            rule.kind_or_len if not is_char and rule.kind_or_len > 0 else 0,
                            "", None, "", False, None, dummy_id, sf.origin,
                            char_len_value=(rule.kind_or_len if is_char and rule.kind_or_len > 0
                                            else 0 if is_assumed_sf_c else 1 if is_char and not rule.length_name else 0),
                            char_len_name=rule.length_name, char_len_inquiry=rule.length_inquiry,
                            char_len_is_assumed=is_assumed_sf_c))
                        covered_dummy = arena.or_(covered_dummy, active)
                    remaining = arena.and_(sf.guard, arena.not_(covered_dummy), arena.not_(none_for_dummy))
                    if arena.satisfiable(remaining) is not Proof.NO:
                        sf_fopts = builder.file_compile_options(unit.unit_scope.file_id)
                        var_type, width = _default_implicit_type(
                            dummy_name, ctx, int_w=sf_fopts.int_width, real_w=sf_fopts.real_width
                        )
                        builder.add_decl_arm(CollectedDeclArm(
                            dummy_entity, dummy_entity.scope, dummy_name, remaining, var_type,
                            width, "", None, "", False, None, dummy_id, sf.origin))
                    missing = arena.and_(sf.guard, arena.not_(covered_dummy), none_for_dummy)
                    if arena.satisfiable(missing) is not Proof.NO:
                        dc.error("E_UNBOUND", f"statement-function dummy '{dummy_name}' has no type")
                    else:
                        builder.register_local_entity(
                            dummy_entity.scope, dummy_name, dummy_entity, sf.guard
                        )

        ctx.implicit_entities_collected = StageToken("implicit-entity", self.name, ())
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
