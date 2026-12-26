"""WP2.5 Pass 2: collect program scopes and validate M2 top-level unit restrictions."""

from __future__ import annotations

import hashlib
import re
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from typing import Any

from alforce.hir.associations import CollectedBlockRecord
from alforce.hir.guards import Proof
from alforce.hir.semantic_builder import (
    CellKey,
    CollectedEntryRecord,
    CollectedUnitRecord,
    SemanticBuilder,
    merge_source_guard_domains,
    source_dummy_arguments,
    source_field,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_values import (
    CompilationID,
    ConfigDomainStatus,
    EntityID,
    EntityKind,
    FileCompileOptions,
    FileID,
    GuardID,
    InvalidSubdomainRecord,
    NodeID,
    ScopeID,
    ScopeKind,
    SourceFormatHint,
)
from alforce.hir.source_macro_provenance import canonical_normalized_dag
from alforce.hir.source_normalization import program_text_events
from alforce.hir.source_model import (
    NoSourceValue,
    SourceChild,
    SourceChoice,
    SourceEventBundle,
    SourceForm,
    SourceFieldValueChoice,
    SourceMacroEnvironmentEvent,
    SourceMappingValue,
    SourceNode,
    SourceNodeKind,
    SourceProgram,
    SourceSequenceValue,
    SourceToken,
    SourceTypeSelectorKind,
    SourceTypeSelectorSyntax,
    SourceUnitBodyPhase,
    SourceUnitBodySyntax,
)
from alforce.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
    flags_for_file,
)


_LOGICAL_EVENT_INDEX_CACHE: dict[
    tuple[int, Any],
    dict[FileID, tuple[list[int], list[int], list[tuple[int, int, int, tuple[SourceToken, ...], GuardID]]]],
] = {}


def _get_logical_event_index(
    builder: SemanticBuilder,
    file_id: FileID,
) -> tuple[list[int], list[int], list[tuple[int, int, int, tuple[SourceToken, ...], GuardID]]]:
    key = (id(builder), builder.compilation_id)
    by_fid = _LOGICAL_EVENT_INDEX_CACHE.get(key)
    if by_fid is None:
        if len(_LOGICAL_EVENT_INDEX_CACHE) >= 8:
            _LOGICAL_EVENT_INDEX_CACHE.clear()
        raw_by_fid: dict[FileID, list[tuple[int, int, int, tuple[SourceToken, ...], GuardID]]] = {}
        for prog_idx, sp_prog in enumerate(builder.source_programs()):
            for sf in sp_prog.files:
                if sf.file_id in raw_by_fid:
                    continue
                fixed_form = builder.source_form_for_file(sf.file_id) is SourceForm.FIXED
                bucket = raw_by_fid.setdefault(sf.file_id, [])
                for ev, tokens in program_text_events(sf, fixed_form=fixed_form):
                    sp_ev = ev.origin.source_span
                    bucket.append((sp_ev.start_line, sp_ev.end_line, prog_idx, tokens, ev.guard))
        by_fid = {}
        for fid, items in raw_by_fid.items():
            items.sort(key=lambda it: (it[0], it[1]))
            starts = [it[0] for it in items]
            max_ends: list[int] = []
            cur_max = 0
            for _s, e, _pi, _tev, _g in items:
                if e > cur_max:
                    cur_max = e
                max_ends.append(cur_max)
            by_fid[fid] = (starts, max_ends, items)
        _LOGICAL_EVENT_INDEX_CACHE[key] = by_fid
    return by_fid.get(file_id, ([], [], []))


def _collect_logical_statements_for_origin(
    builder: SemanticBuilder,
    file_id: FileID,
    guard: GuardID,
    start_line: int,
    end_line: int | None = None,
) -> list[list[str]]:
    """Collect logical Fortran token statements (splitting on EOL/; while joining & continuations)."""
    arena = builder.guard_arena()
    lines_map: dict[int, list[str]] = {}
    starts, max_ends, items = _get_logical_event_index(builder, file_id)
    if items:
        lo = bisect_left(max_ends, start_line)
        hi = bisect_right(starts, end_line) if end_line is not None else len(items)
        for ev_s, ev_e, prog_idx, tokens, raw_guard in items[lo:hi]:
            if ev_e < start_line:
                continue
            if end_line is not None and ev_s > end_line:
                break
            ev_guard = builder.remap_guard(raw_guard, prog_idx)
            if arena.satisfiable(arena.and_(guard, ev_guard)) is Proof.NO:
                continue
            for tok in tokens:
                s = tok.spelling.strip()
                if not s:
                    continue
                ln = tok.origin.source_span.start_line
                if ln < start_line or (end_line is not None and ln > end_line):
                    continue
                lines_map.setdefault(ln, []).append(s)
    stmts: list[list[str]] = []
    cur_stmt: list[str] = []
    continuing = False
    for ln in sorted(lines_map):
        toks = lines_map[ln]
        if toks and toks[0].startswith("#"):
            continue
        if continuing and toks and toks[0] == "&":
            toks = toks[1:]
        has_cont = bool(toks and toks[-1] == "&")
        if has_cont:
            toks = toks[:-1]
        depth = 0
        for s in toks:
            if s == "(":
                depth += 1
                cur_stmt.append(s)
            elif s == ")":
                depth = max(0, depth - 1)
                cur_stmt.append(s)
            elif s == ";" and depth == 0:
                if cur_stmt:
                    stmts.append(cur_stmt)
                    cur_stmt = []
            else:
                cur_stmt.append(s)
        continuing = has_cont
        if not continuing and cur_stmt:
            stmts.append(cur_stmt)
            cur_stmt = []
    if cur_stmt:
        stmts.append(cur_stmt)
    return stmts


def _parse_bind_c_suffix(
    tokens: list[str],
    proc_name: str,
) -> tuple[bool, str, str]:
    """Scan tokens after dummy list ')' for RESULT(r) and BIND(C[, NAME=...]).

    Returns (is_bind_c, bind_c_name, result_name).
    """
    is_bind_c = False
    bind_c_name = ""
    result_name = ""
    n = len(tokens)
    # Locate the first top-level parameter list if present, or scan full header after name
    i = 0
    depth = 0
    while i < n:
        u = tokens[i].upper()
        if tokens[i] == "(":
            depth += 1
        elif tokens[i] == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and u == "RESULT" and i + 2 < n and tokens[i + 1] == "(":
            result_name = tokens[i + 2].strip().lower()
        elif depth == 0 and u == "BIND" and i + 2 < n and tokens[i + 1] == "(":
            # Parse inside BIND(...)
            j = i + 2
            bdepth = 1
            btoks: list[str] = []
            while j < n and bdepth > 0:
                if tokens[j] == "(":
                    bdepth += 1
                elif tokens[j] == ")":
                    bdepth -= 1
                    if bdepth == 0:
                        break
                btoks.append(tokens[j])
                j += 1
            if btoks and btoks[0].upper() == "C":
                is_bind_c = True
                bind_c_name = proc_name.lower()
                for k in range(len(btoks) - 2):
                    if btoks[k].upper() == "NAME" and btoks[k + 1] == "=":
                        raw = btoks[k + 2]
                        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
                            raw = raw[1:-1].replace(raw[0] * 2, raw[0])
                        bind_c_name = raw
                        break
            i = j
        i += 1
    return is_bind_c, bind_c_name, result_name


