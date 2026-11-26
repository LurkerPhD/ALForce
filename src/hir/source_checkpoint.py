"""Closed source checkpoint codec with scoped canonical record references."""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from enum import Enum
import operator
from types import UnionType
from typing import Any, Union, get_args, get_origin, get_type_hints

from src.hir import semantic_values as identities
from src.hir import source_model as source
from src.hir.source_epochs import SourceMacroEnvironmentIndex


_RECORD_NAMES = (
    "SourceProgram SourceFile SourceNode SourceField SourceChild SourceChoice SourceAlternative "
    "SourceToken SourceTokenSlice SourceNameSyntax SourceLiteralKindSyntax SourceTypeSelectorSyntax SourceTypeSelectorSiteSyntax "
    "SourceTypeParameterSyntax SourceTypeParameterKeywordSyntax SourceTypeParameterMarkerSyntax "
    "SourceTypeSelectorKind "
    "NoSourceDiagnostic SourceSyntaxDiagnostic SourceScalarValue SourceSequenceValue "
    "SourceMappingEntry SourceMappingValue NoSourceValue SourceActual SourceDummyArgument "
    "SourceGuardedOrdinalTerm SourceGuardedOrdinal SourceFieldValueAlternative SourceFieldValueChoice "
    "NoActualKeyword ActualKeywordToken ExpressionActual PercentValueActual GuardedExpressionActual SourceUnitBodyAlternativePhase "
    "SourceUnitBodyItem SourceUnitBodySyntax SourceEvent SourceEventDiagnostic SourceTextEvent "
    "SourceConditionalArmEvent SourceConditionalEndEvent SourceMacroDefineEvent SourceMacroUndefEvent "
    "SourceMacroEnvironmentEvent SourceIncludeEvent MacroEpochSnapshot GuardDomainSnapshot GuardAtomRecord "
    "GuardGroupRecord GuardedMacroSlot GuardedMacroBinding SourceMacroDefinitionValue "
    "ExternalMacroDefinitionValue ExternalMacroUndefinedValue UndefinedMacroValue UnknownMacroValue "
    "ExternalMacroCandidate ExternalMacroCandidateSet MacroCandidateID MacroCandidateSetID ArmID "
    "MacroExpansionArmID MacroEpochID MacroEpochAnchor SourceMacroInvocation SourceMacroInvocationRoot "
    "SourceEventBundle SourceTokenDAG SourceMacroCandidateDiagnostic SourceExpansionEntry "
    "SourceNormalizationConfig"
).split()
_RECORDS = {name: getattr(source, name) for name in _RECORD_NAMES}
_RECORDS.update({name: getattr(identities, name) for name in (
    "SourceID", "FileID", "OriginID", "SourceSpan", "ExpansionID", "GuardID", "NodeID")})
_SHARED = frozenset((
    "FileID OriginID SourceSpan ExpansionID MacroEpochID MacroEpochAnchor SourceToken "
    "GuardedMacroSlot GuardedMacroBinding SourceMacroDefinitionValue ExternalMacroDefinitionValue "
    "ExternalMacroUndefinedValue UndefinedMacroValue UnknownMacroValue GuardDomainSnapshot"
).split())
_ROOTS = (source.SourceFile, source.SourceEventBundle, source.SourceTokenDAG, source.SourceProgram)

_RECORD_TYPES: frozenset[type] = frozenset(
    cls for cls in _RECORDS.values() if isinstance(cls, type) and is_dataclass(cls)
)
_RECORD_FIELDS_MAP: dict[type, tuple[str, ...]] = {
    cls: tuple(f.name for f in fields(cls)) for cls in _RECORD_TYPES
}
_RECORD_FIELD_SET_MAP: dict[type, frozenset[str]] = {
    cls: frozenset(names) for cls, names in _RECORD_FIELDS_MAP.items()
}
_SHARED_TYPE_SET: frozenset[type] = frozenset(_RECORDS[name] for name in _SHARED)
_EPOCH_OVERRIDE_TYPES = (source.SourceFile, source.SourceTokenDAG)
_PRIMITIVE_TYPES = (str, int, float, bool)
_SOURCE_REF_KEYS = frozenset(("record", "source", "kind", "index"))
_COMPACT_SOURCE_REF_KEYS = frozenset(("record", "kind", "index"))
_EPOCH_REF_KEYS = frozenset(("record", "source"))
_COMPACT_EPOCH_REF_KEYS = frozenset(("record",))
_ENUM_KEYS = frozenset(("record", "value"))
_META_KEYS = frozenset(("version", "source", "epochs", "records"))
_SPAN_KEYS = frozenset(("record", "start_line", "start_column", "end_line", "end_column"))
_ORIGIN_KEYS = frozenset(("record", "file_id", "source_span", "expansion_id"))
_TOKEN_KEYS = frozenset(("record", "spelling", "origin", "macro_epoch", "contributing_origins"))

_SPEC_CACHE: dict[Any, tuple[str, Any]] = {}


def _compile_spec(expected: Any) -> tuple[str, Any]:
    cached = _SPEC_CACHE.get(expected)
    if cached is not None:
        return cached
    spec: tuple[str, Any]
    if expected is type(None):
        spec = ("none", None)
    elif expected in _PRIMITIVE_TYPES:
        spec = ("prim", expected)
    elif expected is identities.GuardID:
        spec = ("guard_id", None)
    elif isinstance(expected, type) and issubclass(expected, Enum):
        spec = ("enum", expected)
    elif expected in _RECORD_TYPES:
        spec = ("record_cls", expected)
    elif isinstance(expected, type) and is_dataclass(expected):
        spec = ("unregistered_dataclass", None)
    else:
        origin = get_origin(expected)
        args = get_args(expected)
        if origin in (Union, UnionType):
            allows_none = type(None) in args
            record_map = {
                c.__name__: _compile_spec(c)
                for c in args
                if isinstance(c, type) and c in _RECORD_TYPES
            }
            prim_set = tuple(c for c in args if c in _PRIMITIVE_TYPES)
            tuple_specs = tuple(_compile_spec(c) for c in args if get_origin(c) is tuple)
            candidates_set = frozenset(c for c in args if isinstance(c, type))
            spec = ("union", (allows_none, record_map, prim_set, tuple_specs, candidates_set))
        elif origin is tuple:
            if args == (source.MacroEpochID, Ellipsis):
                spec = ("epoch_tuple", _compile_spec(source.MacroEpochID))
            elif args and args[-1] is not Ellipsis:
                spec = ("fixed_tuple", tuple(_compile_spec(a) for a in args))
            else:
                spec = ("var_tuple", _compile_spec(args[0]))
        else:
            spec = ("other", expected)
    _SPEC_CACHE[expected] = spec
    return spec


_RECORD_FIELD_SPECS: dict[type, tuple[str, bool, frozenset[str], tuple[tuple[str, tuple[str, Any]], ...]]] = {}
_RECORD_ENCODE_INFO: dict[type, tuple[str, bool, bool, tuple[tuple[str, Any], ...]]] = {}
for _cls in _RECORD_TYPES:
    _fnames = _RECORD_FIELDS_MAP[_cls]
    _getters = (
        tuple((_fn, getattr(_cls, _fn).__get__) for _fn in _fnames)
        if hasattr(_cls, "__slots__") and all(hasattr(_cls, _fn) for _fn in _fnames)
        else tuple((_fn, operator.attrgetter(_fn)) for _fn in _fnames)
    )
    _RECORD_ENCODE_INFO[_cls] = (
        _cls.__name__,
        _cls in _SHARED_TYPE_SET,
        issubclass(_cls, _EPOCH_OVERRIDE_TYPES),
        _getters,
    )


