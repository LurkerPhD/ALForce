"""Closed source checkpoint codec with scoped canonical record references."""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from enum import Enum
import json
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
_HINTS = {kind: get_type_hints(kind) for kind in _RECORDS.values()}
_ROOTS = (source.SourceFile, source.SourceEventBundle, source.SourceTokenDAG, source.SourceProgram)


def _epoch_ids(root: Any) -> tuple[source.MacroEpochID, ...]:
    if isinstance(root, (source.SourceFile, source.SourceTokenDAG)):
        return root.epoch_ids
    return tuple(epoch.epoch_id for epoch in root.macro_epochs)


def source_checkpoint_to_data(root: Any) -> dict[str, Any]:
    """Encode each full shared structure once; IDs are not replaced by hashes."""
    if type(root) not in _ROOTS:
        raise TypeError("unregistered source checkpoint root")
    owner = list(root.source_id.key)
    epochs = _epoch_ids(root)
    rows: list[dict[str, Any]] = []
    canonical: dict[str, int] = {}
    objects: dict[int, tuple[object, dict[str, Any]]] = {}
    active: set[int] = set()

    def encode(value: Any) -> Any:
        if isinstance(value, Enum):
            return {"record": type(value).__name__, "value": value.value}
        if is_dataclass(value):
            kind = type(value).__name__
            if _RECORDS.get(kind) is not type(value):
                raise TypeError(f"unregistered source checkpoint record {kind}")
            cached = objects.get(id(value))
            if cached is not None:
                return cached[1]
            if id(value) in active:
                raise ValueError("source checkpoint contains a record cycle")
            active.add(id(value))
            record: dict[str, Any] = {"record": kind}
            for field in fields(value):
                member = getattr(value, field.name)
                if field.name == "epoch_ids" and isinstance(value, (source.SourceFile, source.SourceTokenDAG)):
                    if member != epochs:
                        raise ValueError("source file/DAG has a different canonical epoch registry")
                    record[field.name] = {"record": "SourceEpochRegistryRef", "source": owner}
                else:
                    record[field.name] = encode(member)
            active.remove(id(value))
            if kind not in _SHARED:
                return record
            key = json.dumps(record, sort_keys=True, separators=(",", ":"))
            index = canonical.get(key)
            if index is None:
                index = len(rows)
                canonical[key] = index
                rows.append(record)
            reference = {"record": "SourceRef", "source": owner, "kind": kind, "index": index}
            objects[id(value)] = (value, reference)
            return reference
        if isinstance(value, tuple):
            return [encode(item) for item in value]
        if value is None or type(value) in (str, int, float, bool):
            return value
        raise TypeError(f"unsupported source checkpoint value {type(value).__name__}")

    encoded_epochs = [encode(epoch) for epoch in epochs]
    result = encode(root)
    result["checkpoint"] = {"version": 1, "source": owner, "epochs": encoded_epochs, "records": rows}
    return result