def extract_unit_bind_c_from_source(
    builder: SemanticBuilder,
    node: SourceNode,
    guard: GuardID,
    raw_unit_name: str,
) -> tuple[bool, str]:
    """Recover BIND(C[, NAME=...]) on a unit header from guarded SourceTextEvent tokens."""
    s_line = node.origin.source_span.start_line
    stmts = _collect_logical_statements_for_origin(
        builder, node.origin.file_id, guard, s_line, s_line + 12
    )
    if not stmts:
        return False, ""
    is_bc, bc_name, _res = _parse_bind_c_suffix(stmts[0], raw_unit_name)
    return is_bc, bc_name


def _normalize_iface_type_tokens(type_toks: list[str]) -> tuple[str, int, str]:
    """Normalize Fortran type-spec tokens into ('TYPE_STR', char_len, char_len_expr)."""
    if not type_toks:
        return "", 0, ""
    up = [t.upper() for t in type_toks]
    base = up[0]
    if base == "DOUBLE" and len(up) > 1 and up[1] in ("PRECISION", "COMPLEX"):
        return f"DOUBLE {up[1]}", 0, ""
    if base in ("TYPE", "CLASS") and len(type_toks) >= 4 and type_toks[1] == "(":
        inner = "".join(type_toks[2:-1]).strip().upper()
        return f"{base}({inner})", 0, ""
    if base in ("INTEGER", "REAL", "LOGICAL", "COMPLEX", "CHARACTER", "BYTE"):
        char_len = 0
        char_len_expr = ""
        kind_part = ""
        if len(type_toks) >= 2 and type_toks[1] == "*":
            star_toks = type_toks[2:]
            if star_toks and star_toks[0] == "(" and star_toks[-1] == ")":
                star_toks = star_toks[1:-1]
            star_s = "".join(star_toks).strip()
            if base == "CHARACTER":
                if star_s == "*":
                    char_len = -1
                elif star_s.isdigit():
                    char_len = int(star_s)
                elif star_s:
                    char_len_expr = star_s
            elif star_s.isdigit():
                kind_part = star_s
        elif len(type_toks) >= 4 and type_toks[1] == "(" and type_toks[-1] == ")":
            inner_toks = type_toks[2:-1]
            # Split by top-level comma for CHARACTER(LEN=..., KIND=...)
            parts: list[list[str]] = [[]]
            d = 0
            for t in inner_toks:
                if t == "(":
                    d += 1
                elif t == ")":
                    d = max(0, d - 1)
                if t == "," and d == 0:
                    parts.append([])
                else:
                    parts[-1].append(t)
            for idx_p, part in enumerate(parts):
                p_up = "".join(part).strip().upper()
                if p_up.startswith("KIND="):
                    kind_part = p_up[5:].strip()
                elif p_up.startswith("LEN="):
                    lv = p_up[4:].strip()
                    if lv == "*":
                        char_len = -1
                    elif lv == ":":
                        char_len = -2
                    elif lv.isdigit():
                        char_len = int(lv)
                    elif lv:
                        char_len_expr = lv
                elif base == "CHARACTER" and idx_p == 0:
                    if p_up == "*":
                        char_len = -1
                    elif p_up == ":":
                        char_len = -2
                    elif p_up.isdigit():
                        char_len = int(p_up)
                    elif p_up:
                        char_len_expr = p_up
                else:
                    kind_part = p_up
        return (f"{base}({kind_part})" if kind_part else base), char_len, char_len_expr
    return "", 0, ""


def _parse_iface_use_stmt(
    st: list[str],
) -> tuple[str, bool, tuple[tuple[str, str], ...]] | None:
    """Parse ``USE`` inside an interface body into ``(mod_name, is_only, renames)``."""
    if not st or st[0].upper() != "USE":
        return None
    idx = 1
    if idx < len(st) and st[idx] == ",":
        idx += 1
        while idx < len(st) and st[idx] != "::":
            idx += 1
        if idx < len(st) and st[idx] == "::":
            idx += 1
    elif idx < len(st) and st[idx] == "::":
        idx += 1
    if idx >= len(st):
        return None
    mod_name = st[idx].strip().lower()
    if not mod_name or not (mod_name[0].isalpha() or mod_name[0] == "_"):
        return None
    idx += 1
    if idx >= len(st):
        return (mod_name, False, ())
    if st[idx] != ",":
        return (mod_name, False, ())
    rest = st[idx + 1 :]
    is_only = False
    if rest and rest[0].upper() == "ONLY":
        is_only = True
        if len(rest) >= 2 and rest[1] == ":":
            rest = rest[2:]
        else:
            rest = rest[1:]
    def _parse_use_item(cur_toks: list[str]) -> tuple[str, str] | None:
        if not cur_toks:
            return None
        if "=>" in cur_toks:
            ai = cur_toks.index("=>")
            if ai > 0 and ai + 1 < len(cur_toks):
                return (cur_toks[ai - 1].strip().lower(), cur_toks[ai + 1].strip().lower())
            return None
        for i in range(len(cur_toks) - 1):
            if cur_toks[i] == "=" and cur_toks[i + 1] == ">":
                if i > 0 and i + 2 < len(cur_toks):
                    return (cur_toks[i - 1].strip().lower(), cur_toks[i + 2].strip().lower())
                return None
        n = cur_toks[0].strip().lower()
        return (n, n) if n else None

    items: list[tuple[str, str]] = []
    cur: list[str] = []
    for tok in rest:
        if tok == ",":
            parsed_item = _parse_use_item(cur)
            if parsed_item is not None:
                items.append(parsed_item)
            cur = []
        else:
            cur.append(tok)
    parsed_item = _parse_use_item(cur)
    if parsed_item is not None:
        items.append(parsed_item)
    return (mod_name, is_only, tuple(items))