def _get_record_field_spec(
    record_type: type,
) -> tuple[str, bool, frozenset[str], tuple[tuple[str, tuple[str, Any]], ...]]:
    spec = _RECORD_FIELD_SPECS.get(record_type)
    if spec is None:
        hints = get_type_hints(record_type)
        fnames = _RECORD_FIELDS_MAP[record_type]
        spec = (
            record_type.__name__,
            record_type in _SHARED_TYPE_SET,
            _RECORD_FIELD_SET_MAP[record_type],
            tuple((fn, _compile_spec(hints[fn])) for fn in fnames),
        )
        _RECORD_FIELD_SPECS[record_type] = spec
    return spec
_ROOT_SPECS = {cls: ("record_cls", cls) for cls in _ROOTS}
_EPOCH_ID_SPEC = ("record_cls", source.MacroEpochID)


def _epoch_ids(root: Any) -> tuple[source.MacroEpochID, ...]:
    if isinstance(root, _EPOCH_OVERRIDE_TYPES):
        return root.epoch_ids
    return tuple(epoch.epoch_id for epoch in root.macro_epochs)


class _CheckpointEncoder:
    __slots__ = (
        "epochs", "rows", "canonical", "objects", "active", "epoch_ref",
        "_last_fid_id", "_last_fid_r", "_last_fid_idx",
        "_last_eid_id", "_last_eid_r", "_last_eid_idx",
        "_last_mep_id", "_last_mep_r", "_last_mep_idx",
    )

    def __init__(self, epochs: tuple[source.MacroEpochID, ...]) -> None:
        self.epochs = epochs
        self.rows: list[dict[str, Any]] = []
        self.canonical: dict[Any, int] = {}
        self.objects: dict[int, tuple[object, dict[str, Any], int]] = {}
        self.active: set[int] = set()
        self.epoch_ref: dict[str, str] = {"record": "SourceEpochRegistryRef"}
        self._last_fid_id = -1
        self._last_fid_r: Any = None
        self._last_fid_idx = -1
        self._last_eid_id = -1
        self._last_eid_r: Any = None
        self._last_eid_idx = -1
        self._last_mep_id = -1
        self._last_mep_r: Any = None
        self._last_mep_idx = -1

    def _encode_origin_fast(self, orig: Any) -> dict[str, Any]:
        objects = self.objects
        objects_get = objects.get
        orig_id = id(orig)
        c_orig = objects_get(orig_id)
        if c_orig is not None:
            return c_orig[1]
        if type(orig) is not identities.OriginID:
            return self.encode(orig)
        canonical = self.canonical
        canonical_get = canonical.get
        rows = self.rows
        c_fid = objects_get(id(orig.file_id))
        if c_fid is not None:
            fid_r, fid_idx = c_fid[1], c_fid[2]
        else:
            fid_r = self.encode(orig.file_id)
            c_fid2 = objects_get(id(orig.file_id))
            fid_idx = c_fid2[2] if c_fid2 is not None else fid_r["index"]
        sspan = orig.source_span
        sspan_id = id(sspan)
        c_ss = objects_get(sspan_id)
        if c_ss is not None:
            sspan_r, span_idx = c_ss[1], c_ss[2]
        elif type(sspan) is identities.SourceSpan:
            span_key = (
                identities.SourceSpan,
                sspan.start_line,
                sspan.start_column,
                sspan.end_line,
                sspan.end_column,
            )
            span_idx_c = canonical_get(span_key)
            if span_idx_c is None:
                span_idx = len(rows)
                canonical[span_key] = span_idx
                rows.append({
                    "record": "SourceSpan",
                    "start_line": sspan.start_line,
                    "start_column": sspan.start_column,
                    "end_line": sspan.end_line,
                    "end_column": sspan.end_column,
                })
            else:
                span_idx = span_idx_c
            sspan_r = {"record": "SourceRef", "kind": "SourceSpan", "index": span_idx}
            objects[sspan_id] = (sspan, sspan_r, span_idx)
        else:
            sspan_r = self.encode(sspan)
            span_idx = sspan_r["index"]
        c_eid = objects_get(id(orig.expansion_id))
        if c_eid is not None:
            eid_r, eid_idx = c_eid[1], c_eid[2]
        else:
            eid_r = self.encode(orig.expansion_id)
            c_eid2 = objects_get(id(orig.expansion_id))
            eid_idx = c_eid2[2] if c_eid2 is not None else eid_r["index"]
        orig_ckey = (identities.OriginID, fid_idx, span_idx, eid_idx)
        orig_idx_c = canonical_get(orig_ckey)
        if orig_idx_c is None:
            orig_idx = len(rows)
            canonical[orig_ckey] = orig_idx
            rows.append({
                "record": "OriginID",
                "file_id": fid_r,
                "source_span": sspan_r,
                "expansion_id": eid_r,
            })
        else:
            orig_idx = orig_idx_c
        orig_r = {"record": "SourceRef", "kind": "OriginID", "index": orig_idx}
        objects[orig_id] = (orig, orig_r, orig_idx)
        return orig_r

    def _encode_node_id_fast(self, nid: Any) -> dict[str, Any]:
        if type(nid) is not identities.NodeID:
            return self.encode(nid)
        c_orig = self.objects.get(id(nid.origin))
        orig_r = c_orig[1] if c_orig is not None else self._encode_origin_fast(nid.origin)
        return {
            "record": "NodeID",
            "origin": orig_r,
            "structural_path": list(nid.structural_path),
        }

    def _encode_field_item_fast(self, it: Any) -> Any:
        it_type = type(it)
        if it_type is source.SourceScalarValue:
            return {"record": "SourceScalarValue", "value": it.value}
        if it_type is source.NoSourceValue:
            return {"record": "NoSourceValue"}
        if it_type is source.SourceChild:
            return {"record": "SourceChild", "node_id": self._encode_node_id_fast(it.node_id)}
        objects_get = self.objects.get
        if it_type is source.SourceNameSyntax:
            return {
                "record": "SourceNameSyntax",
                "spelling": it.spelling,
                "source_slices": [
                    {
                        "record": "SourceTokenSlice",
                        "token": ct[1] if (ct := objects_get(id(sl.token))) is not None else self.encode(sl.token),
                        "start": sl.start,
                        "end": sl.end,
                    } if type(sl) is source.SourceTokenSlice else self.encode(sl)
                    for sl in it.source_slices
                ],
            }
        if it_type is source.SourceSequenceValue:
            return {
                "record": "SourceSequenceValue",
                "items": [self._encode_field_item_fast(sub) for sub in it.items],
            }
        if it_type is source.SourceActual:
            kw = it.keyword
            if type(kw) is source.NoActualKeyword:
                kw_r: Any = {"record": "NoActualKeyword"}
            else:
                kw_r = self.encode(kw)
            val = it.value
            if type(val) is source.ExpressionActual:
                val_r: Any = {
                    "record": "ExpressionActual",
                    "expression_node": self._encode_node_id_fast(val.expression_node),
                }
            else:
                val_r = self.encode(val)
            return {
                "record": "SourceActual",
                "actual_id": self._encode_node_id_fast(it.actual_id),
                "source_ordinal": it.source_ordinal,
                "keyword": kw_r,
                "value": val_r,
                "parenthesized": it.parenthesized,
            }
        if it_type is source.SourceLiteralKindSyntax:
            nm = it.name
            if type(nm) is source.NoSourceValue:
                nm_r: Any = {"record": "NoSourceValue"}
            elif type(nm) is source.SourceNameSyntax:
                nm_r = self._encode_field_item_fast(nm)
            else:
                nm_r = self.encode(nm)
            sg = it.source_guard
            if type(sg) is identities.GuardID and sg.expression_key == ("bool", 1):
                sg_r: Any = {"record": "GuardID", "expression_key": ["bool", 1]}
            else:
                sg_r = self.encode(sg)
            return {
                "record": "SourceLiteralKindSyntax",
                "site": {"record": "SourceLiteralKindSite", "value": it.site.value},
                "form": {"record": "SourceLiteralKindForm", "value": it.form.value},
                "spelling": it.spelling,
                "source_slices": [
                    {
                        "record": "SourceTokenSlice",
                        "token": ct[1] if (ct := objects_get(id(sl.token))) is not None else self.encode(sl.token),
                        "start": sl.start,
                        "end": sl.end,
                    } if type(sl) is source.SourceTokenSlice else self.encode(sl)
                    for sl in it.source_slices
                ],
                "name": nm_r,
                "source_guard": sg_r,
            }
        if it_type is source.SourceMappingValue:
            return {
                "record": "SourceMappingValue",
                "entries": [
                    {
                        "record": "SourceMappingEntry",
                        "key": ent.key,
                        "value": self._encode_field_item_fast(ent.value),
                    } if type(ent) is source.SourceMappingEntry else self.encode(ent)
                    for ent in it.entries
                ],
            }
        if it_type is source.SourceUnitBodyItem:
            return {
                "record": "SourceUnitBodyItem",
                "phase": {"record": "SourceUnitBodyPhase", "value": it.phase.value},
                "child": self._encode_field_item_fast(it.child),
                "alternative_phases": (
                    [] if not it.alternative_phases else self.encode(it.alternative_phases)
                ),
            }
        return self.encode(it)

    def _encode_source_tokens(self, tokens: tuple[Any, ...]) -> list[Any]:
        if not tokens:
            return []
        objects = self.objects
        objects_get = objects.get
        st_t = source.SourceToken
        n_toks = len(tokens)
        if n_toks == 1:
            t0 = tokens[0]
            if type(t0) is st_t:
                c0_tok = objects_get(id(t0))
                if c0_tok is not None:
                    return [c0_tok[1]]
        out: list[Any] = []
        out_append = out.append
        start_idx = 0
        if type(tokens[0]) is st_t and (c0_tok := objects_get(id(tokens[0]))) is not None:
            out_append(c0_tok[1])
            start_idx = 1
            while start_idx < n_toks:
                t = tokens[start_idx]
                if type(t) is not st_t:
                    break
                c_t = objects_get(id(t))
                if c_t is None:
                    break
                out_append(c_t[1])
                start_idx += 1
            if start_idx == n_toks:
                return out
        rows = self.rows
        rows_append = rows.append
        rows_len = len(rows)
        canonical = self.canonical
        canonical_get = canonical.get
        orig_t = identities.OriginID
        ss_t = identities.SourceSpan
        last_fid_id = self._last_fid_id
        last_fid_r = self._last_fid_r
        last_fid_idx = self._last_fid_idx
        last_eid_id = self._last_eid_id
        last_eid_r = self._last_eid_r
        last_eid_idx = self._last_eid_idx
        last_mep_id = self._last_mep_id
        last_mep_r = self._last_mep_r
        last_mep_idx = self._last_mep_idx
        for idx_t in range(start_idx, n_toks):
            tok = tokens[idx_t]
            if type(tok) is not st_t:
                out_append(self.encode(tok))
                rows_len = len(rows)
                continue
            tok_id = id(tok)
            c_tok = objects_get(tok_id)
            if c_tok is not None:
                out_append(c_tok[1])
                continue
            orig = tok.origin
            orig_id = id(orig)
            c_orig = objects_get(orig_id)
            if c_orig is not None:
                orig_r = c_orig[1]
                orig_idx_val = c_orig[2]
            elif type(orig) is orig_t:
                fid = orig.file_id
                fid_id = id(fid)
                if fid_id == last_fid_id:
                    fid_r, fid_idx = last_fid_r, last_fid_idx
                else:
                    c_fid = objects_get(fid_id)
                    if c_fid is not None:
                        fid_r, fid_idx = c_fid[1], c_fid[2]
                    else:
                        fid_r = self.encode(fid)
                        rows_len = len(rows)
                        c_fid2 = objects_get(fid_id)
                        fid_idx = c_fid2[2] if c_fid2 is not None else fid_r["index"]
                    last_fid_id, last_fid_r, last_fid_idx = fid_id, fid_r, fid_idx
                sspan = orig.source_span
                sspan_id = id(sspan)
                c_ss = objects_get(sspan_id)
                if c_ss is not None:
                    sspan_r, span_idx = c_ss[1], c_ss[2]
                elif type(sspan) is ss_t:
                    span_key = (
                        ss_t,
                        sspan.start_line,
                        sspan.start_column,
                        sspan.end_line,
                        sspan.end_column,
                    )
                    span_idx_c = canonical_get(span_key)
                    if span_idx_c is None:
                        span_idx = rows_len
                        rows_len += 1
                        canonical[span_key] = span_idx
                        rows_append({
                            "record": "SourceSpan",
                            "start_line": sspan.start_line,
                            "start_column": sspan.start_column,
                            "end_line": sspan.end_line,
                            "end_column": sspan.end_column,
                        })
                    else:
                        span_idx = span_idx_c
                    sspan_r = {"record": "SourceRef", "kind": "SourceSpan", "index": span_idx}
                    objects[sspan_id] = (sspan, sspan_r, span_idx)
                else:
                    sspan_r = self.encode(sspan)
                    rows_len = len(rows)
                    span_idx = sspan_r["index"]
                eid = orig.expansion_id
                eid_id = id(eid)
                if eid_id == last_eid_id:
                    eid_r, eid_idx = last_eid_r, last_eid_idx
                else:
                    c_eid = objects_get(eid_id)
                    if c_eid is not None:
                        eid_r, eid_idx = c_eid[1], c_eid[2]
                    else:
                        eid_r = self.encode(eid)
                        rows_len = len(rows)
                        c_eid2 = objects_get(eid_id)
                        eid_idx = c_eid2[2] if c_eid2 is not None else eid_r["index"]
                    last_eid_id, last_eid_r, last_eid_idx = eid_id, eid_r, eid_idx
                orig_ckey = (orig_t, fid_idx, span_idx, eid_idx)
                orig_idx_c = canonical_get(orig_ckey)
                if orig_idx_c is None:
                    orig_idx_val = rows_len
                    rows_len += 1
                    canonical[orig_ckey] = orig_idx_val
                    rows_append({
                        "record": "OriginID",
                        "file_id": fid_r,
                        "source_span": sspan_r,
                        "expansion_id": eid_r,
                    })
                else:
                    orig_idx_val = orig_idx_c
                orig_r = {"record": "SourceRef", "kind": "OriginID", "index": orig_idx_val}
                objects[orig_id] = (orig, orig_r, orig_idx_val)
            else:
                orig_r = self.encode(orig)
                rows_len = len(rows)
                orig_idx_val = orig_r["index"]
            mep = tok.macro_epoch
            mep_id = id(mep)
            if mep_id == last_mep_id:
                mep_r, mep_idx = last_mep_r, last_mep_idx
            else:
                c_mep = objects_get(mep_id)
                if c_mep is not None:
                    mep_r, mep_idx = c_mep[1], c_mep[2]
                else:
                    mep_r = self.encode(mep)
                    rows_len = len(rows)
                    c_mep2 = objects_get(mep_id)
                    mep_idx = c_mep2[2] if c_mep2 is not None else mep_r["index"]
                last_mep_id, last_mep_r, last_mep_idx = mep_id, mep_r, mep_idx
            co = tok.contributing_origins
            if not co:
                contrib_r: list[Any] = []
                contrib_key: tuple[int, ...] = ()
            elif len(co) == 1:
                c0 = co[0]
                if c0 is orig:
                    contrib_r = [orig_r]
                    contrib_key = (orig_idx_val,)
                else:
                    c0_id = id(c0)
                    c_c0 = objects_get(c0_id)
                    if c_c0 is not None:
                        cr0, cr0_idx = c_c0[1], c_c0[2]
                    else:
                        cr0 = self.encode(c0)
                        rows_len = len(rows)
                        c_c02 = objects_get(c0_id)
                        cr0_idx = c_c02[2] if c_c02 is not None else cr0["index"]
                    contrib_r = [cr0]
                    contrib_key = (cr0_idx,)
            else:
                contrib_r = [
                    c[1] if (c := objects_get(id(item))) is not None else self.encode(item)
                    for item in co
                ]
                rows_len = len(rows)
                contrib_key = tuple(c["index"] for c in contrib_r)
            canon_key = (
                st_t,
                tok.spelling,
                orig_idx_val,
                mep_idx,
                contrib_key,
            )
            index = canonical_get(canon_key)
            if index is None:
                index = rows_len
                rows_len += 1
                canonical[canon_key] = index
                rows_append({
                    "record": "SourceToken",
                    "spelling": tok.spelling,
                    "origin": orig_r,
                    "macro_epoch": mep_r,
                    "contributing_origins": contrib_r,
                })
            reference = {"record": "SourceRef", "kind": "SourceToken", "index": index}
            objects[tok_id] = (tok, reference, index)
            out_append(reference)
        self._last_fid_id = last_fid_id
        self._last_fid_r = last_fid_r
        self._last_fid_idx = last_fid_idx
        self._last_eid_id = last_eid_id
        self._last_eid_r = last_eid_r
        self._last_eid_idx = last_eid_idx
        self._last_mep_id = last_mep_id
        self._last_mep_r = last_mep_r
        self._last_mep_idx = last_mep_idx
        return out

    def _encode_source_events(self, events: tuple[Any, ...]) -> list[Any]:
        objects_get = self.objects.get
        se_t = source.SourceEvent
        ste_t = source.SourceTextEvent
        gid_t = identities.GuardID
        true_key = ("bool", 1)
        out: list[Any] = []
        out_append = out.append
        for ev in events:
            if type(ev) is not se_t:
                out_append(self.encode(ev))
                continue
            c_orig = objects_get(id(ev.origin))
            orig_r = c_orig[1] if c_orig is not None else self.encode(ev.origin)
            g = ev.guard
            if type(g) is gid_t and g.expression_key == true_key:
                guard_r: Any = {"record": "GuardID", "expression_key": ["bool", 1]}
            else:
                guard_r = self.encode(g)
            c_mep = objects_get(id(ev.macro_epoch))
            mep_r = c_mep[1] if c_mep is not None else self.encode(ev.macro_epoch)
            pl = ev.payload
            if type(pl) is ste_t:
                pl_r: Any = {
                    "record": "SourceTextEvent",
                    "tokens": self._encode_source_tokens(pl.tokens),
                }
            else:
                pl_r = self.encode(pl)
            out_append({
                "record": "SourceEvent",
                "origin": orig_r,
                "guard": guard_r,
                "macro_epoch": mep_r,
                "payload": pl_r,
            })
        return out

    def _encode_source_nodes(self, nodes: tuple[Any, ...]) -> list[Any]:
        objects_get = self.objects.get
        active = self.active
        sn_t = source.SourceNode
        sf_t = source.SourceField
        gid_t = identities.GuardID
        true_key = ("bool", 1)
        out: list[Any] = []
        out_append = out.append
        for node in nodes:
            if type(node) is not sn_t:
                out_append(self.encode(node))
                continue
            obj_id = id(node)
            if obj_id in active:
                raise ValueError("source checkpoint contains a record cycle")
            active.add(obj_id)
            nid_r = self._encode_node_id_fast(node.node_id)
            c_orig = objects_get(id(node.origin))
            orig_r = c_orig[1] if c_orig is not None else self._encode_origin_fast(node.origin)
            g = node.source_guard
            if type(g) is gid_t and g.expression_key == true_key:
                guard_r: Any = {"record": "GuardID", "expression_key": ["bool", 1]}
            else:
                guard_r = self.encode(g)
            fields_r: list[Any] = []
            for f in node.fields:
                if type(f) is sf_t:
                    f_items_r: list[Any] = []
                    for it in f.items:
                        if isinstance(it, source.SourceChild):
                            f_items_r.append({"record": "SourceChild", "node_id": self._encode_node_id_fast(it.node_id)})
                        elif isinstance(it, source.SourceScalarValue):
                            sv = it.value
                            sv_t = type(sv)
                            if sv is None or sv_t is str or sv_t is int or sv_t is float or sv_t is bool:
                                f_items_r.append({"record": "SourceScalarValue", "value": sv})
                            else:
                                f_items_r.append(self._encode_field_item_fast(it))
                        elif isinstance(it, source.NoSourceValue):
                            f_items_r.append({"record": "NoSourceValue"})
                        else:
                            f_items_r.append(self._encode_field_item_fast(it))
                    fields_r.append({
                        "record": "SourceField",
                        "field_key": list(f.field_key),
                        "name": {"record": "SourceFieldName", "value": f.name.value},
                        "items": f_items_r,
                    })
                else:
                    fields_r.append(self.encode(f))
            active.remove(obj_id)
            out_append({
                "record": "SourceNode",
                "node_id": nid_r,
                "kind": {"record": "SourceNodeKind", "value": node.kind.value},
                "origin": orig_r,
                "source_guard": guard_r,
                "fields": fields_r,
                "syntax_class": {"record": "SourceSyntaxClass", "value": node.syntax_class.value},
            })
        return out

    def _encode_origins(self, origins: tuple[Any, ...]) -> list[Any]:
        objects_get = self.objects.get
        orig_t = identities.OriginID
        out: list[Any] = []
        out_append = out.append
        for orig in origins:
            if type(orig) is orig_t:
                c_orig = objects_get(id(orig))
                if c_orig is not None:
                    out_append(c_orig[1])
                    continue
            out_append(self.encode(orig))
        return out

    def encode(self, value: Any) -> Any:
        primitives = _PRIMITIVE_TYPES
        vtype = type(value)
        if value is None or vtype in primitives:
            return value
        if vtype is tuple:
            return [self.encode(item) for item in value]
        objects = self.objects
        objects_get = objects.get
        obj_id = id(value)
        cached = objects_get(obj_id)
        if cached is not None:
            return cached[1]
        active = self.active
        canonical = self.canonical
        canonical_get = canonical.get
        if vtype is source.SourceToken:
            orig = value.origin
            orig_id = id(orig)
            c_orig = objects_get(orig_id)
            if c_orig is not None:
                orig_r = c_orig[1]
            elif type(orig) is identities.OriginID:
                c_fid = objects_get(id(orig.file_id))
                fid_r = c_fid[1] if c_fid is not None else self.encode(orig.file_id)
                sspan = orig.source_span
                sspan_id = id(sspan)
                c_ss = objects_get(sspan_id)
                if c_ss is not None:
                    sspan_r = c_ss[1]
                elif type(sspan) is identities.SourceSpan:
                    span_key = (
                        identities.SourceSpan,
                        sspan.start_line,
                        sspan.start_column,
                        sspan.end_line,
                        sspan.end_column,
                    )
                    span_idx = canonical_get(span_key)
                    if span_idx is None:
                        span_idx = len(self.rows)
                        canonical[span_key] = span_idx
                        self.rows.append({
                            "record": "SourceSpan",
                            "start_line": sspan.start_line,
                            "start_column": sspan.start_column,
                            "end_line": sspan.end_line,
                            "end_column": sspan.end_column,
                        })
                    sspan_r = {"record": "SourceRef", "kind": "SourceSpan", "index": span_idx}
                    objects[sspan_id] = (sspan, sspan_r, span_idx)
                else:
                    sspan_r = self.encode(sspan)
                c_eid = objects_get(id(orig.expansion_id))
                eid_r = c_eid[1] if c_eid is not None else self.encode(orig.expansion_id)
                orig_ckey = (identities.OriginID, fid_r["index"], sspan_r["index"], eid_r["index"])
                orig_idx = canonical_get(orig_ckey)
                if orig_idx is None:
                    orig_idx = len(self.rows)
                    canonical[orig_ckey] = orig_idx
                    self.rows.append({
                        "record": "OriginID",
                        "file_id": fid_r,
                        "source_span": sspan_r,
                        "expansion_id": eid_r,
                    })
                orig_r = {"record": "SourceRef", "kind": "OriginID", "index": orig_idx}
                objects[orig_id] = (orig, orig_r, orig_idx)
            else:
                orig_r = self.encode(orig)
            c_mep = objects_get(id(value.macro_epoch))
            mep_r = c_mep[1] if c_mep is not None else self.encode(value.macro_epoch)
            co = value.contributing_origins
            if not co:
                contrib_r: list[Any] = []
                contrib_key: tuple[int, ...] = ()
            elif len(co) == 1:
                c0 = co[0]
                if c0 is orig:
                    contrib_r = [orig_r]
                    contrib_key = (orig_r["index"],)
                else:
                    c_c0 = objects_get(id(c0))
                    cr0 = c_c0[1] if c_c0 is not None else self.encode(c0)
                    contrib_r = [cr0]
                    contrib_key = (cr0["index"],)
            else:
                contrib_r = [
                    c[1] if (c := objects_get(id(item))) is not None else self.encode(item)
                    for item in co
                ]
                contrib_key = tuple(c["index"] for c in contrib_r)
            canon_key: Any = (
                vtype,
                value.spelling,
                orig_r["index"],
                mep_r["index"],
                contrib_key,
            )
            index = canonical_get(canon_key)
            if index is not None:
                reference = {"record": "SourceRef", "kind": "SourceToken", "index": index}
                objects[obj_id] = (value, reference, index)
                return reference
            index = len(self.rows)
            canonical[canon_key] = index
            self.rows.append({
                "record": "SourceToken",
                "spelling": value.spelling,
                "origin": orig_r,
                "macro_epoch": mep_r,
                "contributing_origins": contrib_r,
            })
            reference = {"record": "SourceRef", "kind": "SourceToken", "index": index}
            objects[obj_id] = (value, reference, index)
            return reference
        if vtype is identities.OriginID:
            c_fid = objects_get(id(value.file_id))
            fid_r = c_fid[1] if c_fid is not None else self.encode(value.file_id)
            sspan = value.source_span
            sspan_id = id(sspan)
            c_ss = objects_get(sspan_id)
            if c_ss is not None:
                sspan_r = c_ss[1]
            elif type(sspan) is identities.SourceSpan:
                span_key = (
                    identities.SourceSpan,
                    sspan.start_line,
                    sspan.start_column,
                    sspan.end_line,
                    sspan.end_column,
                )
                span_idx = canonical_get(span_key)
                if span_idx is None:
                    span_idx = len(self.rows)
                    canonical[span_key] = span_idx
                    self.rows.append({
                        "record": "SourceSpan",
                        "start_line": sspan.start_line,
                        "start_column": sspan.start_column,
                        "end_line": sspan.end_line,
                        "end_column": sspan.end_column,
                    })
                sspan_r = {"record": "SourceRef", "kind": "SourceSpan", "index": span_idx}
                objects[sspan_id] = (sspan, sspan_r, span_idx)
            else:
                sspan_r = self.encode(sspan)
            c_eid = objects_get(id(value.expansion_id))
            eid_r = c_eid[1] if c_eid is not None else self.encode(value.expansion_id)
            canon_key = (vtype, fid_r["index"], sspan_r["index"], eid_r["index"])
            index = canonical_get(canon_key)
            if index is not None:
                reference = {"record": "SourceRef", "kind": "OriginID", "index": index}
                objects[obj_id] = (value, reference, index)
                return reference
            index = len(self.rows)
            canonical[canon_key] = index
            self.rows.append({
                "record": "OriginID",
                "file_id": fid_r,
                "source_span": sspan_r,
                "expansion_id": eid_r,
            })
            reference = {"record": "SourceRef", "kind": "OriginID", "index": index}
            objects[obj_id] = (value, reference, index)
            return reference
        if vtype is identities.SourceSpan:
            canon_key = (vtype, value.start_line, value.start_column, value.end_line, value.end_column)
            index = canonical_get(canon_key)
            if index is not None:
                reference = {"record": "SourceRef", "kind": "SourceSpan", "index": index}
                objects[obj_id] = (value, reference, index)
                return reference
            index = len(self.rows)
            canonical[canon_key] = index
            self.rows.append({
                "record": "SourceSpan",
                "start_line": value.start_line,
                "start_column": value.start_column,
                "end_line": value.end_line,
                "end_column": value.end_column,
            })
            reference = {"record": "SourceRef", "kind": "SourceSpan", "index": index}
            objects[obj_id] = (value, reference, index)
            return reference
        if vtype is identities.GuardID:
            ek = value.expression_key
            if ek == ("bool", 1):
                return {"record": "GuardID", "expression_key": ["bool", 1]}
            return {"record": "GuardID", "expression_key": [
                item if type(item) in primitives else self.encode(item) for item in ek
            ]}
        if vtype is source.SourceTextEvent:
            return {
                "record": "SourceTextEvent",
                "tokens": self._encode_source_tokens(value.tokens),
            }
        if vtype is source.SourceEvent:
            c_orig = objects_get(id(value.origin))
            orig_r = c_orig[1] if c_orig is not None else self.encode(value.origin)
            g = value.guard
            if type(g) is identities.GuardID and g.expression_key == ("bool", 1):
                guard_r: Any = {"record": "GuardID", "expression_key": ["bool", 1]}
            else:
                guard_r = self.encode(g)
            c_mep = objects_get(id(value.macro_epoch))
            mep_r = c_mep[1] if c_mep is not None else self.encode(value.macro_epoch)
            pl = value.payload
            if type(pl) is source.SourceTextEvent:
                pl_r: Any = {
                    "record": "SourceTextEvent",
                    "tokens": self._encode_source_tokens(pl.tokens),
                }
            else:
                pl_r = self.encode(pl)
            return {
                "record": "SourceEvent",
                "origin": orig_r,
                "guard": guard_r,
                "macro_epoch": mep_r,
                "payload": pl_r,
            }
        if vtype is source.SourceScalarValue:
            return {"record": "SourceScalarValue", "value": value.value}
        if vtype is source.NoSourceValue:
            return {"record": "NoSourceValue"}
        if vtype is source.SourceChild:
            nid = value.node_id
            if type(nid) is identities.NodeID:
                c_nid_orig = objects_get(id(nid.origin))
                nid_r: Any = {
                    "record": "NodeID",
                    "origin": c_nid_orig[1] if c_nid_orig is not None else self.encode(nid.origin),
                    "structural_path": list(nid.structural_path),
                }
            else:
                nid_r = self.encode(nid)
            return {"record": "SourceChild", "node_id": nid_r}
        if vtype is identities.NodeID:
            c_orig = objects_get(id(value.origin))
            return {
                "record": "NodeID",
                "origin": c_orig[1] if c_orig is not None else self.encode(value.origin),
                "structural_path": list(value.structural_path),
            }
        if vtype is source.SourceField:
            items_r: list[Any] = []
            for it in value.items:
                if isinstance(it, source.SourceScalarValue):
                    items_r.append({"record": "SourceScalarValue", "value": it.value})
                elif isinstance(it, source.NoSourceValue):
                    items_r.append({"record": "NoSourceValue"})
                elif isinstance(it, source.SourceChild):
                    nid = it.node_id
                    if isinstance(nid, identities.NodeID):
                        c_nid_orig = objects_get(id(nid.origin))
                        nid_r = {
                            "record": "NodeID",
                            "origin": c_nid_orig[1] if c_nid_orig is not None else self.encode(nid.origin),
                            "structural_path": list(nid.structural_path),
                        }
                    else:
                        nid_r = self.encode(nid)
                    items_r.append({"record": "SourceChild", "node_id": nid_r})
                else:
                    items_r.append(self.encode(it))
            return {
                "record": "SourceField",
                "field_key": list(value.field_key),
                "name": {"record": "SourceFieldName", "value": value.name.value},
                "items": items_r,
            }
        if vtype is source.SourceNode:
            if obj_id in active:
                raise ValueError("source checkpoint contains a record cycle")
            active.add(obj_id)
            nid = value.node_id
            if isinstance(nid, identities.NodeID):
                c_nid_orig = objects_get(id(nid.origin))
                nid_r = {
                    "record": "NodeID",
                    "origin": c_nid_orig[1] if c_nid_orig is not None else self.encode(nid.origin),
                    "structural_path": list(nid.structural_path),
                }
            else:
                nid_r = self.encode(nid)
            c_orig = objects_get(id(value.origin))
            orig_r = c_orig[1] if c_orig is not None else self.encode(value.origin)
            g = value.source_guard
            if isinstance(g, identities.GuardID) and g.expression_key == ("bool", 1):
                guard_r = {"record": "GuardID", "expression_key": ["bool", 1]}
            else:
                guard_r = self.encode(g)
            fields_r: list[Any] = []
            for f in value.fields:
                if isinstance(f, source.SourceField):
                    f_items_r: list[Any] = []
                    for it in f.items:
                        if isinstance(it, source.SourceScalarValue):
                            f_items_r.append({"record": "SourceScalarValue", "value": it.value})
                        elif isinstance(it, source.NoSourceValue):
                            f_items_r.append({"record": "NoSourceValue"})
                        elif isinstance(it, source.SourceChild):
                            cnid = it.node_id
                            if isinstance(cnid, identities.NodeID):
                                c_cnid_orig = objects_get(id(cnid.origin))
                                cnid_r = {
                                    "record": "NodeID",
                                    "origin": c_cnid_orig[1] if c_cnid_orig is not None else self.encode(cnid.origin),
                                    "structural_path": list(cnid.structural_path),
                                }
                            else:
                                cnid_r = self.encode(cnid)
                            f_items_r.append({"record": "SourceChild", "node_id": cnid_r})
                        else:
                            f_items_r.append(self.encode(it))
                    fields_r.append({
                        "record": "SourceField",
                        "field_key": list(f.field_key),
                        "name": {"record": "SourceFieldName", "value": f.name.value},
                        "items": f_items_r,
                    })
                else:
                    fields_r.append(self.encode(f))
            rec_sn = {
                "record": "SourceNode",
                "node_id": nid_r,
                "kind": {"record": "SourceNodeKind", "value": value.kind.value},
                "origin": orig_r,
                "source_guard": guard_r,
                "fields": fields_r,
                "syntax_class": {"record": "SourceSyntaxClass", "value": value.syntax_class.value},
            }
            active.remove(obj_id)
            return rec_sn
        if vtype is source.SourceSequenceValue:
            return {"record": "SourceSequenceValue", "items": [self.encode(it) for it in value.items]}
        if vtype is source.SourceTokenSlice:
            c_tok = objects_get(id(value.token))
            return {
                "record": "SourceTokenSlice",
                "token": c_tok[1] if c_tok is not None else self.encode(value.token),
                "start": value.start,
                "end": value.end,
            }
        if vtype is source.SourceNameSyntax:
            return {
                "record": "SourceNameSyntax",
                "spelling": value.spelling,
                "source_slices": [self.encode(s) for s in value.source_slices],
            }
        info = _RECORD_ENCODE_INFO.get(vtype)
        if info is not None:
            kind, is_shared, is_epoch_owner, getters = info
            if obj_id in active:
                raise ValueError("source checkpoint contains a record cycle")
            if is_shared:
                canon_key = (vtype, value)
                index = canonical_get(canon_key)
                if index is not None:
                    reference = {"record": "SourceRef", "kind": kind, "index": index}
                    objects[obj_id] = (value, reference, index)
                    return reference
            active.add(obj_id)
            record: dict[str, Any] = {"record": kind}
            for fname, getter in getters:
                member = getter(value)
                if fname == "epoch_ids" and is_epoch_owner:
                    if member != self.epochs:
                        raise ValueError("source file/DAG has a different canonical epoch registry")
                    record[fname] = self.epoch_ref
                elif fname == "items" and vtype is source.SourceTokenDAG:
                    record[fname] = self._encode_source_tokens(member)
                elif fname == "events" and vtype is source.SourceFile:
                    record[fname] = self._encode_source_events(member)
                elif fname == "origins" and vtype is source.SourceFile:
                    record[fname] = self._encode_origins(member)
                elif fname == "nodes" and vtype is source.SourceProgram:
                    record[fname] = self._encode_source_nodes(member)
                else:
                    record[fname] = self.encode(member)
            active.remove(obj_id)
            if not is_shared:
                return record
            canon_key = (vtype, value)
            index = canonical_get(canon_key)
            if index is None:
                index = len(self.rows)
                canonical[canon_key] = index
                self.rows.append(record)
            reference = {"record": "SourceRef", "kind": kind, "index": index}
            objects[obj_id] = (value, reference, index)
            return reference
        if isinstance(value, Enum):
            return {"record": vtype.__name__, "value": value.value}
        if is_dataclass(value):
            raise TypeError(f"unregistered source checkpoint record {vtype.__name__}")
        raise TypeError(f"unsupported source checkpoint value {vtype.__name__}")