def source_checkpoint_from_data(data: dict[str, Any], expected_root: type) -> Any:
    """Decode one topological, source-owned graph; no inline legacy fallback."""
    if (not isinstance(data, dict) or expected_root not in _ROOTS
            or data.get("record") != expected_root.__name__):
        raise ValueError("unregistered or incorrect source checkpoint root")
    metadata = data.get("checkpoint")
    if not isinstance(metadata, dict) or set(metadata) != {"version", "source", "epochs", "records"}:
        raise ValueError("source checkpoint has no closed reference metadata")
    if type(metadata["version"]) is not int or metadata["version"] != 1:
        raise ValueError("unsupported source checkpoint version")
    owner, rows = metadata["source"], metadata["records"]
    if not isinstance(owner, list) or any(type(part) not in (str, int) for part in owner):
        raise ValueError("malformed source checkpoint scope")
    if not isinstance(rows, list) or not isinstance(metadata["epochs"], list):
        raise ValueError("source checkpoint tables must be ordered arrays")
    values: list[Any] = []
    current_limit = 0
    epoch_ids: tuple[source.MacroEpochID, ...] = ()
    seen: set[str] = set()

    def guard_part(value: Any) -> Any:
        if isinstance(value, list):
            return tuple(guard_part(part) for part in value)
        if type(value) in (str, int):
            return value
        raise ValueError("malformed GuardID expression key")

    def decode(value: Any, expected: Any, defining: bool = False) -> Any:
        origin, args = get_origin(expected), get_args(expected)
        if isinstance(value, dict) and value.get("record") == "SourceRef":
            if set(value) != {"record", "source", "kind", "index"} or value["source"] != owner:
                raise ValueError("source reference belongs to a different source scope")
            index = value["index"]
            if type(index) is not int or index < 0 or index >= current_limit:
                raise ValueError("source reference is missing, forward or cyclic")
            target = values[index]
            if type(target).__name__ != value["kind"]:
                raise ValueError("source reference has an incorrect record kind")
            candidates = args if origin in (Union, UnionType) else (expected,)
            if type(target) not in candidates:
                raise ValueError("source reference has an incorrect field type")
            return target
        if isinstance(value, dict) and value.get("record") == "SourceEpochRegistryRef":
            if (set(value) != {"record", "source"} or value["source"] != owner
                    or origin is not tuple or args != (source.MacroEpochID, Ellipsis)):
                raise ValueError("incorrect source epoch registry reference")
            return epoch_ids
        if origin in (Union, UnionType):
            if value is None and type(None) in args:
                return None
            if isinstance(value, dict):
                union_record_type = _RECORDS.get(str(value.get("record", "")))
                union_candidates = [candidate for candidate in args if isinstance(candidate, type)
                              and candidate is union_record_type]
                if len(union_candidates) == 1:
                    return decode(value, union_candidates[0])
            else:
                for candidate in args:
                    if candidate in (str, int, float, bool) and type(value) is candidate:
                        return value
                    if get_origin(candidate) is tuple and isinstance(value, list):
                        return decode(value, candidate)
            raise ValueError("unregistered source checkpoint union tag")
        if origin is tuple:
            if not isinstance(value, list):
                raise ValueError("source checkpoint tuple is not an array")
            if args and args[-1] is not Ellipsis:
                if len(value) != len(args):
                    raise ValueError("source checkpoint tuple has incorrect arity")
                return tuple(decode(part, kind) for part, kind in zip(value, args, strict=True))
            return tuple(decode(part, args[0]) for part in value)
        if isinstance(expected, type) and issubclass(expected, Enum):
            if not isinstance(value, dict) or set(value) != {"record", "value"} or value["record"] != expected.__name__:
                raise ValueError("malformed source checkpoint enum")
            return expected(value["value"])
        if isinstance(expected, type) and is_dataclass(expected):
            record_name = expected.__name__
            if record_name not in _RECORDS:
                raise ValueError("unregistered source checkpoint record")
            record_type: Any = _RECORDS[record_name]
            if record_type.__name__ in _SHARED and not defining:
                raise ValueError("shared source record must use its canonical reference")
            if not isinstance(value, dict) or value.get("record") != record_type.__name__:
                raise ValueError(f"expected source checkpoint record {record_type.__name__}")
            wanted = {field.name for field in fields(record_type)}
            actual = set(value) - {"record"}
            if wanted != actual:
                raise ValueError(f"malformed {record_type.__name__}: missing={sorted(wanted-actual)}, extra={sorted(actual-wanted)}")
            if record_type is identities.GuardID:
                return identities.GuardID(guard_part(value["expression_key"]))
            return record_type(**{field.name: decode(value[field.name], _HINTS[record_type][field.name])
                               for field in fields(record_type)})
        if expected is type(None) and value is None:
            return None
        if expected in (str, int, float, bool) and type(value) is expected:
            return value
        raise ValueError("incorrect source checkpoint primitive field")

    for row in rows:
        if not isinstance(row, dict) or row.get("record") not in _SHARED:
            raise ValueError("unregistered shared source checkpoint record")
        key = json.dumps(row, sort_keys=True, separators=(",", ":"))
        if key in seen:
            raise ValueError("source checkpoint repeats a canonical identity")
        seen.add(key)
        values.append(decode(row, _RECORDS[row["record"]], defining=True))
        current_limit += 1
    epoch_ids = tuple(decode(reference, source.MacroEpochID) for reference in metadata["epochs"])
    index = SourceMacroEnvironmentIndex(tuple(source.MacroEpochSnapshot(epoch, ()) for epoch in epoch_ids))
    if {value for value in values if isinstance(value, source.MacroEpochID)} != set(epoch_ids):
        raise ValueError("source epoch identity inventory differs from its canonical registry")
    for value in values:
        if isinstance(value, source.SourceToken) and not index.contains(value.macro_epoch):
            raise ValueError("source token references an incorrect epoch")
    body = {key: value for key, value in data.items() if key != "checkpoint"}
    root = decode(body, expected_root)
    if list(root.source_id.key) != owner:
        raise ValueError("source checkpoint scope differs from its source root")
    if _epoch_ids(root) != epoch_ids:
        raise ValueError("source checkpoint epoch registry differs from its source root")
    from src.hir.source_epochs import validate_file_epoch_order, source_identity_from_files
    from src.hir.source_macro_provenance import _validate_macro_epochs, validate_macro_invocations
    from src.hir.guards import GuardArena

    def validate_bundle(bundle: source.SourceEventBundle) -> None:
        if any(file.source_id != bundle.source_id or file.epoch_ids != epoch_ids for file in bundle.files):
            raise ValueError("source event files differ from the canonical source/epoch registry")
        if tuple(epoch.epoch_id for epoch in bundle.macro_epochs) != epoch_ids:
            raise ValueError("source bundle has a different canonical epoch registry")
        _validate_macro_epochs(bundle.files, bundle.macro_epochs, GuardArena.from_snapshot(bundle.guard_domain))
        if bundle.source_id != source_identity_from_files(
                bundle.files, bool(bundle.source_id.key and bundle.source_id.key[0] == "source-file")):
            raise ValueError("source scope differs from independent physical source contents")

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
        validate_bundle(root)
    elif isinstance(root, source.SourceTokenDAG):
        from src.hir.source_macro_provenance import validate_token_dag_sequence
        bundle = root.source_bundle
        if bundle.source_id != root.source_id or bundle.guard_domain != root.guard_domain:
            raise ValueError("source DAG has a different source-event provenance owner")
        validate_bundle(bundle)
        token_epochs: dict = {}
        validate_macro_invocations(bundle.files, bundle.macro_epochs, root.macro_invocations,
                                   GuardArena.from_snapshot(root.guard_domain), token_epochs)
        pending_tokens: list = list(root.items)
        while pending_tokens:
            item = pending_tokens.pop()
            if isinstance(item, source.SourceToken):
                if token_epochs.get(item.origin) != item.macro_epoch:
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
            pending.extend(value)
        elif isinstance(value, dict):
            if value.get("record") == "SourceRef":
                ordinal = value["index"]
                if ordinal not in reached:
                    reached.add(ordinal)
                    pending.append(rows[ordinal])
            else:
                pending.extend(value.values())
    if reached != set(range(len(rows))):
        raise ValueError("source checkpoint contains unreachable shared records")
    return root