def extract_interface_procs_from_source(
    builder: SemanticBuilder,
    node: SourceNode,
    guard: GuardID,
    *,
    start_line: int | None = None,
) -> dict[str, dict[str, object]]:
    """Recover per-procedure BIND(C), return_type, param_types/lengths/attrs/dims for an InterfaceBlock."""
    s_line = start_line if start_line is not None else node.origin.source_span.start_line
    stmts = _collect_logical_statements_for_origin(builder, node.origin.file_id, guard, s_line)
    if not stmts:
        return {}
    out: dict[str, dict[str, object]] = {}
    depth = 0
    cur_proc: str | None = None
    cur_is_func = False
    cur_is_mod_proc = False
    cur_is_elem = False
    cur_res_name = ""
    cur_ret_type = ""
    cur_ret_len = 0
    cur_ret_len_expr = ""
    cur_param_names: list[str] = []
    cur_param_types: dict[str, str] = {}
    cur_param_lengths: dict[str, int] = {}
    cur_param_len_exprs: dict[str, str] = {}
    cur_param_attrs: dict[str, list[str]] = {}
    cur_param_dims: dict[str, tuple[str, ...]] = {}
    cur_is_bind_c = False
    cur_bind_c_name = ""
    cur_uses: list[tuple[str, bool, tuple[tuple[str, str], ...]]] = []

    nested_proc: str | None = None
    nested_is_func = False
    nested_res_name = ""
    nested_ret_type = ""
    nested_param_types: dict[str, str] = {}

    def _split_top_commas(toks: list[str]) -> list[list[str]]:
        parts: list[list[str]] = [[]]
        d = 0
        for tok in toks:
            if tok == "(":
                d += 1
            elif tok == ")":
                d = max(0, d - 1)
            if tok == "," and d == 0:
                parts.append([])
            else:
                parts[-1].append(tok)
        return parts

    def _parse_decl_stmt(st_toks: list[str]) -> tuple[str, int, str, list[str], tuple[str, ...], list[list[str]]]:
        u0_d = st_toks[0].upper()
        pd_d = 0
        cc_idx_d = -1
        for idx_d, tok_d in enumerate(st_toks):
            if tok_d == "(":
                pd_d += 1
            elif tok_d == ")":
                pd_d = max(0, pd_d - 1)
            elif pd_d == 0 and tok_d == "::":
                cc_idx_d = idx_d
                break
        if cc_idx_d != -1:
            lhs_d = st_toks[:cc_idx_d]
            rhs_d = st_toks[cc_idx_d + 1 :]
        else:
            pos_d = 0
            if u0_d == "DOUBLE" and len(st_toks) > 1 and st_toks[1].upper() in ("PRECISION", "COMPLEX"):
                pos_d = 2
            elif u0_d in ("INTEGER", "REAL", "LOGICAL", "COMPLEX", "CHARACTER", "BYTE", "TYPE", "CLASS"):
                pos_d = 1
                if pos_d < len(st_toks) and st_toks[pos_d] == "(":
                    pd2 = 1
                    pos_d += 1
                    while pos_d < len(st_toks) and pd2 > 0:
                        if st_toks[pos_d] == "(":
                            pd2 += 1
                        elif st_toks[pos_d] == ")":
                            pd2 -= 1
                        pos_d += 1
                elif pos_d < len(st_toks) and st_toks[pos_d] == "*":
                    pos_d += 1
                    if pos_d < len(st_toks) and st_toks[pos_d] == "(":
                        pd2 = 1
                        pos_d += 1
                        while pos_d < len(st_toks) and pd2 > 0:
                            if st_toks[pos_d] == "(":
                                pd2 += 1
                            elif st_toks[pos_d] == ")":
                                pd2 -= 1
                            pos_d += 1
                    elif pos_d < len(st_toks):
                        pos_d += 1
            lhs_d = st_toks[:pos_d]
            rhs_d = st_toks[pos_d:]
        if not rhs_d:
            return "", 0, "", [], (), []
        lhs_parts = _split_top_commas(lhs_d)
        type_str_d, clen_d, clen_expr_d = _normalize_iface_type_tokens(lhs_parts[0])
        attrs_d: list[str] = []
        attr_dims_d: tuple[str, ...] = ()
        attr_start_d = 1 if type_str_d else 0
        for p_d in lhs_parts[attr_start_d:]:
            au_d = "".join(p_d).strip().upper()
            if au_d in ("VALUE", "OPTIONAL", "POINTER", "ALLOCATABLE", "TARGET", "CONTIGUOUS", "SAVE"):
                attrs_d.append(au_d)
            elif au_d.startswith("INTENT(") and au_d.endswith(")"):
                attrs_d.append(au_d)
            elif au_d.startswith("DIMENSION(") and au_d.endswith(")") and "(" in p_d:
                lp_i = p_d.index("(")
                attr_dims_d = tuple(
                    "".join(dp).strip() for dp in _split_top_commas(p_d[lp_i + 1 : -1]) if dp
                )
        return type_str_d, clen_d, clen_expr_d, attrs_d, attr_dims_d, _split_top_commas(rhs_d)

    def _flush_nested_proc() -> None:
        nonlocal nested_proc
        if nested_proc is not None and cur_proc is not None:
            cur_param_attrs.setdefault(nested_proc, [])
            if "EXTERNAL" not in cur_param_attrs[nested_proc]:
                cur_param_attrs[nested_proc].append("EXTERNAL")
            if nested_is_func:
                eff_nres = nested_res_name or nested_proc
                nret = nested_ret_type
                if eff_nres in nested_param_types and (not nret or "(" not in nret):
                    nret = nested_param_types[eff_nres]
                if nret:
                    cur_param_types[nested_proc] = nret
            nested_proc = None

    def _flush_proc() -> None:
        nonlocal cur_proc
        _flush_nested_proc()
        if cur_proc is not None:
            eff_res = cur_res_name or cur_proc
            ret_t = cur_ret_type
            ret_l = cur_ret_len
            ret_l_expr = cur_ret_len_expr
            if cur_is_func and eff_res in cur_param_types:
                if not ret_t or "(" not in ret_t:
                    ret_t = cur_param_types[eff_res]
                    ret_l = cur_param_lengths.get(eff_res, ret_l)
                    ret_l_expr = cur_param_len_exprs.get(eff_res, ret_l_expr)
            res_dims = cur_param_dims.get(eff_res, ()) if cur_is_func else ()
            out[cur_proc] = {
                "is_bind_c": cur_is_bind_c,
                "bind_c_name": cur_bind_c_name,
                "is_module_procedure": cur_is_mod_proc,
                "result_name": cur_res_name,
                "return_type": ret_t,
                "return_length": ret_l,
                "result_char_len_expr": ret_l_expr,
                "param_names": tuple(cur_param_names),
                "param_types": cur_param_types,
                "param_lengths": cur_param_lengths,
                "param_attrs": {k: tuple(v) for k, v in cur_param_attrs.items()},
                "param_dims": cur_param_dims,
                "result_dims": res_dims,
                "result_attrs": tuple(cur_param_attrs.get(eff_res, ())) if cur_is_func else (),
                "is_elemental": cur_is_elem,
                "uses": tuple(cur_uses),
            }
            cur_proc = None

    _QUALIFIERS = frozenset({"PURE", "IMPURE", "ELEMENTAL", "RECURSIVE", "NON_RECURSIVE", "MODULE"})
    for st in stmts:
        if not st:
            continue
        u0 = st[0].upper()
        u01 = (u0 + (st[1].upper() if len(st) > 1 else ""))
        if u0 in ("INTERFACE", "ABSTRACT"):
            depth += 1
            continue
        if u0 == "ENDINTERFACE" or u01 == "ENDINTERFACE" or (depth == 1 and cur_proc is None and u0 == "END"):
            _flush_proc()
            depth -= 1
            if depth <= 0:
                break
            continue
        if depth == 2:
            if nested_proc is None:
                pd = 0
                kind_idx = -1
                is_fn = False
                for idx, tok in enumerate(st):
                    if tok == "(":
                        pd += 1
                    elif tok == ")":
                        pd = max(0, pd - 1)
                    elif pd == 0 and tok.upper() in ("FUNCTION", "SUBROUTINE"):
                        kind_idx = idx
                        is_fn = tok.upper() == "FUNCTION"
                        break
                if kind_idx == -1 or kind_idx + 1 >= len(st):
                    continue
                nested_proc = st[kind_idx + 1].strip().lower()
                nested_is_func = is_fn
                prefix_toks = [t for t in st[:kind_idx] if t.upper() not in _QUALIFIERS]
                nested_ret_type, _, _ = _normalize_iface_type_tokens(prefix_toks) if is_fn else ("", 0, "")
                _nbc, _nbcn, nested_res_name = _parse_bind_c_suffix(st[kind_idx + 2 :], nested_proc)
                nested_param_types = {}
                continue
            if u0 in ("END", "ENDFUNCTION", "ENDSUBROUTINE"):
                _flush_nested_proc()
                continue
            if u0 in ("USE", "IMPORT", "IMPLICIT"):
                continue
            ntype_str, _nclen, _nclen_expr, _nattrs, _ndims, nrhs_items = _parse_decl_stmt(st)
            if ntype_str:
                for nitem in nrhs_items:
                    if not nitem:
                        continue
                    nvname = nitem[0].strip().lower()
                    if nvname and (nvname[0].isalpha() or nvname[0] == "_"):
                        nested_param_types[nvname] = ntype_str
            continue
        if depth != 1:
            continue
        if cur_proc is None:
            # Find FUNCTION or SUBROUTINE keyword at top level
            pd = 0
            kind_idx = -1
            is_fn = False
            for idx, tok in enumerate(st):
                if tok == "(":
                    pd += 1
                elif tok == ")":
                    pd = max(0, pd - 1)
                elif pd == 0 and tok.upper() in ("FUNCTION", "SUBROUTINE"):
                    kind_idx = idx
                    is_fn = tok.upper() == "FUNCTION"
                    break
            if kind_idx == -1 or kind_idx + 1 >= len(st):
                continue
            pname = st[kind_idx + 1].strip().lower()
            cur_is_mod_proc = any(t.upper() == "MODULE" for t in st[:kind_idx])
            cur_is_elem = any(t.upper() == "ELEMENTAL" for t in st[:kind_idx])
            prefix_toks = [t for t in st[:kind_idx] if t.upper() not in _QUALIFIERS]
            ret_t, ret_l, ret_l_expr = _normalize_iface_type_tokens(prefix_toks) if is_fn else ("", 0, "")
            after_name = st[kind_idx + 2 :]
            hdr_pnames: list[str] = []
            if after_name and after_name[0] == "(":
                p_close = -1
                pd_h = 0
                for h_i, h_t in enumerate(after_name):
                    if h_t == "(":
                        pd_h += 1
                    elif h_t == ")":
                        pd_h -= 1
                        if pd_h == 0:
                            p_close = h_i
                            break
                if p_close > 1:
                    for part_h in _split_top_commas(after_name[1:p_close]):
                        if part_h:
                            pn_h = part_h[0].strip().lower()
                            if pn_h and (pn_h[0].isalpha() or pn_h[0] == "_"):
                                hdr_pnames.append(pn_h)
            is_bc, bc_name, res_name = _parse_bind_c_suffix(after_name, pname)
            cur_proc = pname
            cur_is_func = is_fn
            cur_res_name = res_name
            cur_ret_type = ret_t
            cur_ret_len = ret_l
            cur_ret_len_expr = ret_l_expr
            cur_param_names = hdr_pnames
            cur_param_types = {}
            cur_param_lengths = {}
            cur_param_len_exprs = {}
            cur_param_attrs = {}
            cur_param_dims = {}
            cur_is_bind_c = is_bc
            cur_bind_c_name = bc_name
            cur_uses = []
            continue
        # Inside cur_proc
        if u0 in ("END", "ENDFUNCTION", "ENDSUBROUTINE"):
            _flush_proc()
            continue
        if u0 == "USE":
            parsed_use = _parse_iface_use_stmt(st)
            if parsed_use is not None:
                cur_uses.append(parsed_use)
            continue
        if u0 in ("IMPORT", "IMPLICIT", "INTERFACE"):
            if u0 == "INTERFACE":
                depth += 1
            continue
        type_str, clen, clen_expr, attrs, attr_dims, rhs_items = _parse_decl_stmt(st)
        for item in rhs_items:
            if not item:
                continue
            vname = item[0].strip().lower()
            if not vname or not (vname[0].isalpha() or vname[0] == "_"):
                continue
            if len(item) >= 4 and item[1] == "(" and item[-1] == ")":
                dim_parts = _split_top_commas(item[2:-1])
                dims_t = tuple("".join(dp).strip() for dp in dim_parts if dp)
                if dims_t:
                    cur_param_dims[vname] = dims_t
            elif attr_dims:
                cur_param_dims[vname] = attr_dims
            if type_str:
                cur_param_types[vname] = type_str
            if clen != 0:
                cur_param_lengths[vname] = clen
            if clen_expr:
                cur_param_len_exprs[vname] = clen_expr
            if attrs:
                existing = cur_param_attrs.setdefault(vname, [])
                for a in attrs:
                    if a not in existing:
                        existing.append(a)
    _flush_proc()
    return out