def encode_bundle_and_dag_to_data(bundle: Any, dag: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Encode a SourceEventBundle and its owning SourceTokenDAG sharing one encoder."""
    if type(bundle) is not source.SourceEventBundle or type(dag) is not source.SourceTokenDAG:
        raise TypeError("encode_bundle_and_dag_to_data requires SourceEventBundle and SourceTokenDAG")
    if dag.source_bundle is not bundle or bundle.source_id != dag.source_id:
        return source_checkpoint_to_data(bundle), source_checkpoint_to_data(dag)
    epochs = _epoch_ids(bundle)
    if _epoch_ids(dag) != epochs:
        return source_checkpoint_to_data(bundle), source_checkpoint_to_data(dag)
    owner = list(bundle.source_id.key)
    enc = _CheckpointEncoder(epochs)
    encoded_epochs = [enc.encode(epoch) for epoch in epochs]
    bundle_result = enc.encode(bundle)
    bundle_result["checkpoint"] = {
        "version": 1,
        "source": list(owner),
        "epochs": list(encoded_epochs),
        "records": list(enc.rows),
    }
    dag_result = enc.encode(dag)
    dag_result["checkpoint"] = {
        "version": 1,
        "source": owner,
        "epochs": encoded_epochs,
        "records": enc.rows,
    }
    return bundle_result, dag_result


def source_checkpoint_to_data(root: Any) -> dict[str, Any]:
    """Encode each full shared structure once; IDs are not replaced by hashes."""
    if type(root) not in _ROOTS:
        raise TypeError("unregistered source checkpoint root")
    owner = list(root.source_id.key)
    epochs = _epoch_ids(root)
    enc = _CheckpointEncoder(epochs)
    encoded_epochs = [enc.encode(epoch) for epoch in epochs]
    result = enc.encode(root)
    result["checkpoint"] = {"version": 1, "source": owner, "epochs": encoded_epochs, "records": enc.rows}
    return result


def _guard_part(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(_guard_part(part) for part in value)
    if type(value) in (str, int):
        return value
    raise ValueError("malformed GuardID expression key")


class _CheckpointDecoder:
    __slots__ = ("owner", "values", "current_limit", "epoch_ids", "seen", "seen_fast", "has_inline_shared")

    def __init__(self, owner: list[Any]) -> None:
        self.owner = owner
        self.values: list[Any] = []
        self.current_limit = 0
        self.epoch_ids: tuple[source.MacroEpochID, ...] = ()
        self.seen: set[Any] = set()
        self.seen_fast: set[Any] = set()
        self.has_inline_shared = False

    def decode(self, value: Any, spec: tuple[str, Any], defining: bool = False) -> Any:
        tag, payload = spec
        owner = self.owner
        if isinstance(value, dict):
            rec_tag = value.get("record")
            if rec_tag == "SourceRef":
                vkeys = value.keys()
                if vkeys == _COMPACT_SOURCE_REF_KEYS:
                    pass
                elif vkeys == _SOURCE_REF_KEYS and value["source"] == owner:
                    pass
                else:
                    raise ValueError("source reference belongs to a different source scope")
                index = value["index"]
                if type(index) is not int or index < 0 or index >= self.current_limit:
                    raise ValueError("source reference is missing, forward or cyclic")
                target = self.values[index]
                target_type = type(target)
                if target_type.__name__ != value["kind"]:
                    raise ValueError("source reference has an incorrect record kind")
                if tag == "union":
                    if target_type not in payload[4]:
                        raise ValueError("source reference has an incorrect field type")
                elif tag == "record_cls":
                    if target_type is not payload:
                        raise ValueError("source reference has an incorrect field type")
                elif tag == "guard_id":
                    if target_type is not identities.GuardID:
                        raise ValueError("source reference has an incorrect field type")
                elif tag == "enum":
                    if target_type is not payload:
                        raise ValueError("source reference has an incorrect field type")
                else:
                    raise ValueError("source reference has an incorrect field type")
                return target
            if rec_tag == "SourceEpochRegistryRef":
                vkeys = value.keys()
                if (
                    not (vkeys == _COMPACT_EPOCH_REF_KEYS or (vkeys == _EPOCH_REF_KEYS and value["source"] == owner))
                    or tag != "epoch_tuple"
                ):
                    raise ValueError("incorrect source epoch registry reference")
                return self.epoch_ids
        if tag == "union":
            allows_none, record_map, prim_set, tuple_specs, _candidates = payload
            if value is None and allows_none:
                return None
            if isinstance(value, dict):
                sub_spec = record_map.get(str(value.get("record", "")))
                if sub_spec is not None:
                    return self.decode(value, sub_spec)
            else:
                vtype = type(value)
                for candidate in prim_set:
                    if vtype is candidate:
                        return value
                if isinstance(value, list):
                    for tspec in tuple_specs:
                        return self.decode(value, tspec)
            raise ValueError("unregistered source checkpoint union tag")
        if tag == "epoch_tuple":
            if not isinstance(value, list):
                raise ValueError("source checkpoint tuple is not an array")
            return tuple(self.decode(part, payload) for part in value)
        if tag == "var_tuple":
            if not isinstance(value, list):
                raise ValueError("source checkpoint tuple is not an array")
            return tuple(self.decode(part, payload) for part in value)
        if tag == "fixed_tuple":
            if not isinstance(value, list):
                raise ValueError("source checkpoint tuple is not an array")
            if len(value) != len(payload):
                raise ValueError("source checkpoint tuple has incorrect arity")
            return tuple(self.decode(part, sub_spec) for part, sub_spec in zip(value, payload, strict=True))
        if tag == "enum":
            if not isinstance(value, dict) or value.keys() != _ENUM_KEYS or value["record"] != payload.__name__:
                raise ValueError("malformed source checkpoint enum")
            return payload(value["value"])
        if tag == "guard_id":
            if not isinstance(value, dict) or value.get("record") != "GuardID":
                raise ValueError("expected source checkpoint record GuardID")
            if value.keys() != frozenset(("record", "expression_key")):
                actual = set(value) - {"record"}
                wanted = {"expression_key"}
                raise ValueError(f"malformed GuardID: missing={sorted(wanted - actual)}, extra={sorted(actual - wanted)}")
            return identities.GuardID(_guard_part(value["expression_key"]))
        if tag == "record_cls":
            record_type = payload
            record_name, is_shared, rec_wanted, field_specs = _get_record_field_spec(record_type)
            if is_shared and not defining:
                raise ValueError("shared source record must use its canonical reference")
            if not isinstance(value, dict) or value.get("record") != record_name:
                raise ValueError(f"expected source checkpoint record {record_name}")
            if len(value) - 1 != len(rec_wanted) or not (rec_wanted <= value.keys()):
                actual = set(value) - {"record"}
                wanted_set = set(rec_wanted)
                raise ValueError(f"malformed {record_name}: missing={sorted(wanted_set - actual)}, extra={sorted(actual - wanted_set)}")
            return record_type(*(self.decode(value[fname], fspec) for fname, fspec in field_specs))
        if tag == "unregistered_dataclass":
            raise ValueError("unregistered source checkpoint record")
        if tag == "none" and value is None:
            return None
        if tag == "prim" and type(value) is payload:
            return value
        raise ValueError("incorrect source checkpoint primitive field")

    def resolve_ref_idx(self, ref: Any, expected_cls: type, expected_kind: str) -> tuple[Any, int]:
        if isinstance(ref, dict) and ref.get("record") == "SourceRef":
            rkeys = ref.keys()
            if not (rkeys == _COMPACT_SOURCE_REF_KEYS or (rkeys == _SOURCE_REF_KEYS and ref["source"] == self.owner)):
                raise ValueError("source reference belongs to a different source scope")
            index = ref["index"]
            if type(index) is not int or index < 0 or index >= self.current_limit:
                raise ValueError("source reference is missing, forward or cyclic")
            target = self.values[index]
            if type(target).__name__ != ref["kind"]:
                raise ValueError("source reference has an incorrect record kind")
            if type(target) is not expected_cls or ref["kind"] != expected_kind:
                raise ValueError("source reference has an incorrect field type")
            return target, index
        if not self.has_inline_shared:
            self.has_inline_shared = True
            seen = self.seen
            for existing in self.values:
                seen.add((type(existing), existing))
        return self.decode(ref, ("record_cls", expected_cls)), -1


def _validate_checkpoint_bundle(
    bundle: source.SourceEventBundle,
    epoch_ids: tuple[source.MacroEpochID, ...],
) -> None:
    from src.hir.source_epochs import source_identity_from_files
    from src.hir.source_macro_provenance import _validate_macro_epochs
    from src.hir.guards import GuardArena

    if any(file.source_id != bundle.source_id or file.epoch_ids != epoch_ids for file in bundle.files):
        raise ValueError("source event files differ from the canonical source/epoch registry")
    if tuple(epoch.epoch_id for epoch in bundle.macro_epochs) != epoch_ids:
        raise ValueError("source bundle has a different canonical epoch registry")
    _validate_macro_epochs(bundle.files, bundle.macro_epochs, GuardArena.from_snapshot(bundle.guard_domain))
    if bundle.source_id != source_identity_from_files(
            bundle.files, bool(bundle.source_id.key and bundle.source_id.key[0] == "source-file")):
        raise ValueError("source scope differs from independent physical source contents")


def source_checkpoint_from_data(data: dict[str, Any], expected_root: type) -> Any:
    """Decode one topological, source-owned graph; no inline legacy fallback."""
    if (not isinstance(data, dict) or expected_root not in _ROOTS
            or data.get("record") != expected_root.__name__):
        raise ValueError("unregistered or incorrect source checkpoint root")
    metadata = data.get("checkpoint")
    if not isinstance(metadata, dict) or metadata.keys() != _META_KEYS:
        raise ValueError("source checkpoint has no closed reference metadata")
    if type(metadata["version"]) is not int or metadata["version"] != 1:
        raise ValueError("unsupported source checkpoint version")
    owner, rows = metadata["source"], metadata["records"]
    if not isinstance(owner, list) or any(type(part) not in (str, int) for part in owner):
        raise ValueError("malformed source checkpoint scope")
    if not isinstance(rows, list) or not isinstance(metadata["epochs"], list):
        raise ValueError("source checkpoint tables must be ordered arrays")

    dec = _CheckpointDecoder(owner)
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("unregistered shared source checkpoint record")
        row_kind = row.get("record")
        if row_kind not in _SHARED:
            raise ValueError("unregistered shared source checkpoint record")
        row_cls = _RECORDS[row_kind]
        fast_key: Any = None
        if row_kind == "SourceSpan" and row.keys() == _SPAN_KEYS:
            sl, sc, el, ec = row["start_line"], row["start_column"], row["end_line"], row["end_column"]
            if type(sl) is int and type(sc) is int and type(el) is int and type(ec) is int:
                decoded: Any = identities.SourceSpan(sl, sc, el, ec)
                if not dec.has_inline_shared:
                    fast_key = (row_cls, sl, sc, el, ec)
            else:
                decoded = dec.decode(row, ("record_cls", row_cls), defining=True)
        elif row_kind == "OriginID" and row.keys() == _ORIGIN_KEYS:
            fid, fid_i = dec.resolve_ref_idx(row["file_id"], identities.FileID, "FileID")
            sspan, sspan_i = dec.resolve_ref_idx(row["source_span"], identities.SourceSpan, "SourceSpan")
            eid, eid_i = dec.resolve_ref_idx(row["expansion_id"], identities.ExpansionID, "ExpansionID")
            decoded = identities.OriginID(fid, sspan, eid)
            if not dec.has_inline_shared:
                fast_key = (row_cls, fid_i, sspan_i, eid_i)
        elif row_kind == "SourceToken" and row.keys() == _TOKEN_KEYS:
            sp = row["spelling"]
            co = row["contributing_origins"]
            if type(sp) is str and isinstance(co, list):
                orig, orig_i = dec.resolve_ref_idx(row["origin"], identities.OriginID, "OriginID")
                mep, mep_i = dec.resolve_ref_idx(row["macro_epoch"], source.MacroEpochID, "MacroEpochID")
                if co:
                    contrib_list = []
                    contrib_idx_list = []
                    for item in co:
                        c_obj, c_idx = dec.resolve_ref_idx(item, identities.OriginID, "OriginID")
                        contrib_list.append(c_obj)
                        contrib_idx_list.append(c_idx)
                    contrib = tuple(contrib_list)
                    contrib_idxs = tuple(contrib_idx_list)
                else:
                    contrib = ()
                    contrib_idxs = ()
                decoded = source.SourceToken(sp, orig, mep, contrib)
                if not dec.has_inline_shared:
                    fast_key = (row_cls, sp, orig_i, mep_i, contrib_idxs)
            else:
                decoded = dec.decode(row, ("record_cls", row_cls), defining=True)
        else:
            decoded = dec.decode(row, ("record_cls", row_cls), defining=True)
        if fast_key is not None:
            if fast_key in dec.seen_fast:
                raise ValueError("source checkpoint repeats a canonical identity")
            dec.seen_fast.add(fast_key)
        else:
            dedup_key = (row_cls, decoded)
            if dedup_key in dec.seen:
                raise ValueError("source checkpoint repeats a canonical identity")
            dec.seen.add(dedup_key)
        dec.values.append(decoded)
        dec.current_limit += 1
    epoch_ids = tuple(dec.decode(reference, _EPOCH_ID_SPEC) for reference in metadata["epochs"])
    dec.epoch_ids = epoch_ids
    epoch_id_set = set(epoch_ids)
    if {value for value in dec.values if isinstance(value, source.MacroEpochID)} != epoch_id_set:
        raise ValueError("source epoch identity inventory differs from its canonical registry")
    for value in dec.values:
        if isinstance(value, source.SourceToken) and value.macro_epoch not in epoch_id_set:
            raise ValueError("source token references an incorrect epoch")
    body = {key: value for key, value in data.items() if key != "checkpoint"}
    root = dec.decode(body, _ROOT_SPECS[expected_root])
    if list(root.source_id.key) != owner:
        raise ValueError("source checkpoint scope differs from its source root")
    if _epoch_ids(root) != epoch_ids:
        raise ValueError("source checkpoint epoch registry differs from its source root")
    from src.hir.source_epochs import validate_file_epoch_order, source_identity_from_files
    from src.hir.source_macro_provenance import (
        origin_matches_epoch, validate_macro_invocations,
    )
    from src.hir.guards import GuardArena

    if isinstance(root, source.SourceFile):
        validate_file_epoch_order(root)
        if root.source_id.key and root.source_id.key[0] == "source-file" and root.source_id != source_identity_from_files((root,), True):
            raise ValueError("source file scope differs from its physical contents")
    elif isinstance(root, source.SourceProgram):
        from src.hir.source_program_builder import validate_source_program
        validate_source_program(root, root.guard_domain)
        if root.source_id != source_identity_from_files(
                root.files, bool(root.source_id.key and root.source_id.key[0] == "source-file")):
            raise ValueError("source scope differs from independent physical source contents")
    elif isinstance(root, source.SourceEventBundle):
        _validate_checkpoint_bundle(root, epoch_ids)
    elif isinstance(root, source.SourceTokenDAG):
        from src.hir.source_macro_provenance import validate_token_dag_sequence
        bundle = root.source_bundle
        if bundle.source_id != root.source_id or bundle.guard_domain != root.guard_domain:
            raise ValueError("source DAG has a different source-event provenance owner")
        _validate_checkpoint_bundle(bundle, epoch_ids)
        token_epochs: dict = {}
        coalesced_spans: dict = {}
        validate_macro_invocations(bundle.files, bundle.macro_epochs, root.macro_invocations,
                                   GuardArena.from_snapshot(root.guard_domain), token_epochs,
                                   coalesced_spans)
        pending_tokens: list = list(root.items)
        while pending_tokens:
            item = pending_tokens.pop()
            if isinstance(item, source.SourceToken):
                if not origin_matches_epoch(item.origin, item.macro_epoch, token_epochs, coalesced_spans):
                    raise ValueError("source DAG token epoch differs from its independent event/expansion provenance")
            elif isinstance(item, source.SourceChoice):
                for alternative in item.alternatives:
                    pending_tokens.extend(alternative.items)
        validate_token_dag_sequence(root)
    # All table rows must be reachable, not merely well-formed orphan records.
    reached: set[int] = set()
    pending: list[Any] = [body, metadata["epochs"]]
    while pending:
        value = pending.pop()
        if isinstance(value, list):
            for child in value:
                if isinstance(child, (dict, list)):
                    pending.append(child)
        elif isinstance(value, dict):
            if value.get("record") == "SourceRef":
                ordinal = value["index"]
                if ordinal not in reached:
                    reached.add(ordinal)
                    pending.append(rows[ordinal])
            else:
                for child in value.values():
                    if isinstance(child, (dict, list)):
                        pending.append(child)
    if len(reached) != len(rows):
        raise ValueError("source checkpoint contains unreachable shared records")
    return root