def normalize_complex_star_kind(
    var_type: str,
    kind_val: int,
    ks_tok: str,
    ks_fld: object,
) -> tuple[int, str]:
    """Convert total-byte COMPLEX*8/16/32 star specifier to Fortran component kind 4/8/16."""
    if var_type != "COMPLEX":
        return kind_val, ks_tok
    is_star = (
        not isinstance(ks_fld, SourceTypeSelectorSyntax)
        or ks_fld.selector is SourceTypeSelectorKind.STAR_LENGTH
        or any(sl.token.spelling.strip() == "*" for sl in ks_fld.source_slices)
    )
    if not is_star:
        return kind_val, ks_tok
    if kind_val in (8, 16, 32):
        kind_val //= 2
    if ks_tok.isdigit() and int(ks_tok) in (8, 16, 32):
        ks_tok = str(int(ks_tok) // 2)
    return kind_val, ks_tok


def _walk_body_children(item: object, out: list[tuple[SourceUnitBodyPhase, NodeID]]) -> None:
    if isinstance(item, SourceUnitBodySyntax):
        for body_item in item.source_order:
            child = body_item.child
            if isinstance(child, SourceChild):
                out.append((body_item.phase, child.node_id))
            elif isinstance(child, SourceChoice):
                for alt in child.alternatives:
                    for sub in alt.items:
                        _walk_body_children((body_item.phase, sub), out)
    elif isinstance(item, tuple) and len(item) == 2:
        phase, sub = item
        if isinstance(sub, SourceChild):
            out.append((phase, sub.node_id))
        elif isinstance(sub, SourceChoice):
            for alt in sub.alternatives:
                for nested in alt.items:
                    _walk_body_children((phase, nested), out)


def iter_unit_body_nodes(
    builder: SemanticBuilder,
    unit_node: SourceNode,
) -> list[tuple[SourceUnitBodyPhase, NodeID]]:
    """Return flattened (phase, child NodeID) pairs in unit body source order."""
    out: list[tuple[SourceUnitBodyPhase, NodeID]] = []
    body = source_single_field(unit_node, "unit_body")
    if isinstance(body, SourceUnitBodySyntax):
        _walk_body_children(body, out)
        return out
    for field_name in ("specification", "execution", "contained_units"):
        phase = (
            SourceUnitBodyPhase.SPECIFICATION
            if field_name == "specification"
            else SourceUnitBodyPhase.EXECUTION
            if field_name == "execution"
            else SourceUnitBodyPhase.CONTAINED_UNIT
        )
        fld_val = source_single_field(unit_node, field_name)
        _walk_body_children((phase, fld_val), out)
    return out


def _compute_compilation_id(
    programs: Sequence[SourceProgram],
    ctx: PassContext,
) -> CompilationID:
    digest_h = hashlib.sha256()
    for prog in programs:
        digest_h.update(repr(prog.source_id.key).encode("utf-8"))
        for sf in prog.files:
            digest_h.update(repr(sf.file_id.key).encode("utf-8"))
    source_digest = digest_h.hexdigest()[:16]
    abi_axis = (ctx.int_width, ctx.real_width, ctx.name_suffix, ctx.fortran_compiler)
    ext_key = (len(programs),)
    sem_h = hashlib.sha256(f"{source_digest}:{abi_axis}:{ext_key}".encode("utf-8"))
    return CompilationID(
        source_digest=source_digest,
        abi_axis_key=abi_axis,
        external_domain_key=ext_key,
        semantic_digest=sem_h.hexdigest()[:16],
    )


def _collect_block_scopes(
    builder: SemanticBuilder,
    file_id: FileID,
    enclosing_scope: ScopeID,
    item: object,
) -> None:
    """Recursively register BlockConstruct lexical scopes inside execution bodies."""
    if isinstance(item, SourceChild):
        nid = item.node_id
        if not builder.has_source_node(nid):
            return
        node = builder.source_node(nid)
        tag = node.node_id.structural_path[1] if len(node.node_id.structural_path) > 1 else ""
        if tag == "BlockConstruct":
            blk_scope = ScopeID(
                file_id=file_id,
                parent=enclosing_scope,
                kind=ScopeKind.BLOCK,
                owner_node=nid,
            )
            builder.add_scope(blk_scope)
            cname = source_scalar_str(node, "name", "").strip().lower()
            rec = CollectedBlockRecord(
                block_node_id=nid,
                block_scope=blk_scope,
                parent_scope=enclosing_scope,
                construct_name=cname,
                guard=builder.node_guard(nid),
            )
            builder.add_block(rec)
            builder.associate_node_record(nid, blk_scope)
            ub_items = source_field(node, "unit_body")
            b_items = ub_items if ub_items else source_field(node, "body")
            for b_item in b_items:
                _collect_block_scopes(builder, file_id, blk_scope, b_item)
            return
        for fld in node.fields:
            for sub in fld.items:
                _collect_block_scopes(builder, file_id, enclosing_scope, sub)
        return
    if isinstance(item, SourceChoice):
        for alt in item.alternatives:
            for sub in alt.items:
                _collect_block_scopes(builder, file_id, enclosing_scope, sub)
        return
    if isinstance(item, SourceFieldValueChoice):
        for val_alt in item.alternatives:
            _collect_block_scopes(builder, file_id, enclosing_scope, val_alt.value)
        return
    if isinstance(item, SourceUnitBodySyntax):
        for body_item in item.source_order:
            _collect_block_scopes(builder, file_id, enclosing_scope, body_item.child)
        return
    if isinstance(item, SourceSequenceValue):
        for sub in item.items:
            _collect_block_scopes(builder, file_id, enclosing_scope, sub)
        return
    if isinstance(item, SourceMappingValue):
        for entry in item.entries:
            _collect_block_scopes(builder, file_id, enclosing_scope, entry.value)
        return


def _collect_unit_node(
    builder: SemanticBuilder,
    prog_idx: int,
    file_id: FileID,
    node: SourceNode,
    dc: DiagnosticCollector,
    *,
    parent_scope: ScopeID | None = None,
    is_module_procedure: bool = False,
    is_internal_procedure: bool = False,
    enclosing_module_name: str = "",
) -> CollectedUnitRecord | None:
    unit_tag = node.node_id.structural_path[1] if len(node.node_id.structural_path) > 1 else ""
    if unit_tag not in ("Program", "Subroutine", "Function", "Module", "Submodule", "BlockData"):
        err = builder.mark_unsupported(
            CellKey(node.node_id, "R5", "unit_kind"),
            "R5",
            f"{unit_tag or 'non-program'} unit is not supported",
            node.node_id,
        ).error
        dc.error("E_UNSUP", str(err))
        return None

    default_name = f"_f2c_blockdata_{prog_idx}" if unit_tag == "BlockData" else "main"
    raw_unit_name = source_scalar_str(node, "name", default_name).strip() or default_name
    unit_name = raw_unit_name.lower()
    scope_kind = (
        ScopeKind.PROGRAM
        if unit_tag == "Program"
        else ScopeKind.BLOCK_DATA
        if unit_tag == "BlockData"
        else ScopeKind.MODULE
        if unit_tag == "Module"
        else ScopeKind.SUBMODULE
        if unit_tag == "Submodule"
        else ScopeKind.PROCEDURE
    )
    scope_id = ScopeID(
        file_id=file_id,
        parent=parent_scope,
        kind=scope_kind,
        owner_node=node.node_id,
    )
    builder.add_scope(scope_id)

    ancestor_mod = ""
    parent_sub = ""
    if unit_tag == "Submodule":
        ancestor_mod = source_scalar_str(node, "ancestor_module", "").strip().lower()
        parent_sub = source_scalar_str(node, "parent_submodule", "").strip().lower()

    proc_eid: EntityID | None = None
    dummy_names: list[str] = []
    dummy_node_ids: list[NodeID] = []
    raw_res = ""
    has_explicit_res = False
    res_name = ""
    pr_type = ""
    pr_kind = 0
    pr_kind_name = ""
    pr_kind_node: NodeID | None = None
    pr_len = 0
    pr_len_node: NodeID | None = None
    pr_len_assumed = False
    is_pure = False
    is_recursive = False
    alt_return_count = 0

    is_bind_c = False
    bind_c_name = ""
    bind_c_name_expr_node: NodeID | None = None
    is_elemental = False

    entry_records: list[CollectedEntryRecord] = []

    if unit_tag in ("Subroutine", "Function"):
        decl_scope = parent_scope if parent_scope is not None else scope_id
        proc_eid = EntityID(
            kind=EntityKind.PROCEDURE,
            scope=decl_scope,
            declaration_node=node.node_id,
            item_position=0,
        )
        builder.set_entity_name(proc_eid, raw_unit_name)
        is_bind_c = source_scalar_bool(node, "is_bind_c", False)
        bind_c_name = source_scalar_str(node, "bind_c_name").strip()
        bind_expr_f = source_single_field(node, "bind_c_name_expr")
        if isinstance(bind_expr_f, SourceChild):
            bind_c_name_expr_node = bind_expr_f.node_id
        if not is_bind_c:
            tok_bc, tok_bc_name = extract_unit_bind_c_from_source(
                builder, node, builder.node_guard(node.node_id), raw_unit_name
            )
            if tok_bc:
                is_bind_c = True
                bind_c_name = tok_bc_name
        is_elemental = source_scalar_bool(node, "is_elemental", False)
        entry_nodes: list[tuple[SourceNode, int]] = []
        for entry_item in source_field(node, "entries"):
            if isinstance(entry_item, SourceChild) and builder.has_source_node(entry_item.node_id):
                enode = builder.source_node(entry_item.node_id)
                entry_nodes.append((enode, source_scalar_int(enode, "body_pos", -1)))
        if not entry_nodes:
            stmts_before = 0
            for b_phase, b_cid in iter_unit_body_nodes(builder, node):
                bnode = builder.source_node(b_cid)
                if (b_phase is SourceUnitBodyPhase.CONTAINED_UNIT
                        and bnode.syntax_class.value == "Subroutine"
                        and source_scalar_bool(bnode, "is_entry", False)):
                    entry_nodes.append((bnode, stmts_before))
                elif b_phase is SourceUnitBodyPhase.EXECUTION:
                    stmts_before += 1
        for e_idx, (enode, e_body_pos) in enumerate(entry_nodes):
            raw_ename = source_scalar_str(enode, "name").strip()
            ename = raw_ename.lower()
            if not ename:
                continue
            entry_eid = EntityID(
                kind=EntityKind.PROCEDURE,
                scope=decl_scope,
                declaration_node=enode.node_id,
                item_position=e_idx + 1,
            )
            builder.set_entity_name(entry_eid, raw_ename)
            e_dummies, _ = source_dummy_arguments(enode)
            e_alt_ret = sum(ia for _, _, ia in e_dummies)
            e_dnames = tuple(rd.lower() for _, rd, ia in e_dummies if not ia)
            e_dnids = tuple(dn for dn, _, ia in e_dummies if not ia)
            e_res_raw = source_scalar_str(enode, "result_name").strip().lower()
            e_res_name = e_res_raw or (ename if unit_tag == "Function" else "")
            entry_records.append(
                CollectedEntryRecord(
                    name=ename,
                    proc_entity_id=entry_eid,
                    node_id=enode.node_id,
                    body_pos=e_body_pos,
                    dummy_names=e_dnames,
                    dummy_node_ids=e_dnids,
                    alt_return_count=e_alt_ret,
                    result_name=e_res_name,
                    guard=builder.node_guard(enode.node_id),
                )
            )
        dummies, has_guarded_dummy = source_dummy_arguments(node)
        alt_return_count = sum(is_alt for _, _, is_alt in dummies)
        if alt_return_count and unit_tag == "Function":
            err = builder.mark_conflict(
                CellKey(node.node_id, "R4", "alt_return"),
                "alternate return dummy is not permitted in a FUNCTION",
                node_id=node.node_id,
            ).error
            dc.error("E_CONFLICT", str(err))
            return None
        if has_guarded_dummy:
            err = builder.mark_unsupported(
                CellKey(node.node_id, "R5", "guarded_dummy"),
                "R5",
                f"guarded dummy parameter list in '{raw_unit_name}' is not supported yet",
                node.node_id,
            ).error
            dc.error("E_UNSUP", str(err))
            return None
        seen_dummies: set[str] = set()
        dup_dummy = False
        for d_nid, raw_d, is_alt in dummies:
            if is_alt:
                continue
            low_d = raw_d.lower()
            if low_d in seen_dummies:
                cerr = builder.mark_conflict(
                    CellKey(d_nid, "R4", "dummy"),
                    f"duplicate dummy argument '{raw_d}' in '{raw_unit_name}'",
                    subject=proc_eid,
                    node_id=d_nid,
                ).error
                dc.error("E_CONFLICT", str(cerr))
                dup_dummy = True
            seen_dummies.add(low_d)
            dummy_names.append(low_d)
            dummy_node_ids.append(d_nid)
        if dup_dummy:
            return None
        is_pure = source_scalar_bool(node, "is_pure", False)
        is_recursive = source_scalar_bool(node, "is_recursive", False)
        if unit_tag == "Function":
            raw_res = source_scalar_str(node, "result_name").strip()
            has_explicit_res = bool(raw_res)
            res_name = raw_res.lower() if has_explicit_res else unit_name
            if has_explicit_res and res_name == unit_name:
                cerr = builder.mark_conflict(
                    CellKey(node.node_id, "R4", "result"),
                    f"FUNCTION '{raw_unit_name}' RESULT('{raw_res}') cannot match function name",
                    subject=proc_eid,
                    node_id=node.node_id,
                ).error
                dc.error("E_CONFLICT", str(cerr))
                return None
            from alforce.hir.semantic_builder import normalize_derived_type_spelling
            pr_type = normalize_derived_type_spelling(source_scalar_str(node, "return_type").strip().upper())
            if pr_type == "DOUBLE PRECISION":
                hdr_stmts = _collect_logical_statements_for_origin(
                    builder, file_id, builder.node_guard(node.node_id), node.origin.source_span.start_line
                )
                if hdr_stmts:
                    hdr_u = [t.upper() for t in hdr_stmts[0]]
                    fn_pos = hdr_u.index("FUNCTION") if "FUNCTION" in hdr_u else len(hdr_u)
                    if "DOUBLE" in hdr_u[:fn_pos] and "COMPLEX" in hdr_u[:fn_pos]:
                        pr_type = "DOUBLE COMPLEX"
            if re.fullmatch(r"CHARACTER\s*\*\s*\(\s*\*\s*\)", pr_type):
                pr_type = "CHARACTER"
                pr_len_assumed = True
            pr_kind = source_scalar_int(node, "return_kind", 0)
            rks = source_single_field(node, "return_kind_selector")
            if isinstance(rks, SourceTypeSelectorSyntax):
                if isinstance(rks.expression, SourceChild):
                    pr_kind_node = rks.expression.node_id
                elif isinstance(rks.expression, SourceToken):
                    tok_s = rks.expression.spelling.strip()
                    if tok_s.isdigit():
                        pr_kind = int(tok_s)
                    elif tok_s:
                        pr_kind_name = tok_s.lower()
                pr_kind, _ = normalize_complex_star_kind(pr_type, pr_kind, "", rks)
            rls = source_single_field(node, "return_length_selector")
            if isinstance(rls, SourceTypeSelectorSyntax):
                ls_expr = rls.expression
                first = (
                    ls_expr.items[0]
                    if isinstance(ls_expr, SourceSequenceValue) and ls_expr.items
                    else ls_expr
                )
                if isinstance(first, SourceChild):
                    pr_len_node = first.node_id
                elif isinstance(first, SourceToken) and first.spelling.strip().isdigit():
                    pr_len = int(first.spelling.strip())
                elif isinstance(first, SourceToken) and first.spelling.strip() == "*":
                    pr_len_assumed = True
                elif isinstance(first, NoSourceValue):
                    pr_len_assumed = any(
                        sl.token.spelling.strip() == "*"
                        for sl in rls.source_slices
                    )

    rec = CollectedUnitRecord(
        program_index=prog_idx,
        file_id=file_id,
        unit_node_id=node.node_id,
        unit_scope=scope_id,
        name=unit_name,
        unit_kind=unit_tag,
        proc_entity_id=proc_eid,
        dummy_names=tuple(dummy_names),
        dummy_node_ids=tuple(dummy_node_ids),
        result_name=res_name,
        has_explicit_result_clause=has_explicit_res,
        prefix_return_type=pr_type,
        prefix_return_kind=pr_kind,
        prefix_return_kind_name=pr_kind_name,
        prefix_return_kind_node=pr_kind_node,
        prefix_return_len=pr_len,
        prefix_return_len_node=pr_len_node,
        prefix_return_len_is_assumed=pr_len_assumed,
        is_pure=is_pure,
        is_recursive=is_recursive,
        alt_return_count=alt_return_count,
        is_bind_c=is_bind_c,
        bind_c_name=bind_c_name,
        bind_c_name_expr_node=bind_c_name_expr_node,
        is_elemental=is_elemental,
        entries=tuple(entry_records),
        parent_scope=parent_scope,
        enclosing_module_name=enclosing_module_name,
        ancestor_module_name=ancestor_mod,
        parent_submodule_name=parent_sub,
        is_module_procedure=is_module_procedure,
        is_internal_procedure=is_internal_procedure,
    )
    builder.add_unit(rec)
    if proc_eid is not None:
        builder.associate_node_record(node.node_id, proc_eid)

    body_val = source_single_field(node, "unit_body")
    if isinstance(body_val, SourceUnitBodySyntax):
        for body_item in body_val.source_order:
            if body_item.phase is SourceUnitBodyPhase.EXECUTION:
                _collect_block_scopes(builder, file_id, scope_id, body_item.child)

    child_is_mod_proc = unit_tag in ("Module", "Submodule")
    child_mod_name = (
        unit_name if unit_tag == "Module"
        else ancestor_mod if unit_tag == "Submodule"
        else ""
    )
    for phase, child_id in iter_unit_body_nodes(builder, node):
        child_node = builder.source_node(child_id)
        if phase is SourceUnitBodyPhase.CONTAINED_UNIT or (
            phase is SourceUnitBodyPhase.GUARDED and child_node.kind is SourceNodeKind.PROGRAM_UNIT
        ):
            if (child_node.syntax_class.value == "Subroutine"
                    and source_scalar_bool(child_node, "is_entry", False)):
                continue
            if is_internal_procedure:
                err = builder.mark_conflict(
                    CellKey(child_id, "R3", "nested_contains"),
                    f"internal procedure '{raw_unit_name}' cannot contain nested CONTAINS procedures",
                    node_id=child_id,
                ).error
                dc.error("E_CONFLICT", str(err))
                continue
            _collect_unit_node(
                builder,
                prog_idx,
                file_id,
                child_node,
                dc,
                parent_scope=scope_id,
                is_module_procedure=child_is_mod_proc,
                is_internal_procedure=not child_is_mod_proc,
                enclosing_module_name=child_mod_name,
            )
    return rec


class ScopeCollectPass(Pass):
    """Build compilation GuardArena, initialize SemanticBuilder, and collect unit/block scopes."""

    name = "scope-collect"
    description = "Merge source guard domains and collect program/module/procedure/block scopes"
    input_type = dict
    output_type = dict
    requires = {
        "source_programs",
        "source_file_paths",
        "source_validated",
        "external_module_file_ids",
        "source_file_flag_ids",
    }
    produces = {"guard_domain", "semantic_builder", "scopes_collected", "mixed_build"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        programs: list[SourceProgram] = list(ctx.source_programs or [])
        if not programs:
            dc.error("E060", "scope-collect requires at least one decoded SourceProgram")
            return PassResult.failure(dc, partial_output=input_data)

        guard_domain, guard_map = merge_source_guard_domains(programs)
        ctx.guard_domain = guard_domain

        compilation_id = _compute_compilation_id(programs, ctx)
        builder = SemanticBuilder(
            compilation_id=compilation_id,
            guard_domain=guard_domain,
            int_width=int(ctx.int_width),
            real_width=int(ctx.real_width),
        )
        builder.set_external_file_ids(getattr(ctx, "external_module_file_ids", frozenset()))
        builder.register_source_programs(
            programs,
            guard_map,
            file_paths=ctx.source_file_paths,
        )
        file_flag_ids = getattr(ctx, "source_file_flag_ids", None) or {}
        fopts: dict[FileID, FileCompileOptions] = {}
        for fid, sp in builder.file_paths():
            fid_key = file_flag_ids.get(fid, "")
            ff = flags_for_file(ctx, fid_key, sp)
            fopts[fid] = FileCompileOptions(
                int_width=int(ff.int_width),
                real_width=int(ff.real_width),
                fno_automatic=bool(ff.fno_automatic),
                finit_local_zero=bool(ff.finit_local_zero),
                module_dir=ff.module_dir or "",
                compiler=ff.compiler or ctx.fortran_compiler,
                include_dirs=tuple(ff.include_dirs),
                defines=tuple(ff.defines),
                source_format=(
                    SourceFormatHint.AUTO
                    if ff.fixed_format is None
                    else (
                        SourceFormatHint.FIXED if ff.fixed_format
                        else SourceFormatHint.FREE
                    )
                ),
            )
        builder.set_file_compile_options(fopts)
        ctx.semantic_builder = builder
        arena = builder.guard_arena()
        seen_modules: dict[str, list[CollectedUnitRecord]] = {}

        def _iter_root_children(item: object) -> list[SourceChild]:
            if isinstance(item, SourceChild):
                return [item]
            if isinstance(item, SourceChoice):
                out_c: list[SourceChild] = []
                for alt in item.alternatives:
                    for sub in alt.items:
                        out_c.extend(_iter_root_children(sub))
                return out_c
            if isinstance(item, SourceSequenceValue):
                out_s: list[SourceChild] = []
                for sub_seq in item.items:
                    out_s.extend(_iter_root_children(sub_seq))
                return out_s
            return []

        for prog_idx, prog in enumerate(programs):
            for sf in prog.files:
                for raw_root_item in sf.root_items:
                    root_children = _iter_root_children(raw_root_item)
                    if not root_children and not isinstance(raw_root_item, SourceChoice):
                        dc.error("E_UNSUP", "[R3] branched top-level program unit is out of scope")
                        continue
                    for root_child in root_children:
                        node = builder.source_node(root_child.node_id)
                        if node.kind is not SourceNodeKind.PROGRAM_UNIT:
                            err = builder.mark_unsupported(
                                CellKey(node.node_id, "R5", "unit"),
                                "R5",
                                f"unsupported root node kind {node.kind.value}",
                                node.node_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        rec = _collect_unit_node(builder, prog_idx, node.origin.file_id, node, dc)
                        if rec is not None and rec.unit_kind == "Module":
                            g_new = builder.node_guard(rec.unit_node_id)
                            for prev in seen_modules.get(rec.name, ()):
                                prev_dir = builder.file_compile_options(prev.unit_scope.file_id).module_dir
                                curr_dir = builder.file_compile_options(rec.unit_scope.file_id).module_dir
                                if prev_dir and curr_dir and prev_dir != curr_dir:
                                    continue
                                g_prev = builder.node_guard(prev.unit_node_id)
                                if arena.satisfiable(arena.and_(g_prev, g_new)) is not Proof.NO:
                                    cerr = builder.mark_conflict(
                                        CellKey(rec.unit_node_id, "R3", "dup_module"),
                                        f"duplicate MODULE '{rec.name}' under overlapping guards",
                                        node_id=rec.unit_node_id,
                                    ).error
                                    dc.error("E_CONFLICT", str(cerr))
                            seen_modules.setdefault(rec.name, []).append(rec)

        all_units = builder.units()
        seen_im_records: set[tuple[GuardID, ScopeID]] = set()
        for prog_idx, prog in enumerate(programs):
            if (not prog.files
                    or (not prog.guard_domain.atoms and not prog.guard_domain.unknowns)):
                continue
            env = next(
                (
                    ev.payload
                    for ev in prog.files[0].events
                    if isinstance(ev.payload, SourceMacroEnvironmentEvent)
                ),
                None,
            )
            if env is not None and env.candidate_universe_complete:
                continue
            cached_macro_diags = getattr(prog, "_macro_candidate_diagnostics", None)
            if cached_macro_diags is not None:
                macro_diags = cached_macro_diags
            else:
                macro_diags = canonical_normalized_dag(
                    SourceEventBundle(
                        prog.source_id,
                        prog.files,
                        prog.macro_epochs,
                        prog.diagnostics,
                        prog.guard_domain,
                    ),
                    prog.normalization,
                ).diagnostics
            if not macro_diags:
                continue
            prog_file_ids = {sf.file_id for sf in prog.files}
            for diag in macro_diags:
                if diag.code != "SOURCE_MACRO_CANDIDATE_INPUT_MISSING":
                    continue
                remapped_g = builder.remap_guard(diag.guard, prog_idx)
                if (remapped_g == arena.true()
                        or arena.satisfiable(remapped_g) is Proof.NO
                        or arena.satisfiable(arena.not_(remapped_g)) is not Proof.YES):
                    continue
                diag_file_id = diag.origin.file_id
                diag_line = diag.origin.source_span.start_line
                same_file_candidates: list[tuple[int, CollectedUnitRecord]] = []
                for u in all_units:
                    if u.unit_scope.file_id != diag_file_id:
                        continue
                    ug = builder.node_guard(u.unit_node_id)
                    if arena.satisfiable(arena.and_(ug, remapped_g)) is Proof.NO:
                        continue
                    u_line = builder.source_node(u.unit_node_id).origin.source_span.start_line
                    if u_line <= diag_line:
                        same_file_candidates.append((u_line, u))
                if same_file_candidates:
                    max_line = max(ln for ln, _ in same_file_candidates)
                    matched_units = [u for ln, u in same_file_candidates if ln == max_line]
                else:
                    matched_units = [
                        u for u in all_units
                        if u.unit_scope.file_id in prog_file_ids
                        and arena.satisfiable(arena.and_(builder.node_guard(u.unit_node_id), remapped_g)) is not Proof.NO
                    ]
                for u in matched_units:
                    rec_key = (remapped_g, u.unit_scope)
                    if rec_key in seen_im_records:
                        continue
                    seen_im_records.add(rec_key)
                    builder.add_invalid_subdomain(
                        InvalidSubdomainRecord(
                            guard=remapped_g,
                            node_id=u.unit_node_id,
                            scope_id=u.unit_scope,
                            status=ConfigDomainStatus.INPUT_MISSING,
                            reason=f"guarded external macro '{diag.macro_name}' has missing candidate input",
                            candidate_entities=(),
                        )
                    )

        if ctx.session_has_program_override is not None:
            ctx.mixed_build = not ctx.session_has_program_override
        else:
            ctx.mixed_build = not any(u.unit_kind == "Program" for u in builder.units())
        ctx.scopes_collected = builder.issue_stage_token("scope-collect", self.name)
        if dc.has_errors:
            return PassResult.failure(
                dc, partial_output=input_data, published_outputs=self.produces
            )
        return PassResult.success(input_data, diagnostics=dc)
