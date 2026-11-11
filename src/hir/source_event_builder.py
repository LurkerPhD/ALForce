"""Build the lossless, typed source-event slice used by branch-aware R1."""

from __future__ import annotations

import os
import re
import hashlib
from dataclasses import dataclass, fields, is_dataclass, replace
from enum import Enum
from types import UnionType
from typing import Callable, Union, cast, get_args, get_origin, get_type_hints

from src.hir.semantic_values import (
    ExpansionID, FileID, GuardID, OriginID, SourceID, SourceSpan,
)
from src.hir.guards import GuardArena, Proof
from src.hir.source_normalization import (
    FixedFormNormalizerState, FreeFormNormalizerState,
    MappedFixedLogicalLine, MappedFreeLogicalLine, _is_fixed_format,
    _expand_fixed_form_tabs, _strip_inline_comment,
)
from src.lexer.lexer import FortranLexer, TokenKind
from src.hir.source_model import (
    ArmID,
    ConditionalArmKind,
    ExternalMacroCandidate,
    ExternalMacroCandidateSet,
    ExternalMacroDefinitionValue,
    ExternalMacroUndefinedValue,
    GuardedMacroBinding,
    GuardedMacroSlot,
    MacroCandidateID,
    MacroCandidateSetID,
    MacroCandidateSourceKind,
    MacroEpochSnapshot,
    MacroBindingValue,
    MacroEpochID,
    MacroExpansionArmID,
    SourceMacroInvocation, SourceMacroInvocationRoot,
    macro_expansion_choice_key,
    MacroForm,
    SourceConditionalArmEvent,
    SourceConditionalEndEvent,
    SourceAlternative,
    SourceChoice,
    SourceEvent,
    SourceEventBundle,
    SourceEventDiagnostic,
    SourceEventPayload,
    SourceMacroCandidateDiagnostic,
    SourceFile,
    SourceIncludeEvent,
    SourceIncludeKind,
    SourceMacroDefineEvent,
    SourceMacroEnvironmentEvent,
    SourceMacroDefinitionValue,
    SourceMacroUndefEvent,
    SourceTextEvent,
    SourceAlternativeID,
    SourceToken,
    SourceTokenDAG,
    SourceItem,
    UndefinedMacroValue,
    UnknownMacroValue,
)


_LEXEME = re.compile(
    r"\s+|(?:[A-Za-z_]\w*)|(?:\d+(?:\.\d*)?(?:[EeDd][+-]?\d+)?)"
    r"|(?:'(?:(?:'')|[^'])*'|\"(?:(?:\"\")|[^\"])*\")"
    r"|(?:##|&&|\|\||<<|>>|<=|>=|==|!=|->|::)|.",
    re.DOTALL,
)
_SOURCE_FORM_DIRECTIVE = re.compile(r"^\s*!\s*dir\$\s*(fixed|free)\s*$", re.I)
_DEFINE = re.compile(r"^\s*#\s*define\s+([A-Za-z_]\w*)(\(([^)]*)\))?(.*)$")
_UNDEF = re.compile(r"^\s*#\s*undef\s+([A-Za-z_]\w*)\b")
_CONDITIONAL = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)$", re.I)


class _MacroReplacementError(ValueError):
    pass


def _file_id(path: str) -> FileID:
    # The source path identifies a file; generated/output paths never enter IDs.
    return FileID((os.path.normcase(os.path.realpath(path)),))


def _identity_key(value: object) -> tuple[str | int, ...]:
    return (repr(value),)


def _origin(file_id: FileID, expansion: ExpansionID, line: int,
            start: int, end: int) -> OriginID:
    return OriginID(file_id, SourceSpan(line, start, line, end), expansion)


def external_macro_candidates_from_operation_sets(
    source_id: SourceID,
    operation_sets: tuple[tuple[str, ...], ...],
    guard_arena: GuardArena,
    *,
    source_kind: MacroCandidateSourceKind = MacroCandidateSourceKind.UNKNOWN,
    source_path: str = "",
    source_digest: str = "",
    candidate_universe_complete: bool = False,
) -> tuple[ExternalMacroCandidate, ...]:
    """Convert all observed build-command macro sets into guarded candidates.

    Candidate guards are mutually exclusive, but they do not claim that the
    observed compile database is a complete universe. Uncovered guard space
    remains an explicit UnknownMacroValue when the environment is built.
    """
    candidate_sets = external_macro_candidate_sets_from_operation_sets(
        source_id, operation_sets, guard_arena, source_kind=source_kind,
        source_path=source_path, source_digest=source_digest,
        candidate_universe_complete=candidate_universe_complete)
    candidates: list[ExternalMacroCandidate] = []
    operation_re = re.compile(
        r"^-([DU])([A-Za-z_]\w*)(?:\(([^)]*)\))?(?:=(.*))?$", re.DOTALL)
    for set_index, candidate_set in enumerate(candidate_sets):
        operations = candidate_set.operations
        selector = candidate_set.selector_guard
        final: dict[str, tuple[bool, MacroForm, tuple[str, ...], tuple[str, ...]]] = {}
        for operation in operations:
            match = operation_re.fullmatch(operation)
            if match is None:
                continue
            kind, name, parameter_text, replacement_text = match.groups()
            if kind == "U":
                final[name] = (False, MacroForm.OBJECT, (), ())
                continue
            form = MacroForm.FUNCTION if parameter_text is not None else MacroForm.OBJECT
            parameters = tuple(
                part.strip() for part in (parameter_text or "").split(",")
                if part.strip()) if form is MacroForm.FUNCTION else ()
            replacement = replacement_text if replacement_text is not None else "1"
            replacement_tokens = tuple(spelling for spelling, _start, _end
                                       in _lexemes(replacement))
            final[name] = (True, form, parameters, replacement_tokens)
        for name in sorted(final):
            defined, form, parameters, replacement_tokens = final[name]
            candidates.append(ExternalMacroCandidate(
                MacroCandidateID(source_id, name, set_index), name, form,
                parameters, replacement_tokens, candidate_set.candidate_set_id,
                selector, defined,
                source_kind, source_path, source_digest,
                candidate_universe_complete, operations))
    return tuple(candidates)


def external_macro_candidate_sets_from_operation_sets(
    source_id: SourceID,
    operation_sets: tuple[tuple[str, ...], ...],
    guard_arena: GuardArena,
    *,
    source_kind: MacroCandidateSourceKind = MacroCandidateSourceKind.UNKNOWN,
    source_path: str = "",
    source_digest: str = "",
    candidate_universe_complete: bool = False,
) -> tuple[ExternalMacroCandidateSet, ...]:
    """Retain every selector arm, including an empty operation set."""
    if candidate_universe_complete and not operation_sets:
        # An explicitly complete empty definition universe still has one
        # configuration: the configuration with no macro operations.
        operation_sets = ((),)
    labels = tuple(hashlib.sha256(repr(operations).encode("utf-8")).hexdigest()
                   for operations in operation_sets)
    set_ids = tuple(MacroCandidateSetID(source_id, index, labels[index])
                    for index in range(len(operation_sets)))
    selector_labels = tuple(
        f"{set_id.candidate_set_ordinal}:{set_id.operations_digest}"
        for set_id in set_ids)
    selectors = guard_arena.exclusive_selectors(
        _identity_key(source_id), _identity_key(source_id), selector_labels,
        require_cover=candidate_universe_complete)
    return tuple(
        ExternalMacroCandidateSet(
            source_id, set_ids[index], selector, operations, source_kind,
            source_path, source_digest, candidate_universe_complete)
        for index, (operations, selector) in enumerate(
            zip(operation_sets, selectors, strict=True))
    )


def _candidate_sets_from_candidates(
    candidates: tuple[ExternalMacroCandidate, ...],
) -> tuple[ExternalMacroCandidateSet, ...]:
    """Recover configuration selectors from candidate rows when supplied."""
    by_selector: dict[GuardID, list[ExternalMacroCandidate]] = {}
    for candidate in candidates:
        by_selector.setdefault(candidate.selector_guard, []).append(candidate)
    result: list[ExternalMacroCandidateSet] = []
    for selector, rows in by_selector.items():
        first = rows[0]
        if any(
            row.candidate_id.source_id != first.candidate_id.source_id
            or row.candidate_set_operations != first.candidate_set_operations
            or row.candidate_set_id != first.candidate_set_id
            or row.source_kind is not first.source_kind
            or row.source_path != first.source_path
            or row.source_digest != first.source_digest
            or row.candidate_universe_complete
            != first.candidate_universe_complete
            for row in rows[1:]
        ):
            raise ValueError("candidate rows disagree about their selector configuration")
        result.append(ExternalMacroCandidateSet(
            first.candidate_id.source_id, first.candidate_set_id, selector,
            first.candidate_set_operations, first.source_kind,
            first.source_path, first.source_digest,
            first.candidate_universe_complete))
    return tuple(result)


def _resolve_candidate_sets(
    candidates: tuple[ExternalMacroCandidate, ...],
    candidate_sets: tuple[ExternalMacroCandidateSet, ...],
    candidate_universe_complete: bool,
    file_id: FileID,
    arena: GuardArena,
) -> tuple[ExternalMacroCandidateSet, ...]:
    if candidate_sets:
        return candidate_sets
    if candidates:
        return _candidate_sets_from_candidates(candidates)
    if candidate_universe_complete:
        return external_macro_candidate_sets_from_operation_sets(
            SourceID(("source-file", *file_id.key)), ((),), arena,
            candidate_universe_complete=True)
    return ()


def _lexemes(text: str) -> tuple[tuple[str, int, int], ...]:
    return tuple((m.group(0), m.start() + 1, m.end() + 1)
                 for m in _LEXEME.finditer(text))


def _tokens(text: str, file_id: FileID, expansion: ExpansionID,
            line: int, epoch: MacroEpochID) -> tuple[SourceToken, ...]:
    return tuple(
        SourceToken(spelling, _origin(file_id, expansion, line, start, end), epoch)
        for spelling, start, end in _lexemes(text)
    )


class _ConditionalFrame:
    __slots__ = ("origin", "source_index", "previous", "current")

    def __init__(self, origin: OriginID, condition: GuardID):
        self.origin = origin
        self.source_index = 0
        self.previous = [condition]
        self.current = condition


def build_source_event_file(
    source_text: str,
    source_path: str,
    include_resolver: Callable[[str], str | None] | None = None,
    guard_arena: GuardArena | None = None,
    external_macro_candidates: tuple[ExternalMacroCandidate, ...] = (),
    external_macro_candidate_universe_complete: bool = False,
    external_macro_candidate_sets: tuple[ExternalMacroCandidateSet, ...] = (),
) -> SourceFile:
    """Retain raw source events before the legacy preprocessor transforms it.

    This slice intentionally records all conditional arms and macro events.
    It does not decide macro truth or expand tokens; those are later R1 stages.
    """
    arena = guard_arena or GuardArena()
    file_id = _file_id(source_path)
    candidate_sets = _resolve_candidate_sets(
        external_macro_candidates, external_macro_candidate_sets,
        external_macro_candidate_universe_complete, file_id, arena)
    expansion = ExpansionID(None, ("root", *file_id.key), 0)
    lines = source_text.splitlines(keepends=True)
    if not lines:
        lines = [""]
    environment_origin = _origin(file_id, expansion, 0, 0, 0)
    epoch = MacroEpochID(environment_origin, None)
    frames: list[_ConditionalFrame] = []
    events: list[SourceEvent] = [SourceEvent(
        environment_origin, arena.true(), epoch,
        SourceMacroEnvironmentEvent(
            external_macro_candidates,
            external_macro_candidate_universe_complete,
            candidate_sets),
    )]
    origins: list[OriginID] = [environment_origin]
    include_ordinals: dict[tuple[OriginID, FileID], int] = {}

    def active_guard() -> GuardID:
        if not frames:
            return arena.true()
        return arena.and_(*(frame.current for frame in frames))

    def append_source_text(line_text: str, line_number: int,
                           guard: GuardID) -> None:
        tokens = _tokens(line_text, file_id, expansion, line_number, epoch)
        events.append(SourceEvent(origin_for(line_number, line_text), guard,
                                  epoch, SourceTextEvent(tokens)))

    def origin_for(line_number: int, line_text: str) -> OriginID:
        return _origin(file_id, expansion, line_number, 1,
                       max(1, len(line_text.rstrip("\r\n")) + 1))

    for line_number, line in enumerate(lines, 1):
        payload: SourceEventPayload
        body = line.rstrip("\r\n")
        directive_match = _CONDITIONAL.match(body) if body.lstrip().startswith("#") else None
        origin = _origin(file_id, expansion, line_number, 1, max(1, len(body) + 1))
        origins.append(origin)
        if directive_match:
            directive = directive_match.group(1).lower()
            tail = directive_match.group(2).strip()
            if directive in {"if", "ifdef", "ifndef"}:
                condition_tokens = _tokens(tail, file_id, expansion,
                                           line_number, epoch)
                if directive in {"ifdef", "ifndef"}:
                    condition = arena.defined(
                        _identity_key(origin), _identity_key(epoch),
                        tail.split()[0] if tail.split() else "", None)
                else:
                    condition = arena.condition(
                        _identity_key(origin), _identity_key(epoch),
                        tuple(token.spelling for token in condition_tokens))
                if directive == "ifndef":
                    condition = arena.not_(condition)
                frame = _ConditionalFrame(origin, condition)
                frames.append(frame)
                arm_id = ArmID(origin, 0)
                payload = SourceConditionalArmEvent(
                    arm_id, ConditionalArmKind.IF, condition_tokens)
                events.append(SourceEvent(origin, active_guard(), epoch, payload))
                append_source_text(line, line_number, active_guard())
                continue
            if directive in {"elif", "else"} and frames:
                frame = frames[-1]
                frame.source_index += 1
                if directive == "elif":
                    condition_tokens = _tokens(tail, file_id, expansion,
                                               line_number, epoch)
                    condition = arena.condition(
                        _identity_key(origin), _identity_key(epoch),
                        tuple(token.spelling for token in condition_tokens))
                    frame.current = arena.and_(
                        arena.not_(arena.or_(*frame.previous)), condition)
                    frame.previous.append(condition)
                    kind = ConditionalArmKind.ELIF
                    cond_tokens = condition_tokens
                else:
                    frame.current = arena.not_(arena.or_(*frame.previous))
                    kind = ConditionalArmKind.ELSE
                    cond_tokens = ()
                payload = SourceConditionalArmEvent(
                    ArmID(frame.origin, frame.source_index), kind, cond_tokens)
                events.append(SourceEvent(origin, active_guard(), epoch, payload))
                append_source_text(line, line_number, active_guard())
                continue
            if directive == "endif" and frames:
                frame = frames.pop()
                payload = SourceConditionalEndEvent(frame.origin)
                events.append(SourceEvent(origin, active_guard(), epoch, payload))
                append_source_text(line, line_number, active_guard())
                continue

        define_match = _DEFINE.match(body)
        if define_match:
            name, function_form, parameter_text, replacement = define_match.groups()
            form = MacroForm.FUNCTION if function_form is not None else MacroForm.OBJECT
            parameters = _tokens(parameter_text or "", file_id, expansion,
                                 line_number, epoch) if function_form else ()
            repl = _tokens((replacement or "").lstrip(), file_id, expansion,
                           line_number, epoch)
            payload = SourceMacroDefineEvent(name, form, parameters, repl)
            events.append(SourceEvent(origin, active_guard(), epoch, payload))
            append_source_text(line, line_number, active_guard())
            epoch = MacroEpochID(origin, epoch)
            continue

        undef_match = _UNDEF.match(body)
        if undef_match:
            payload = SourceMacroUndefEvent(undef_match.group(1))
            events.append(SourceEvent(origin, active_guard(), epoch, payload))
            append_source_text(line, line_number, active_guard())
            epoch = MacroEpochID(origin, epoch)
            continue

        include_name: str | None = None
        include_kind: SourceIncludeKind | None = None
        if body.lstrip().startswith("#"):
            include_match = re.match(r"^\s*#\s*include\s*[<\"]([^>\"]+)[>\"]", body, re.I)
            if include_match:
                include_name = include_match.group(1)
                include_kind = SourceIncludeKind.CPP
        elif body.lstrip().upper().startswith("INCLUDE "):
            include_match = re.search(r"['\"]([^'\"]+)['\"]", body, re.I)
            if include_match:
                include_name = include_match.group(1)
                include_kind = SourceIncludeKind.FORTRAN
        if include_name is not None and include_resolver is not None:
            resolved = include_resolver(include_name)
            if resolved is not None:
                included_file = _file_id(resolved)
                include_key = (origin, included_file)
                ordinal = include_ordinals.get(include_key, 0)
                include_ordinals[include_key] = ordinal + 1
                included_expansion = ExpansionID(
                    expansion, _identity_key(origin), ordinal)
                assert include_kind is not None
                payload = SourceIncludeEvent(
                    included_file, included_expansion, include_kind)
                events.append(SourceEvent(origin, active_guard(), epoch, payload))
                append_source_text(line, line_number, active_guard())
                continue

        # Unknown directives stay as exact source text. Whitespace is retained
        # as lexemes so later stages can reproduce fixed/free source spelling.
        tokens = _tokens(line, file_id, expansion, line_number, epoch)
        events.append(SourceEvent(origin, active_guard(), epoch,
                                  SourceTextEvent(tokens)))

    return SourceFile(file_id, tuple(origins), (), tuple(events), arena.snapshot())


class _MutableSourceFile:
    __slots__ = ("file_id", "origins", "events")

    def __init__(self, file_id: FileID) -> None:
        self.file_id = file_id
        self.origins: list[OriginID] = []
        self.events: list[SourceEvent] = []


def initial_macro_slots(
    candidates: tuple[ExternalMacroCandidate, ...], environment_origin: OriginID,
    arena: GuardArena,
) -> dict[str, tuple[GuardedMacroBinding, ...]]:
    """Build the canonical external environment, including unknown domains."""
    external_slots: dict[str, list[GuardedMacroBinding]] = {}
    for candidate in candidates:
        value: MacroBindingValue = (
            ExternalMacroDefinitionValue(
                candidate.candidate_id, candidate.form,
                candidate.parameter_names, candidate.replacement_tokens)
            if candidate.defined else
            ExternalMacroUndefinedValue(candidate.candidate_id)
        )
        external_slots.setdefault(candidate.name, []).append(
            GuardedMacroBinding(candidate.selector_guard, value))
    slots = {}
    for name, bindings in external_slots.items():
        covered = arena.or_(*(binding.guard for binding in bindings))
        missing = arena.not_(covered)
        slot_bindings = list(bindings)
        if arena.satisfiable(missing) is not Proof.NO:
            slot_bindings.append(GuardedMacroBinding(
                missing, UnknownMacroValue(environment_origin, name)))
        slots[name] = tuple(slot_bindings)
    return slots


def updated_macro_slot(
    old_bindings: tuple[GuardedMacroBinding, ...] | None,
    environment_origin: OriginID, name: str, guard: GuardID,
    value: MacroBindingValue, arena: GuardArena,
) -> tuple[GuardedMacroBinding, ...]:
    """Apply one define/undef only in its activity domain, preserving ordinals."""
    if old_bindings is None:
        old_bindings = (GuardedMacroBinding(
            arena.true(), UnknownMacroValue(environment_origin, name)),)
    outside_guard = arena.not_(guard)
    remaining: list[GuardedMacroBinding] = []
    for binding in old_bindings:
        residual = arena.and_(binding.guard, outside_guard)
        if arena.satisfiable(residual) is not Proof.NO:
            remaining.append(GuardedMacroBinding(residual, binding.value))
    if arena.satisfiable(guard) is not Proof.NO:
        remaining.append(GuardedMacroBinding(guard, value))
    return tuple(remaining)


class _RecursiveEventScan:
    _MAX_MACRO_EXPANSIONS = 128
    def __init__(
        self,
        include_resolver: Callable[[str, str], str | None],
        source_loader: Callable[[str], str | None],
        external_macro_candidates: tuple[ExternalMacroCandidate, ...],
        candidate_universe_complete: bool,
        candidate_sets: tuple[ExternalMacroCandidateSet, ...],
        arena: GuardArena,
    ) -> None:
        self.include_resolver = include_resolver
        self.source_loader = source_loader
        self.candidates = external_macro_candidates
        self.candidate_universe_complete = candidate_universe_complete
        self.candidate_sets = candidate_sets
        self.arena = arena
        self.epoch: MacroEpochID | None = None
        self.environment_origin: OriginID | None = None
        self.macro_slots: dict[str, tuple[GuardedMacroBinding, ...]] = {}
        self.macro_epochs: list[MacroEpochSnapshot] = []
        self.frames: list[_ConditionalFrame] = []
        self.files: dict[FileID, _MutableSourceFile] = {}
        self.file_order: list[FileID] = []
        self.active_paths: set[str] = set()
        self.include_ordinals: dict[tuple[ExpansionID, OriginID, FileID], int] = {}
        self.diagnostics: list[SourceEventDiagnostic] = []
        self.content_hashes: dict[FileID, str] = {}

    def scan(self, text: str, path: str, expansion: ExpansionID,
             root: bool = False) -> None:
        canonical_path = os.path.realpath(path)
        file_id = _file_id(path)
        record = self.files.get(file_id)
        if record is None:
            record = _MutableSourceFile(file_id)
            self.files[file_id] = record
            self.file_order.append(file_id)
        self.content_hashes[file_id] = hashlib.sha256(
            text.encode("utf-8", errors="surrogateescape")).hexdigest()
        if canonical_path in self.active_paths:
            return
        self.active_paths.add(canonical_path)
        lines = text.splitlines(keepends=True) or [""]

        if root:
            environment_origin = _origin(file_id, expansion, 0, 0, 0)
            self.environment_origin = environment_origin
            self.epoch = MacroEpochID(environment_origin, None)
            record.origins.append(environment_origin)
            record.events.append(SourceEvent(
                environment_origin, self.arena.true(), self.epoch,
                SourceMacroEnvironmentEvent(
                    self.candidates, self.candidate_universe_complete,
                    self.candidate_sets),
            ))
            self.macro_slots = initial_macro_slots(
                self.candidates, environment_origin, self.arena)
            self.macro_epochs.append(self._snapshot())
        if self.epoch is None:
            self.active_paths.remove(canonical_path)
            raise ValueError("included source was scanned before the root macro epoch")

        # An included file has its own directive-stack boundary. It may be
        # expanded while the including file is inside a conditional, but its
        # #endif directives cannot close the caller's group.
        conditional_entry_depth = len(self.frames)

        def active_guard() -> GuardID:
            if not self.frames:
                return self.arena.true()
            return self.arena.and_(*(frame.current for frame in self.frames))

        def append_text(line_text: str, line_number: int, origin: OriginID) -> None:
            assert self.epoch is not None
            record.events.append(SourceEvent(
                origin, active_guard(), self.epoch,
                SourceTextEvent(_tokens(line_text, file_id, expansion,
                                         line_number, self.epoch)),
            ))

        for line_number, line in enumerate(lines, 1):
            body = line.rstrip("\r\n")
            origin = _origin(file_id, expansion, line_number, 1,
                             max(1, len(body) + 1))
            record.origins.append(origin)
            directive_match = (_CONDITIONAL.match(body)
                               if body.lstrip().startswith("#") else None)
            if directive_match:
                directive = directive_match.group(1).lower()
                tail = directive_match.group(2).strip()
                if directive in {"if", "ifdef", "ifndef"}:
                    assert self.epoch is not None
                    condition_tokens = _tokens(tail, file_id, expansion,
                                               line_number, self.epoch)
                    if directive in {"ifdef", "ifndef"}:
                        condition = self._macro_defined_guard(
                            tail.split()[0] if tail.split() else "", origin)
                    else:
                        condition = self._condition_guard(
                            tuple(token.spelling for token in condition_tokens),
                            origin)
                    if directive == "ifndef":
                        condition = self.arena.not_(condition)
                    frame = _ConditionalFrame(origin, condition)
                    self.frames.append(frame)
                    record.events.append(SourceEvent(
                        origin, active_guard(), self.epoch,
                        SourceConditionalArmEvent(
                            ArmID(origin, 0), ConditionalArmKind.IF,
                            condition_tokens),
                    ))
                    append_text(line, line_number, origin)
                    continue
                if (directive in {"elif", "else"}
                        and len(self.frames) > conditional_entry_depth):
                    assert self.epoch is not None
                    frame = self.frames[-1]
                    frame.source_index += 1
                    if directive == "elif":
                        condition_tokens = _tokens(tail, file_id, expansion,
                                                   line_number, self.epoch)
                        condition = self._condition_guard(
                            tuple(token.spelling for token in condition_tokens),
                            origin)
                        frame.current = self.arena.and_(
                            self.arena.not_(self.arena.or_(*frame.previous)),
                            condition)
                        frame.previous.append(condition)
                        arm_kind = ConditionalArmKind.ELIF
                    else:
                        frame.current = self.arena.not_(
                            self.arena.or_(*frame.previous))
                        condition_tokens = ()
                        arm_kind = ConditionalArmKind.ELSE
                    record.events.append(SourceEvent(
                        origin, active_guard(), self.epoch,
                        SourceConditionalArmEvent(
                            ArmID(frame.origin, frame.source_index), arm_kind,
                            condition_tokens),
                    ))
                    append_text(line, line_number, origin)
                    continue
                if directive == "endif" and len(self.frames) > conditional_entry_depth:
                    frame = self.frames.pop()
                    assert self.epoch is not None
                    record.events.append(SourceEvent(
                        origin, active_guard(), self.epoch,
                        SourceConditionalEndEvent(frame.origin),
                    ))
                    append_text(line, line_number, origin)
                    continue
                if directive in {"elif", "else", "endif"}:
                    self.diagnostics.append(SourceEventDiagnostic(
                        origin, "SOURCE_CONDITIONAL_UNMATCHED_DIRECTIVE",
                        f"#{directive} has no matching conditional group in this file"))

            assert self.epoch is not None
            define_match = _DEFINE.match(body)
            if define_match:
                name, function_form, parameter_text, replacement = define_match.groups()
                payload = SourceMacroDefineEvent(
                    name,
                    MacroForm.FUNCTION if function_form is not None else MacroForm.OBJECT,
                    _tokens(parameter_text or "", file_id, expansion,
                            line_number, self.epoch) if function_form else (),
                    _tokens((replacement or "").lstrip(), file_id, expansion,
                            line_number, self.epoch),
                )
                record.events.append(SourceEvent(
                    origin, active_guard(), self.epoch, payload))
                append_text(line, line_number, origin)
                self._advance_macro(
                    origin, name, active_guard(),
                    SourceMacroDefinitionValue(
                        origin, payload.form, payload.parameters,
                        payload.replacement))
                continue

            undef_match = _UNDEF.match(body)
            if undef_match:
                record.events.append(SourceEvent(
                    origin, active_guard(), self.epoch,
                    SourceMacroUndefEvent(undef_match.group(1)),
                ))
                append_text(line, line_number, origin)
                self._advance_macro(
                    origin, undef_match.group(1), active_guard(),
                    UndefinedMacroValue(origin))
                continue

            include_name: str | None = None
            include_kind: SourceIncludeKind | None = None
            if body.lstrip().startswith("#"):
                match = re.match(r"^\s*#\s*include\s*[<\"]([^>\"]+)[>\"]", body, re.I)
                if match:
                    include_name = match.group(1)
                    include_kind = SourceIncludeKind.CPP
            elif body.lstrip().upper().startswith("INCLUDE "):
                match = re.search(r"['\"]([^'\"]+)['\"]", body, re.I)
                if match:
                    include_name = match.group(1)
                    include_kind = SourceIncludeKind.FORTRAN
            if include_name is not None:
                resolved = self.include_resolver(include_name, canonical_path)
                target = _file_id(resolved) if resolved is not None else FileID(
                    ("unresolved-include", canonical_path, include_name))
                include_key = (expansion, origin, target)
                ordinal = self.include_ordinals.get(include_key, 0)
                self.include_ordinals[include_key] = ordinal + 1
                child_expansion = ExpansionID(
                    expansion, _identity_key(origin), ordinal)
                assert include_kind is not None
                record.events.append(SourceEvent(
                    origin, active_guard(), self.epoch,
                    SourceIncludeEvent(target, child_expansion, include_kind),
                ))
                append_text(line, line_number, origin)
                if resolved is None:
                    self.diagnostics.append(SourceEventDiagnostic(
                        origin, "SOURCE_INCLUDE_NOT_FOUND",
                        f"include file not found: {include_name}"))
                    continue
                child_text = self.source_loader(resolved)
                if child_text is None:
                    self.diagnostics.append(SourceEventDiagnostic(
                        origin, "SOURCE_INCLUDE_UNREADABLE",
                        f"include file could not be read: {resolved}"))
                    continue
                if os.path.realpath(resolved) in self.active_paths:
                    self.diagnostics.append(SourceEventDiagnostic(
                        origin, "SOURCE_INCLUDE_CYCLE",
                        f"include cycle reaches: {resolved}"))
                    continue
                self.scan(child_text, resolved, child_expansion)
                continue

            record.events.append(SourceEvent(
                origin, active_guard(), self.epoch,
                SourceTextEvent(_tokens(line, file_id, expansion,
                                         line_number, self.epoch)),
            ))

        if len(self.frames) > conditional_entry_depth:
            for frame in self.frames[conditional_entry_depth:]:
                self.diagnostics.append(SourceEventDiagnostic(
                    frame.origin, "SOURCE_CONDITIONAL_UNTERMINATED",
                    "conditional group has no matching #endif before file end"))
            del self.frames[conditional_entry_depth:]
        self.active_paths.remove(canonical_path)

    def _snapshot(self) -> MacroEpochSnapshot:
        assert self.epoch is not None
        slots = tuple(GuardedMacroSlot(name, self.macro_slots[name])
                      for name in sorted(self.macro_slots))
        return MacroEpochSnapshot(self.epoch, slots)

    def _environment_key(self) -> tuple[str | int, ...]:
        if self.environment_origin is None:
            raise ValueError("macro condition precedes the environment event")
        return _identity_key(self.environment_origin)

    def _macro_defined_guard(self, name: str, origin: OriginID) -> GuardID:
        bindings = self.macro_slots.get(name)
        if bindings is None:
            return self.arena.macro_defined(self._environment_key(), name)
        alternatives: list[GuardID] = []
        for binding in bindings:
            value = binding.value
            if isinstance(value, UndefinedMacroValue):
                continue
            if isinstance(value, ExternalMacroUndefinedValue):
                continue
            if isinstance(value, UnknownMacroValue):
                definition = self.arena.macro_defined(
                    _identity_key(value.environment_origin), value.name)
            else:
                definition = self.arena.true()
            alternatives.append(self.arena.and_(binding.guard, definition))
        return self.arena.or_(*alternatives)

    def _macro_truth_guard(self, name: str, origin: OriginID) -> GuardID:
        bindings = self.macro_slots.get(name)
        if bindings is None:
            return self.arena.macro_truth(self._environment_key(), name)
        alternatives: list[GuardID] = []
        for binding in bindings:
            value = binding.value
            if isinstance(value, (UndefinedMacroValue, ExternalMacroUndefinedValue)):
                continue
            if isinstance(value, UnknownMacroValue):
                truth = self.arena.macro_truth(
                    _identity_key(value.environment_origin), value.name)
            else:
                if isinstance(value, SourceMacroDefinitionValue):
                    token_spellings = tuple(
                        source_token.spelling for source_token in value.replacement)
                else:
                    token_spellings = value.replacement_tokens
                truth = self._replacement_truth(token_spellings, origin)
            alternatives.append(self.arena.and_(binding.guard, truth))
        return self.arena.or_(*alternatives)

    def _replacement_truth(self, tokens: tuple[str, ...],
                           origin: OriginID) -> GuardID:
        return self._condition_guard(tokens, origin)

    def _condition_guard(self, tokens: tuple[str, ...],
                         origin: OriginID) -> GuardID:
        text = "".join(tokens).strip()
        defined = re.fullmatch(
            r"defined\s*(?:\(\s*([A-Za-z_]\w*)\s*\)|([A-Za-z_]\w*))",
            text)
        if defined:
            return self._macro_defined_guard(
                defined.group(1) or defined.group(2), origin)
        if re.fullmatch(r"[A-Za-z_]\w*", text):
            return self._macro_truth_guard(text, origin)
        comparison = re.fullmatch(
            r"\(?\s*([A-Za-z_]\w*)\s*\)?\s*(==|!=)\s*0", text)
        if comparison:
            truth = self._macro_truth_guard(comparison.group(1), origin)
            return truth if comparison.group(2) == "!=" else self.arena.not_(truth)
        comparison = re.fullmatch(
            r"0\s*(==|!=)\s*\(?\s*([A-Za-z_]\w*)\s*\)?", text)
        if comparison:
            truth = self._macro_truth_guard(comparison.group(2), origin)
            return truth if comparison.group(1) == "!=" else self.arena.not_(truth)
        if not re.search(r"\b[A-Za-z_]\w*\b", text):
            return self.arena.condition(
                _identity_key(origin), self._environment_key(), tokens, {})
        # Expand source/external macro definitions against the current guarded
        # epoch. Residual identifiers remain symbolic macro values in the
        # arena, so `#define F FEATURE; #if F` is equivalent to `#if FEATURE`.
        return self._expanded_condition(tokens, origin, (), 0)

    @staticmethod
    def _next_nonspace(tokens: tuple[str, ...], start: int) -> int:
        while start < len(tokens) and tokens[start].isspace():
            start += 1
        return start

    def _function_invocation(
        self, tokens: tuple[str, ...], after_name: int,
    ) -> tuple[int, tuple[tuple[str, ...], ...]] | None:
        opening = self._next_nonspace(tokens, after_name)
        if opening >= len(tokens) or tokens[opening] != "(":
            return None
        args: list[list[str]] = [[]]
        depth = 0
        for index in range(opening, len(tokens)):
            token = tokens[index]
            if token == "(":
                depth += 1
                if depth > 1:
                    args[-1].append(token)
            elif token == ")":
                depth -= 1
                if depth == 0:
                    if len(args) == 1 and not "".join(args[0]).strip():
                        args.clear()
                    return index + 1, tuple(tuple(arg) for arg in args)
                args[-1].append(token)
            elif token == "," and depth == 1:
                args.append([])
            else:
                args[-1].append(token)
        return None

    def _expanded_condition(
        self, tokens: tuple[str, ...], origin: OriginID,
        expansion_stack: tuple[str, ...], fuel: int,
    ) -> GuardID:
        if fuel > self._MAX_MACRO_EXPANSIONS:
            return self.arena.unknown(
                _identity_key(origin), self._environment_key(), tokens)
        if "#" in tokens or "##" in tokens:
            return self.arena.unknown(
                _identity_key(origin), self._environment_key(), tokens)
        for index, token in enumerate(tokens):
            if not re.fullmatch(r"[A-Za-z_]\w*", token):
                continue
            preceding_nonspace = index - 1
            while preceding_nonspace >= 0 and tokens[preceding_nonspace].isspace():
                preceding_nonspace -= 1
            if preceding_nonspace >= 0 and tokens[preceding_nonspace] == "defined":
                continue
            bindings = self.macro_slots.get(token)
            if bindings is None:
                continue
            if token in expansion_stack:
                return self.arena.unknown(
                    _identity_key(origin), self._environment_key(), tokens)
            branch_guards: list[GuardID] = []
            for binding in bindings:
                value = binding.value
                if isinstance(value, UnknownMacroValue):
                    replacement: tuple[str, ...] = (token,)
                    consumed = index + 1
                elif isinstance(value, (UndefinedMacroValue,
                                        ExternalMacroUndefinedValue)):
                    replacement = ("0",)
                    consumed = index + 1
                else:
                    function_like = value.form is MacroForm.FUNCTION
                    invocation = self._function_invocation(tokens, index + 1)
                    if function_like and invocation is None:
                        continue
                    parameters = (
                        tuple(p.spelling for p in value.parameters)
                        if isinstance(value, SourceMacroDefinitionValue)
                        else value.parameter_names
                    )
                    replacement_tokens = (
                        tuple(p.spelling for p in value.replacement)
                        if isinstance(value, SourceMacroDefinitionValue)
                        else value.replacement_tokens
                    )
                    if function_like:
                        assert invocation is not None
                        consumed, arguments = invocation
                        if len(arguments) != len(parameters):
                            branch_guards.append(self.arena.and_(
                                binding.guard,
                                self.arena.unknown(
                                    _identity_key(origin), self._environment_key(),
                                    (token, "argument-count"))))
                            continue
                        substitutions = dict(zip(parameters, arguments, strict=True))
                        replacement_parts: list[str] = []
                        for part in replacement_tokens:
                            if part in substitutions:
                                replacement_parts.extend(substitutions[part])
                            else:
                                replacement_parts.append(part)
                        replacement = tuple(replacement_parts)
                    else:
                        replacement = replacement_tokens
                        consumed = index + 1
                expanded = (*tokens[:index], *replacement, *tokens[consumed:])
                condition = self._expanded_condition(
                    tuple(expanded), origin, (*expansion_stack, token), fuel + 1)
                branch_guards.append(self.arena.and_(binding.guard, condition))
            if not branch_guards:
                return self.arena.unknown(
                    _identity_key(origin), self._environment_key(), tokens)
            return self.arena.or_(*branch_guards)
        return self.arena.condition(
            _identity_key(origin), self._environment_key(), tokens, None)

    def _advance_macro(self, origin: OriginID, name: str, guard: GuardID,
                       value: MacroBindingValue) -> None:
        assert self.epoch is not None
        if self.environment_origin is None:
            raise ValueError("macro update precedes the source environment event")
        self.macro_slots[name] = updated_macro_slot(
            self.macro_slots.get(name), self.environment_origin,
            name, guard, value, self.arena)
        predecessor = self.epoch
        self.epoch = MacroEpochID(origin, predecessor)
        self.macro_epochs.append(self._snapshot())


def build_source_event_bundle(
    source_text: str,
    source_path: str,
    include_resolver: Callable[[str, str], str | None],
    source_loader: Callable[[str], str | None],
    external_macro_candidates: tuple[ExternalMacroCandidate, ...] = (),
    guard_arena: GuardArena | None = None,
    external_macro_candidate_universe_complete: bool = False,
    external_macro_candidate_sets: tuple[ExternalMacroCandidateSet, ...] = (),
) -> SourceEventBundle:
    arena = guard_arena or GuardArena()
    root_file_id = _file_id(source_path)
    candidate_sets = _resolve_candidate_sets(
        external_macro_candidates, external_macro_candidate_sets,
        external_macro_candidate_universe_complete, root_file_id, arena)
    state = _RecursiveEventScan(
        include_resolver, source_loader, external_macro_candidates,
        external_macro_candidate_universe_complete,
        candidate_sets, arena)
    root_expansion = ExpansionID(None, ("root", *root_file_id.key), 0)
    state.scan(source_text, source_path, root_expansion, root=True)
    if state.frames:
        frame = state.frames[-1]
        state.diagnostics.append(SourceEventDiagnostic(
            frame.origin, "SOURCE_CONDITIONAL_UNTERMINATED",
            "conditional group has no matching #endif"))
    guard_domain = state.arena.snapshot()
    files = tuple(
        SourceFile(file_id, tuple(state.files[file_id].origins), (),
                   tuple(state.files[file_id].events), guard_domain)
        for file_id in state.file_order
    )
    identity = hashlib.sha256(repr((
        root_file_id.key,
        tuple((file_id.key, state.content_hashes[file_id])
              for file_id in state.file_order),
    )).encode("utf-8")).hexdigest()
    return SourceEventBundle(
        SourceID((identity,)), files, tuple(state.macro_epochs),
        tuple(state.diagnostics), guard_domain)


def source_event_file_to_data(source_file: SourceFile) -> dict:
    """Serialize the typed source-event slice into pipeline JSON primitives."""
    def convert(value: object) -> object:
        if isinstance(value, Enum):
            return value.value
        if is_dataclass(value):
            return {
                "record": type(value).__name__,
                **{field.name: convert(getattr(value, field.name))
                   for field in fields(value)},
            }
        if isinstance(value, tuple):
            return [convert(item) for item in value]
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        raise TypeError(f"unsupported source-event value: {type(value).__name__}")

    return convert(source_file)  # type: ignore[return-value]


def source_event_bundle_to_data(bundle: SourceEventBundle) -> dict:
    """Serialize a complete recursive include/event bundle for checkpoints."""
    return source_event_file_to_data(bundle)  # type: ignore[arg-type,return-value]


def source_event_bundle_from_data(data: dict[str, object]) -> SourceEventBundle:
    """Decode the closed SourceEventBundle record graph from pipeline JSON."""
    import src.hir.semantic_values as semantic_values
    import src.hir.source_model as source_model

    record_names = (
        "SourceEventBundle", "SourceFile", "SourceEvent",
        "SourceEventDiagnostic", "MacroEpochSnapshot", "GuardedMacroSlot",
        "GuardedMacroBinding", "SourceMacroDefinitionValue",
        "ExternalMacroDefinitionValue", "ExternalMacroUndefinedValue",
        "UndefinedMacroValue", "UnknownMacroValue", "SourceToken",
        "SourceMacroEnvironmentEvent", "ExternalMacroCandidate",
        "ExternalMacroCandidateSet", "MacroCandidateID",
        "MacroCandidateSetID", "SourceConditionalArmEvent", "ArmID",
        "SourceConditionalEndEvent", "SourceMacroDefineEvent",
        "SourceMacroUndefEvent", "SourceIncludeEvent",
        "GuardDomainSnapshot", "GuardAtomRecord", "GuardGroupRecord",
        "SourceChild", "SourceAlternative", "NoSourceDiagnostic",
        "SourceSyntaxDiagnostic", "SourceChoice", "SourceField",
        "SourceNode", "SourceScalarValue", "SourceSequenceValue",
        "SourceMappingEntry", "SourceMappingValue", "NoSourceValue",
    )
    record_types: dict[str, type] = {}
    for name in record_names:
        value = getattr(source_model, name, None)
        if not isinstance(value, type) or not is_dataclass(value):
            raise RuntimeError(f"invalid source-event codec registry entry {name}")
        record_types[name] = value
    for name in ("SourceID", "FileID", "OriginID", "SourceSpan", "ExpansionID", "GuardID"):
        value = getattr(semantic_values, name, None)
        if not isinstance(value, type) or not is_dataclass(value):
            raise RuntimeError(f"invalid semantic identity codec entry {name}")
        record_types[name] = value

    def decode(value: object, expected: object) -> object:
        origin = get_origin(expected)
        args = get_args(expected)
        if origin in (Union, UnionType):
            if value is None and type(None) in args:
                return None
            # Primitive tagged unions (currently str | int) are serialized as
            # JSON scalars and must be resolved by value type. Record unions
            # remain closed and are resolved only by their explicit tag.
            record_candidates = [candidate for candidate in args
                                 if isinstance(candidate, type)
                                 and is_dataclass(candidate)]
            if not isinstance(value, dict):
                matching = [candidate for candidate in args
                            if isinstance(candidate, type)
                            and candidate in (str, int, bool, float)
                            and type(value) is candidate]
                if len(matching) == 1:
                    return value
                if not matching:
                    failures: list[str] = []
                    for candidate in args:
                        if candidate in (str, int, bool, float, type(None)):
                            continue
                        try:
                            return decode(value, candidate)
                        except (TypeError, ValueError) as error:
                            failures.append(str(error))
                    if failures:
                        raise ValueError(
                            "source-event union value matches no variant: "
                            + "; ".join(failures))
                raise ValueError("invalid primitive source-event union value")
            record_name = value.get("record") if isinstance(value, dict) else None
            candidates = [candidate for candidate in record_candidates
                          if candidate.__name__ == record_name]
            if len(candidates) != 1:
                raise ValueError(f"unregistered or ambiguous union record {record_name!r}")
            return decode(value, candidates[0])
        if expected is type(None):
            if value is not None:
                raise ValueError("expected explicit null source-event field")
            return None
        if isinstance(expected, type) and issubclass(expected, Enum):
            return expected(value)
        if origin is tuple:
            if not isinstance(value, list):
                raise ValueError("source-event tuple field is not a JSON list")
            item_type = args[0] if args else object
            return tuple(decode(item, item_type) for item in value)
        if isinstance(expected, type) and is_dataclass(expected):
            if not isinstance(value, dict) or value.get("record") != expected.__name__:
                raise ValueError(f"expected source-event record {expected.__name__}")
            expected_fields = {field.name for field in fields(expected)}
            actual_fields = set(value) - {"record"}
            if expected_fields != actual_fields:
                raise ValueError(
                    f"malformed {expected.__name__}: "
                    f"missing={sorted(expected_fields - actual_fields)}, "
                    f"extra={sorted(actual_fields - expected_fields)}")
            hints = get_type_hints(expected)
            kwargs = {field.name: decode(value[field.name], hints[field.name])
                      for field in fields(expected)}
            return expected(**kwargs)
        if expected in (str, int, bool):
            if not isinstance(value, expected):
                raise ValueError(f"expected {expected.__name__} in source-event field")
        return value

    result = decode(data, record_types["SourceEventBundle"])
    if not isinstance(result, SourceEventBundle):
        raise ValueError("source-event decoder returned the wrong root type")
    return result


def source_token_dag_to_data(dag: SourceTokenDAG) -> dict[str, object]:
    """Serialize a token DAG without erasing record or enum identities."""
    def convert(value: object) -> object:
        if isinstance(value, Enum):
            return {"$enum": type(value).__name__, "value": value.value}
        if is_dataclass(value):
            return {
                "$record": type(value).__name__,
                **{field.name: convert(getattr(value, field.name))
                   for field in fields(value)},
            }
        if isinstance(value, tuple):
            return [convert(item) for item in value]
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        raise TypeError(f"unsupported source-token-DAG value: {type(value).__name__}")

    encoded = convert(dag)
    if not isinstance(encoded, dict):
        raise TypeError("source-token-DAG serializer produced a non-object")
    return encoded


def source_token_dag_from_data(data: dict[str, object]) -> SourceTokenDAG:
    """Decode the closed source token-DAG record/enum schema."""
    import src.hir.semantic_values as semantic_values
    from src.hir.semantic_values import GuardID
    from src.hir.source_model import (
        ArmID, GuardAtomRecord, GuardDomainSnapshot, GuardGroupRecord,
        MacroEpochID, MacroExpansionArmID, NoSourceDiagnostic,
        SourceMacroInvocation, SourceMacroInvocationRoot,
        SourceAlternative, SourceSyntaxDiagnostic,
        SourceChoice, SourceMacroCandidateDiagnostic, SourceToken,
    )

    record_types: dict[str, type] = {
        cls.__name__: cls for cls in (
            SourceTokenDAG, SourceToken, SourceChoice, SourceAlternative,
            NoSourceDiagnostic, SourceSyntaxDiagnostic,
            MacroEpochID, ArmID, MacroExpansionArmID,
            SourceMacroInvocation, SourceMacroInvocationRoot,
            SourceMacroCandidateDiagnostic, GuardDomainSnapshot,
            GuardAtomRecord, GuardGroupRecord, GuardID,
            semantic_values.SourceID, semantic_values.OriginID,
            semantic_values.FileID, semantic_values.SourceSpan,
            semantic_values.ExpansionID,
        )
    }
    enum_types: dict[str, type[Enum]] = {}

    def decode(value: object) -> object:
        if isinstance(value, list):
            return tuple(decode(item) for item in value)
        if not isinstance(value, dict):
            return value
        record_name = value.get("$record")
        if isinstance(record_name, str):
            record_type = record_types.get(record_name)
            if record_type is None:
                raise ValueError(f"unregistered source token-DAG record {record_name}")
            expected = {field.name for field in fields(record_type)}
            actual = set(value) - {"$record"}
            if actual != expected:
                missing = sorted(expected - actual)
                extra = sorted(actual - expected)
                raise ValueError(
                    f"malformed {record_name}: missing={missing}, extra={extra}")
            kwargs = {key: decode(item) for key, item in value.items()
                      if key != "$record"}
            return record_type(**kwargs)
        enum_name = value.get("$enum")
        if isinstance(enum_name, str):
            enum_type = enum_types.get(enum_name)
            if enum_type is None:
                raise ValueError(f"unregistered source token-DAG enum {enum_name}")
            return enum_type(value.get("value"))
        return {key: decode(item) for key, item in value.items()}

    result = decode(data)
    if not isinstance(result, SourceTokenDAG):
        raise ValueError("serialized source token DAG has the wrong root record")
    return result


def source_text_from_event_file_data(data: dict) -> str:
    """Reconstruct physical source from the authoritative ordered event stream."""
    if data.get("record") != "SourceFile":
        raise ValueError("parse input is not a SourceFile event record")
    pieces: list[str] = []
    for event in data.get("events", ()):
        if event.get("record") != "SourceEvent":
            raise ValueError("malformed source event record")
        payload = event.get("payload", {})
        if payload.get("record") != "SourceTextEvent":
            continue
        for token in payload.get("tokens", ()):
            if token.get("record") != "SourceToken":
                raise ValueError("malformed source token record")
            pieces.append(token["spelling"])
    return "".join(pieces)


def token_dag_from_source_file(
    source_file: SourceFile, *, fixed_form: bool | None = None,
    fc: str = "gfortran", fpp: bool = True,
) -> SourceTokenDAG:
    """Turn conditional source events into a shared-suffix token DAG."""
    arena = GuardArena.from_snapshot(source_file.guard_domain)
    items = _token_dag_from_events(source_file.events, arena=arena)
    items = _normalize_expanded_source_items(
        items, arena, fixed_form=(
            _source_file_uses_fixed_form(source_file)
            if fixed_form is None else fixed_form), fc=fc, fpp=fpp)
    return SourceTokenDAG(
        SourceID(("source-file", *source_file.file_id.key)),
        items, (), arena.snapshot())


def token_dag_from_source_bundle(
    bundle: SourceEventBundle, *, fixed_form: bool | None = None,
    fc: str = "gfortran", fpp: bool = True,
) -> SourceTokenDAG:
    """Expand include edges into one guarded token DAG in source order."""
    if not bundle.files:
        return SourceTokenDAG(bundle.source_id, (), (), bundle.guard_domain)
    arena = GuardArena.from_snapshot(bundle.guard_domain)
    files = {source_file.file_id: source_file for source_file in bundle.files}
    flattened: list[SourceEvent | _IncludeBoundary] = []

    def visit(file_id: FileID, expansion: ExpansionID | None = None) -> None:
        source_file = files.get(file_id)
        if source_file is None:
            return
        events = source_file.events
        skipped_origins: set[OriginID] = set()
        for event in events:
            if expansion is not None and event.origin.expansion_id != expansion:
                continue
            if event.origin in skipped_origins:
                skipped_origins.discard(event.origin)
                continue
            if isinstance(event.payload, SourceIncludeEvent):
                skipped_origins.add(event.origin)
                boundary = _IncludeBoundary(
                    True, event.origin, event.payload.included_file,
                        event.payload.expansion_id, event.payload.kind,
                        event.guard)
                if event.payload.included_file in files:
                    flattened.append(boundary)
                visit(event.payload.included_file, event.payload.expansion_id)
                if event.payload.included_file in files:
                    flattened.append(replace(boundary, entering=False))
                continue
            flattened.append(event)

    visit(bundle.files[0].file_id)
    snapshots = {snapshot.epoch_id: snapshot for snapshot in bundle.macro_epochs}
    environment = next((event.payload for event in bundle.files[0].events
                        if isinstance(event.payload, SourceMacroEnvironmentEvent)), None)
    candidates = environment.candidates if environment is not None else ()
    candidate_names = {candidate.name for candidate in candidates}
    candidate_universe_complete = (
        environment.candidate_universe_complete
        if environment is not None else False)
    diagnostics: list[SourceMacroCandidateDiagnostic] = []
    invocations: list[SourceMacroInvocation] = []
    items = _token_dag_from_events(
        tuple(flattened), snapshots, diagnostics, candidate_names,
        candidate_universe_complete, arena, invocations)
    items = _normalize_expanded_source_items(
        items, arena, fixed_form=(
            _source_file_uses_fixed_form(bundle.files[0])
            if fixed_form is None else fixed_form), fc=fc, fpp=fpp)
    return SourceTokenDAG(bundle.source_id, items, tuple(diagnostics),
                          arena.snapshot(), tuple(invocations))


def _source_file_uses_fixed_form(source_file: SourceFile) -> bool:
    path = str(source_file.file_id.key[0]) if source_file.file_id.key else ""
    source_text = "".join(
        token.spelling
        for event in source_file.events
        if isinstance(event.payload, SourceTextEvent)
        for token in event.payload.tokens
    )
    return _is_fixed_format(path, source_text)


@dataclass(frozen=True, slots=True)
class _NormalizationCursor:
    guard: GuardID
    normalizer: FixedFormNormalizerState | FreeFormNormalizerState
    physical_line: tuple[SourceToken, ...] = ()
    include_stack: tuple[_IncludeNormalizationFrame, ...] = ()
    pending_prefix: MappedFreeLogicalLine | None = None
    physical_fragment: bool = False


@dataclass(frozen=True, slots=True)
class _NormalizationBranch:
    arm_id: SourceAlternativeID
    guard: GuardID
    state: _NormalizationState


@dataclass(frozen=True, slots=True)
class _ForkedNormalizationCursor:
    continuation_key: tuple[str | int, ...]
    alternatives: tuple[_NormalizationBranch, ...]


_NormalizationState = _NormalizationCursor | _ForkedNormalizationCursor


@dataclass(frozen=True, slots=True)
class _IncludeBoundary:
    entering: bool
    include_origin: OriginID
    included_file: FileID
    expansion_id: ExpansionID
    kind: SourceIncludeKind
    guard: GuardID


@dataclass(frozen=True, slots=True)
class _IncludeNormalizationFrame:
    include_origin: OriginID
    included_file: FileID
    expansion_id: ExpansionID
    kind: SourceIncludeKind
    guard: GuardID
    caller_fixed_form: bool


_NormalizationInputItem = SourceItem | _IncludeBoundary


def _normalize_expanded_source_items(
    items: tuple[_NormalizationInputItem, ...], arena: GuardArena, *, fixed_form: bool,
    fc: str, fpp: bool,
) -> tuple[SourceItem, ...]:
    """Normalize macro-expanded tokens while preserving guarded continuations."""
    def initial_state(guard: GuardID) -> _NormalizationCursor:
        return _NormalizationCursor(
            guard, FixedFormNormalizerState(guard, fc=fc, fpp=fpp)
            if fixed_form
            else FreeFormNormalizerState(guard))

    def normalizer_for_form(
        form: str, guard: GuardID,
    ) -> FixedFormNormalizerState | FreeFormNormalizerState:
        if form == "fixed":
            return FixedFormNormalizerState(guard, fc=fc, fpp=fpp)
        return FreeFormNormalizerState(guard)

    def line_items(line: MappedFixedLogicalLine | MappedFreeLogicalLine
                    ) -> tuple[SourceItem, ...]:
        mapped = line.character_sources
        fallback = next((source for source in mapped if source is not None), None)
        result: list[SourceItem] = []
        for spelling, start, end in _lexemes(line.text):
            contributors: list[SourceToken] = []
            for source in mapped[start - 1:end - 1]:
                source = source or fallback
                if source is not None and all(
                    source.origin != previous.origin
                    or source.macro_epoch != previous.macro_epoch
                    for previous in contributors
                ):
                    contributors.append(source)
            if not contributors:
                continue
            result.append(SourceToken(
                spelling, contributors[0].origin, contributors[0].macro_epoch,
                tuple(source.origin for source in contributors)))
        return tuple(result)

    def fork(state: _NormalizationState, guard: GuardID) -> _NormalizationState:
        if isinstance(state, _NormalizationCursor):
            branch_guard = arena.and_(state.guard, guard)
            return _NormalizationCursor(
                branch_guard, state.normalizer.fork(branch_guard),
                state.physical_line, state.include_stack,
                state.pending_prefix, state.physical_fragment)
        return _ForkedNormalizationCursor(
            state.continuation_key,
            tuple(_NormalizationBranch(
                branch.arm_id, arena.and_(branch.guard, guard),
                fork(branch.state, guard))
                  for branch in state.alternatives))

    def state_signature(state: _NormalizationCursor) -> tuple[object, ...]:
        if isinstance(state.normalizer, FixedFormNormalizerState):
            normalizer = state.normalizer
            return ("fixed", state.physical_line, normalizer.fc, normalizer.fpp,
                    normalizer.pending_lines, normalizer.completed_lines,
                    normalizer.continuation_prefix_emitted,
                    state.include_stack, state.pending_prefix, state.physical_fragment)
        normalizer = state.normalizer
        return ("free", state.physical_line, normalizer.pending_text,
                normalizer.pending_sources, normalizer.completed_lines,
                state.include_stack, state.pending_prefix, state.physical_fragment)

    def collapse(
        key: tuple[str | int, ...], branches: tuple[_NormalizationBranch, ...],
    ) -> _NormalizationState:
        concrete = [branch.state for branch in branches
                    if isinstance(branch.state, _NormalizationCursor)]
        if len(concrete) == len(branches) and concrete and all(
            state_signature(state) == state_signature(concrete[0])
            for state in concrete[1:]
        ):
            guard = arena.or_(*(branch.guard for branch in branches))
            cursor = concrete[0]
            return _NormalizationCursor(
                guard, replace(cursor.normalizer, guard=guard),
                cursor.physical_line, cursor.include_stack,
                cursor.pending_prefix, cursor.physical_fragment)
        return _ForkedNormalizationCursor(key, branches)

    def factor_branch_outputs(
        branches: tuple[_NormalizationBranch, ...],
        outputs: tuple[tuple[SourceItem, ...], ...],
        key: tuple[str | int, ...],
    ) -> tuple[SourceItem, ...]:
        """Hoist identical token prefixes/suffixes outside a guarded choice."""
        if not outputs:
            return ()
        prefix_count = 0
        prefix_limit = min(map(len, outputs))
        while (prefix_count < prefix_limit
               and all(output[prefix_count] == outputs[0][prefix_count]
                       for output in outputs[1:])):
            prefix_count += 1

        suffix_count = 0
        suffix_limit = min(len(output) - prefix_count for output in outputs)
        while (suffix_count < suffix_limit
               and all(output[len(output) - suffix_count - 1]
                       == outputs[0][len(outputs[0]) - suffix_count - 1]
                       for output in outputs[1:])):
            suffix_count += 1

        prefix = outputs[0][:prefix_count]
        suffix = (outputs[0][len(outputs[0]) - suffix_count:]
                  if suffix_count else ())
        middles = tuple(
            output[prefix_count:len(output) - suffix_count
                   if suffix_count else len(output)]
            for output in outputs)
        if all(middle == middles[0] for middle in middles[1:]):
            return (*prefix, *middles[0], *suffix)
        choice = SourceChoice(tuple(
            SourceAlternative(branch.arm_id, branch.guard, middle)
            for branch, middle in zip(branches, middles, strict=True)), key,
            arena.or_(*(branch.guard for branch in branches)))
        return (*prefix, choice, *suffix)

    def drain(cursor: _NormalizationCursor
              ) -> tuple[_NormalizationCursor, tuple[SourceItem, ...]]:
        def render(lines: tuple[MappedFreeLogicalLine, ...]
                   ) -> tuple[MappedFreeLogicalLine | None, tuple[SourceItem, ...]]:
            prefix = cursor.pending_prefix
            rendered: list[SourceItem] = []
            for line in lines:
                if prefix is not None:
                    line = MappedFreeLogicalLine(
                        prefix.text + line.text,
                        (*prefix.character_sources, *line.character_sources))
                    prefix = None
                rendered.extend(line_items(line))
            return prefix, tuple(rendered)

        if isinstance(cursor.normalizer, FixedFormNormalizerState):
            state = cursor.normalizer
            lines = state.completed_lines
            prefix, items = render(lines)
            return replace(
                cursor, normalizer=replace(state, completed_lines=()),
                pending_prefix=prefix), items
        free_state = cursor.normalizer
        lines = free_state.completed_lines
        prefix, items = render(lines)
        return replace(
            cursor, normalizer=replace(free_state, completed_lines=()),
            pending_prefix=prefix), items

    def feed_line(
        cursor: _NormalizationCursor, line: tuple[SourceToken, ...],
    ) -> tuple[_NormalizationCursor, tuple[SourceItem, ...]]:
        if cursor.physical_fragment and isinstance(cursor.normalizer, FixedFormNormalizerState):
            anchor = line[0]
            line = (SourceToken("      ", anchor.origin, anchor.macro_epoch), *line)
        line_text = "".join(token.spelling for token in line).rstrip("\r\n")
        directive = _SOURCE_FORM_DIRECTIVE.fullmatch(line_text)
        if directive is not None:
            # A source-form directive controls the following physical lines;
            # the directive itself is a compiler control, not Fortran input.
            flushed = cursor.normalizer.finish()
            next_state = replace(
                cursor, normalizer=normalizer_for_form(
                    directive.group(1).lower(), cursor.guard))
            return next_state, tuple(
                item for completed in flushed.lines for item in line_items(completed))
        cursor = replace(cursor, normalizer=cursor.normalizer.feed(line))
        return drain(cursor)

    def apply_include_boundary(
        state: _NormalizationState, boundary: _IncludeBoundary,
    ) -> tuple[_NormalizationState, tuple[SourceItem, ...]]:
        if isinstance(state, _ForkedNormalizationCursor):
            branches: list[_NormalizationBranch] = []
            outputs: list[tuple[SourceItem, ...]] = []
            for branch in state.alternatives:
                child_state, child_output = apply_include_boundary(
                    branch.state, boundary)
                branches.append(_NormalizationBranch(
                    branch.arm_id, branch.guard, child_state))
                outputs.append(child_output)
            emitted = factor_branch_outputs(
                tuple(branches), tuple(outputs), state.continuation_key)
            return collapse(state.continuation_key, tuple(branches)), emitted

        if boundary.entering:
            frame = _IncludeNormalizationFrame(
                boundary.include_origin, boundary.included_file,
                boundary.expansion_id, boundary.kind, boundary.guard,
                isinstance(state.normalizer, FixedFormNormalizerState))
            return replace(state, include_stack=(*state.include_stack, frame)), ()

        if not state.include_stack:
            raise ValueError("include exit has no matching entry")
        frame = state.include_stack[-1]
        expected = (frame.include_origin, frame.included_file,
                    frame.expansion_id, frame.kind, frame.guard)
        actual = (boundary.include_origin, boundary.included_file,
                  boundary.expansion_id, boundary.kind, boundary.guard)
        if expected != actual:
            raise ValueError("include exit does not match its entry identity")

        output: list[SourceItem] = []
        if state.physical_line:
            state, emitted = feed_line(state, state.physical_line)
            output.extend(emitted)
            state = replace(state, physical_line=())

        # Both include spellings are textual in the configured Flang-compatible
        # path: the child inherits the caller's form, and source-form changes
        # made inside it end at this file. SourceIncludeKind remains provenance.
        child_is_fixed = isinstance(state.normalizer, FixedFormNormalizerState)
        if child_is_fixed == frame.caller_fixed_form:
            # Keep pending characters across a textual include. Flang's
            # prescanner explicitly carries free-form continuation at both
            # the INCLUDE line and the final included line.
            return replace(
                state, include_stack=state.include_stack[:-1]), tuple(output)

        if (isinstance(state.normalizer, FreeFormNormalizerState)
                and state.normalizer.pending_text):
            # Flang carries an end-of-file free-form continuation across an
            # include boundary, then restores the caller's source form. Keep
            # the pending characters mapped and prefix the next logical line
            # after it has been normalized in the caller's form.
            pending = MappedFreeLogicalLine(
                state.normalizer.pending_text,
                state.normalizer.pending_sources)
            restored = normalizer_for_form(
                "fixed" if frame.caller_fixed_form else "free", state.guard)
            return replace(
                state, normalizer=restored,
                include_stack=state.include_stack[:-1], pending_prefix=pending), tuple(output)
        flushed = state.normalizer.finish()
        restored = normalizer_for_form(
            "fixed" if frame.caller_fixed_form else "free", state.guard)
        next_state = replace(
            state, normalizer=restored,
            include_stack=state.include_stack[:-1])
        output.extend(item for completed in flushed.lines
                      for item in line_items(completed))
        return next_state, tuple(output)

    def feed_token(
        state: _NormalizationState, token: SourceToken,
    ) -> tuple[_NormalizationState, tuple[SourceItem, ...]]:
        if isinstance(state, _ForkedNormalizationCursor):
            branches: list[_NormalizationBranch] = []
            outputs: list[tuple[SourceItem, ...]] = []
            for branch in state.alternatives:
                child_state, child_output = feed_token(branch.state, token)
                branches.append(_NormalizationBranch(
                    branch.arm_id, branch.guard, child_state))
                outputs.append(child_output)
            emitted = factor_branch_outputs(
                tuple(branches), tuple(outputs), state.continuation_key)
            return collapse(state.continuation_key, tuple(branches)), emitted

        output: list[SourceItem] = []
        fragments = token.spelling.splitlines(keepends=True)
        for fragment in fragments:
            state = replace(state, physical_line=(
                *state.physical_line,
                SourceToken(fragment, token.origin, token.macro_epoch,
                            token.contributing_origins)))
            if fragment.endswith(("\n", "\r")):
                state, emitted = feed_line(state, state.physical_line)
                output.extend(emitted)
                state = replace(state, physical_line=(), physical_fragment=False)
        return state, tuple(output)

    def finish_state(
        state: _NormalizationState,
    ) -> tuple[_NormalizationState, tuple[SourceItem, ...]]:
        if isinstance(state, _ForkedNormalizationCursor):
            branches: list[_NormalizationBranch] = []
            outputs: list[tuple[SourceItem, ...]] = []
            for branch in state.alternatives:
                child_state, child_output = finish_state(branch.state)
                branches.append(_NormalizationBranch(
                    branch.arm_id, branch.guard, child_state))
                outputs.append(child_output)
            emitted = factor_branch_outputs(
                tuple(branches), tuple(outputs), state.continuation_key)
            return collapse(state.continuation_key, tuple(branches)), emitted

        output: list[SourceItem] = []
        if state.physical_line:
            state, emitted = feed_line(state, state.physical_line)
            output.extend(emitted)
            state = replace(state, physical_line=())
        result = state.normalizer.finish()
        lines = result.lines
        if state.pending_prefix is not None:
            prefix = state.pending_prefix
            if lines:
                first, *remaining = lines
                lines = (MappedFreeLogicalLine(
                    prefix.text + first.text,
                    (*prefix.character_sources, *first.character_sources)),
                    *remaining)
            else:
                lines = (MappedFreeLogicalLine(
                    prefix.text + "\n", (*prefix.character_sources, None)),)
            state = replace(state, pending_prefix=None)
        output.extend(item for line in lines for item in line_items(line))
        return state, tuple(output)

    width_cache: dict[tuple[int, int], tuple[int, ...]] = {}
    width_sequences: dict[int, tuple[_NormalizationInputItem, ...]] = {}

    def remaining_physical_widths(
        sequence: tuple[_NormalizationInputItem, ...], following: int,
    ) -> tuple[int, ...]:
        """Memoized suffix bounds over DAG edges, never configuration paths."""
        key = (id(sequence), following)
        cached = width_cache.get(key)
        if cached is not None:
            return cached
        width_sequences[id(sequence)] = sequence
        bounds = [following]
        width = following
        for item in reversed(sequence):
            if isinstance(item, SourceToken):
                prefix = item.spelling.split("\n", 1)[0].split("\r", 1)[0]
                if len(prefix) != len(item.spelling):
                    width = 0
                # This suffix bound is consumed only after a proven code
                # comma (column >= 7). Tabs there occupy one column under
                # both existing compiler modes; the initial field is handled
                # by _expand_fixed_form_tabs on the complete physical prefix.
                width += len(prefix)
            elif isinstance(item, SourceChoice):
                width = max((remaining_physical_widths(
                    cast(tuple[_NormalizationInputItem, ...], alternative.items), width)[0]
                             for alternative in item.alternatives), default=width)
            else:
                width = 73
            width = min(width, 73)
            bounds.append(width)
        result = tuple(reversed(bounds))
        width_cache[key] = result
        return result

    def partial_boundary_lines(
        cursor: _NormalizationCursor, remaining_width: int,
    ) -> tuple[MappedFixedLogicalLine | MappedFreeLogicalLine, ...]:
        if not cursor.physical_line or cursor.pending_prefix is not None:
            return ()
        raw = "".join(token.spelling for token in cursor.physical_line)
        normalizer = cursor.normalizer
        fixed = isinstance(normalizer, FixedFormNormalizerState)
        if (raw.lstrip().startswith(("!", "#"))
                or fixed and not cursor.physical_fragment and raw.startswith(("C", "c", "*"))
                or _strip_inline_comment(raw) != raw):
            return ()
        if fixed and not cursor.physical_fragment:
            columns = len(_expand_fixed_form_tabs(raw, normalizer.fc))
            if columns + remaining_width > 72:
                return ()
        physical = cursor.physical_line
        if cursor.physical_fragment and fixed:
            anchor = physical[0]
            physical = (SourceToken("      ", anchor.origin, anchor.macro_epoch), *physical)
        if isinstance(normalizer, FixedFormNormalizerState):
            lines = normalizer.feed(physical)._flush_pending()
        else:
            # This is not a physical EOL. A synthetic continuation suffix
            # uses the existing feeder without misreading a leading '&' as
            # the end-of-line continuation marker at this partial position.
            anchor = physical[-1]
            preview = normalizer.feed((*physical, SourceToken(
                " &", anchor.origin, anchor.macro_epoch)))
            lines = (*preview.completed_lines, MappedFreeLogicalLine(
                preview.pending_text + "\n", (*preview.pending_sources, None)))
        if not lines or not lines[-1].text.endswith("\n"):
            return ()
        tokens = FortranLexer(lines[-1].text, free_format=not fixed).tokenize()
        significant = [token for token in tokens
                       if token.kind not in (TokenKind.EOL, TokenKind.EOF)]
        if (not significant or significant[-1].kind is not TokenKind.DELIMITER
                or significant[-1].value != ","):
            return ()
        return lines

    def factor_partial_boundary(
        state: _NormalizationState, remaining_width: int,
    ) -> tuple[_NormalizationState, tuple[SourceItem, ...]]:
        if isinstance(state, _ForkedNormalizationCursor):
            # Every arm must establish the same safe lexical/physical state.
            def safe(value: _NormalizationState) -> bool:
                if isinstance(value, _ForkedNormalizationCursor):
                    return bool(value.alternatives) and all(safe(branch.state)
                                                            for branch in value.alternatives)
                return bool(partial_boundary_lines(value, remaining_width))
            if not safe(state):
                return state, ()
            branches: list[_NormalizationBranch] = []
            outputs: list[tuple[SourceItem, ...]] = []
            for branch in state.alternatives:
                child, emitted = factor_partial_boundary(branch.state, remaining_width)
                branches.append(_NormalizationBranch(branch.arm_id, branch.guard, child))
                outputs.append(emitted)
            return collapse(state.continuation_key, tuple(branches)), factor_branch_outputs(
                tuple(branches), tuple(outputs), state.continuation_key)
        lines = partial_boundary_lines(state, remaining_width)
        if not lines:
            return state, ()
        last = lines[-1]
        prefix = MappedFreeLogicalLine(last.text[:-1], last.character_sources[:-1])
        emitted = tuple(item for line in (*lines[:-1], prefix) for item in line_items(line))
        normalizer = state.normalizer
        if isinstance(normalizer, FixedFormNormalizerState):
            reset = replace(normalizer, pending_lines=(), completed_lines=(),
                            continuation_prefix_emitted=True)
        else:
            reset = replace(normalizer, pending_text="", pending_sources=(), completed_lines=())
        return replace(state, normalizer=reset, physical_line=(), physical_fragment=True), emitted

    def can_factor_choice_boundary(state: _NormalizationState) -> bool:
        if isinstance(state, _ForkedNormalizationCursor):
            return bool(state.alternatives) and all(
                can_factor_choice_boundary(branch.state)
                for branch in state.alternatives)
        if state.physical_line or state.pending_prefix is not None:
            return False
        normalizer = state.normalizer
        if normalizer.completed_lines:
            return False
        if isinstance(normalizer, FreeFormNormalizerState):
            pending = normalizer.pending_text
            if not pending:
                return False
            free_format = True
        else:
            logical_lines = normalizer._flush_pending()
            if (len(logical_lines) != 1
                    or not logical_lines[0].text.endswith("\n")):
                return False
            pending = logical_lines[0].text[:-1]
            if not pending:
                return False
            free_format = False
        tokens = FortranLexer(pending + "\n", free_format=free_format).tokenize()
        significant = [token for token in tokens
                       if token.kind not in (TokenKind.EOL, TokenKind.EOF)]
        return bool(significant and significant[-1].kind is TokenKind.DELIMITER
                    and significant[-1].value == ",")

    def factor_choice_boundary(
        state: _NormalizationState,
    ) -> tuple[_NormalizationState, tuple[SourceItem, ...]]:
        """Emit a complete comma-delimited list prefix before the next choice.

        A trailing comma is a Fortran token boundary, so a CPP choice there
        cannot change the lexeme on either side. Emitting the guarded prefix
        lets independent subsequent choices share one normalizer cursor rather
        than multiplying earlier guard paths.
        """
        if not can_factor_choice_boundary(state):
            return state, ()
        if isinstance(state, _ForkedNormalizationCursor):
            branches: list[_NormalizationBranch] = []
            outputs: list[tuple[SourceItem, ...]] = []
            for branch in state.alternatives:
                child_state, child_output = factor_choice_boundary(branch.state)
                branches.append(_NormalizationBranch(
                    branch.arm_id, branch.guard, child_state))
                outputs.append(child_output)
            emitted = factor_branch_outputs(
                tuple(branches), tuple(outputs), state.continuation_key)
            return collapse(state.continuation_key, tuple(branches)), emitted

        normalizer = state.normalizer
        # This is a token-boundary cut, not a physical/logical line ending.
        # Keep the unfinished list open so the parser can continue it with
        # the selected arm and the following shared suffix.
        if isinstance(normalizer, FreeFormNormalizerState):
            line = MappedFreeLogicalLine(
                normalizer.pending_text, normalizer.pending_sources)
            emitted = line_items(line)
            reset = replace(normalizer, pending_text="", pending_sources=(),
                            completed_lines=())
        else:
            logical_line, = normalizer._flush_pending()
            # The fixed-form physical line ends here, but its continuation
            # belongs to the selected dummy-list arm. Emit the mapped token
            # prefix without the normalizer's synthetic logical EOL.
            prefix = MappedFixedLogicalLine(
                logical_line.text[:-1], logical_line.character_sources[:-1])
            emitted = line_items(prefix)
            reset = replace(normalizer, pending_lines=(), completed_lines=(),
                            continuation_prefix_emitted=True)
        return replace(state, normalizer=reset), emitted

    def normalize_sequence(
        sequence: tuple[_NormalizationInputItem, ...], state: _NormalizationState,
        following_width: int = 0,
    ) -> tuple[tuple[SourceItem, ...], _NormalizationState]:
        output: list[SourceItem] = []
        widths = remaining_physical_widths(sequence, following_width)
        for position, item in enumerate(sequence):
            if isinstance(item, SourceToken):
                state, emitted = feed_token(state, item)
                output.extend(emitted)
                continue
            if isinstance(item, _IncludeBoundary):
                state, emitted = apply_include_boundary(state, item)
                output.extend(emitted)
                continue
            if not isinstance(item, SourceChoice):
                output.append(item)
                continue
            remaining_width = widths[position]
            state, partial_output = factor_partial_boundary(state, remaining_width)
            output.extend(partial_output)
            state, boundary_output = factor_choice_boundary(state)
            output.extend(boundary_output)
            if isinstance(state, _ForkedNormalizationCursor):
                branch_outputs: list[tuple[SourceItem, ...]] = []
                branches: list[_NormalizationBranch] = []
                for branch in state.alternatives:
                    child_items, child_state = normalize_sequence(
                        (item,), branch.state, widths[position + 1])
                    branch_outputs.append(child_items)
                    branches.append(_NormalizationBranch(
                        branch.arm_id, branch.guard, child_state))
                output.extend(factor_branch_outputs(
                    tuple(branches), tuple(branch_outputs),
                    state.continuation_key))
                state = collapse(state.continuation_key, tuple(branches))
                continue

            alternatives: list[SourceAlternative] = []
            branches = []
            for alternative in item.alternatives:
                branch_guard = arena.and_(state.guard, alternative.guard)
                branch_state = fork(state, alternative.guard)
                branch_items, branch_state = normalize_sequence(
                    cast(tuple[_NormalizationInputItem, ...],
                         alternative.items), branch_state, widths[position + 1])
                alternatives.append(SourceAlternative(
                    alternative.arm_id, branch_guard, branch_items))
                branches.append(_NormalizationBranch(
                    alternative.arm_id, branch_guard, branch_state))
            state = collapse(item.continuation_key, tuple(branches))
            if (not isinstance(state, _ForkedNormalizationCursor)
                    or any(alternative.items for alternative in alternatives)):
                output.extend(factor_branch_outputs(
                    tuple(branches),
                    tuple(alternative.items for alternative in alternatives),
                    item.continuation_key))
        return tuple(output), state

    output, state = normalize_sequence(items, initial_state(arena.true()))
    state, final_output = finish_state(state)
    def validate_state(value: _NormalizationState) -> None:
        if isinstance(value, _ForkedNormalizationCursor):
            for branch in value.alternatives:
                validate_state(branch.state)
        elif value.include_stack:
            raise ValueError("source normalization ended inside an include")

    def validate_items(values: tuple[SourceItem, ...]) -> None:
        for value in values:
            if isinstance(value, _IncludeBoundary):
                raise ValueError("internal include boundary escaped normalization")
            if isinstance(value, SourceChoice):
                for alternative in value.alternatives:
                    validate_items(alternative.items)

    validate_state(state)
    validate_items((*output, *final_output))
    return (*output, *final_output)

def _token_dag_from_events(
    events: tuple[SourceEvent | _IncludeBoundary, ...],
    snapshots: dict[MacroEpochID, MacroEpochSnapshot] | None = None,
    diagnostics: list[SourceMacroCandidateDiagnostic] | None = None,
    candidate_names: set[str] | None = None,
    candidate_universe_complete: bool = False,
    arena: GuardArena | None = None,
    invocations: list[SourceMacroInvocation] | None = None,
) -> tuple[_NormalizationInputItem, ...]:
    if arena is None:
        raise ValueError("token-DAG construction requires an authoritative GuardArena")
    output: list[_NormalizationInputItem] = []
    output_stack: list[list[_NormalizationInputItem]] = [output]
    choice_stack: list[dict[str, object]] = []
    directive_origins = {
        event.origin for event in events if isinstance(event, SourceEvent)
        if isinstance(event.payload, (SourceMacroDefineEvent,
                                      SourceMacroUndefEvent,
                                      SourceIncludeEvent))
    }

    def finish_arm(frame: dict[str, object]) -> None:
        arm_id = frame.get("arm_id")
        if not isinstance(arm_id, ArmID):
            return
        alternatives = frame["alternatives"]
        assert isinstance(alternatives, list)
        items = output_stack[-1]
        guard = frame["guard"]
        if not isinstance(guard, GuardID):
            raise TypeError("conditional alternative is missing a GuardID")
        alternatives.append(SourceAlternative(
            arm_id, guard, cast(tuple[SourceItem, ...], tuple(items))))
        items.clear()

    for event in events:
        if isinstance(event, _IncludeBoundary):
            output_stack[-1].append(event)
            continue
        payload = event.payload
        if isinstance(payload, SourceConditionalArmEvent):
            if payload.kind is ConditionalArmKind.IF:
                frame: dict[str, object] = {
                    "origin": payload.arm_id.conditional_origin,
                    "alternatives": [],
                    "arm_id": payload.arm_id,
                    "guard": event.guard,
                    "source_guard": event.guard,
                }
                choice_stack.append(frame)
                output_stack.append([])
            else:
                if not choice_stack:
                    raise ValueError("conditional arm has no opening #if")
                frame = choice_stack[-1]
                finish_arm(frame)
                frame["arm_id"] = payload.arm_id
                frame["guard"] = event.guard
            continue
        if isinstance(payload, SourceConditionalEndEvent):
            if not choice_stack:
                raise ValueError("conditional end has no opening #if")
            frame = choice_stack.pop()
            finish_arm(frame)
            branch_items = output_stack.pop()
            assert not branch_items
            parent_items = output_stack[-1]
            alternatives = frame["alternatives"]
            assert isinstance(alternatives, list)
            origin = frame["origin"]
            source_guard = arena.or_(*(alternative.guard
                                       for alternative in alternatives))
            parent_items.append(SourceChoice(
                tuple(alternatives),
                ("after-conditional", *_identity_key(origin)),
                source_guard,
            ))
            continue
        if not isinstance(payload, SourceTextEvent):
            continue
        if event.origin in directive_origins:
            continue
        tokens = payload.tokens
        first = next((token.spelling.strip() for token in tokens
                      if token.spelling.strip()), "")
        if first.startswith("#"):
            continue
        if snapshots is None:
            output_stack[-1].extend(tokens)
        else:
            output_stack[-1].extend(_expand_macro_tokens(
                tokens, event.guard, snapshots.get(event.macro_epoch),
                diagnostics, candidate_names,
                candidate_universe_complete, arena, invocations,
                SourceMacroInvocationRoot(event.origin)))

    if choice_stack:
        raise ValueError("unterminated conditional source group")
    return tuple(output)


def _macro_call(tokens_to_scan: tuple[SourceToken, ...], start: int
           ) -> tuple[int, tuple[tuple[SourceToken, ...], ...]] | None:
    opening = start
    while opening < len(tokens_to_scan) and tokens_to_scan[opening].spelling.isspace():
        opening += 1
    if opening >= len(tokens_to_scan) or tokens_to_scan[opening].spelling != "(":
        return None
    arguments: list[list[SourceToken]] = [[]]
    depth = 0
    for position in range(opening, len(tokens_to_scan)):
        token = tokens_to_scan[position]
        spelling = token.spelling
        if spelling == "(":
            depth += 1
            if depth > 1:
                arguments[-1].append(token)
        elif spelling == ")":
            depth -= 1
            if depth == 0:
                if (len(arguments) == 1
                        and not "".join(t.spelling for t in arguments[0]).strip()):
                    arguments.clear()
                return position + 1, tuple(tuple(arg) for arg in arguments)
            arguments[-1].append(token)
        elif spelling == "," and depth == 1:
            arguments.append([])
        else:
            arguments[-1].append(token)
    return None

@dataclass(frozen=True, slots=True)
class _MacroBindingReplacement:
    tokens: tuple[SourceToken, ...]
    consumed: int
    diagnostic: tuple[str, str] = ("", "")


def macro_binding_replacement(
    items: tuple[SourceToken, ...], index: int,
    value: MacroBindingValue, ordinal: int,
) -> _MacroBindingReplacement | None:
    """Expand one canonical epoch binding; never rescan or select a macro world."""
    token = items[index]
    diagnostic = ("", "")
    if isinstance(value, (UndefinedMacroValue, ExternalMacroUndefinedValue,
                          UnknownMacroValue)):
        return _MacroBindingReplacement((token,), index + 1)
    if value.form is MacroForm.FUNCTION:
        call = _macro_call(items, index + 1)
        if call is None:
            return None
        consumed, actuals = call
        parameters = (
            tuple(parameter.spelling for parameter in value.parameters
                  if re.fullmatch(r"[A-Za-z_]\w*", parameter.spelling))
            if isinstance(value, SourceMacroDefinitionValue)
            else value.parameter_names)
        if len(parameters) != len(actuals):
            replacement = (token,)
            diagnostic = ("SOURCE_MACRO_ARGUMENT_MISMATCH",
                          "function-like macro candidate and invocation have different arity")
        else:
            parts = (value.replacement if isinstance(value, SourceMacroDefinitionValue)
                     else tuple(SourceToken(part, token.origin, token.macro_epoch)
                                for part in value.replacement_tokens))
            try:
                replacement = _substitute_function_macro(
                    parts, dict(zip(parameters, actuals, strict=True)), token)
            except _MacroReplacementError as exc:
                replacement = (token,)
                diagnostic = ("SOURCE_MACRO_REPLACEMENT_INVALID", str(exc))
    else:
        replacement = (value.replacement if isinstance(value, SourceMacroDefinitionValue)
                       else tuple(SourceToken(part, token.origin, token.macro_epoch)
                                  for part in value.replacement_tokens))
        consumed = index + 1
    expansion_key = (_identity_key(value.origin)
                     if isinstance(value, SourceMacroDefinitionValue)
                     else _identity_key(value.candidate_id))
    replacement = tuple(_macro_expansion_token(
        part, token, token.spelling, ordinal, expansion_key)
                        for part in replacement)
    return _MacroBindingReplacement(replacement, consumed, diagnostic)


def _expand_macro_tokens(
    tokens: tuple[SourceToken, ...], guard: GuardID,
    snapshot: MacroEpochSnapshot | None,
    diagnostics: list[SourceMacroCandidateDiagnostic] | None = None,
    candidate_names: set[str] | None = None,
    candidate_universe_complete: bool = False,
    arena: GuardArena | None = None,
    invocations: list[SourceMacroInvocation] | None = None,
    context: SourceMacroInvocationRoot | MacroExpansionArmID | None = None,
) -> tuple[SourceItem, ...]:
    """Expand guarded macro definitions without selecting a build variant."""
    if snapshot is None:
        return tokens
    if arena is None:
        raise ValueError("macro expansion requires the token-DAG GuardArena")
    slots = {slot.name: slot.bindings for slot in snapshot.slots}
    candidate_names = candidate_names or set()


    def expand(items: tuple[SourceToken, ...], stack: tuple[str, ...],
               active_guard: GuardID, depth: int,
               scan_context: SourceMacroInvocationRoot | MacroExpansionArmID,
               offset: int = 0) -> tuple[SourceItem, ...]:
        if depth > 128:
            if diagnostics is not None and items:
                diagnostics.append(SourceMacroCandidateDiagnostic(
                    items[0].origin, active_guard, stack[-1] if stack else "",
                    "SOURCE_MACRO_EXPANSION_DEPTH",
                    "macro rescan exceeded the bounded expansion depth"))
            return items
        for index, token in enumerate(items):
            if not re.fullmatch(r"[A-Za-z_]\w*", token.spelling):
                continue
            bindings = slots.get(token.spelling)
            if not bindings:
                if (not candidate_universe_complete
                        and _is_declaration_prefix_macro(items, index)
                        and diagnostics is not None):
                    diagnostic = SourceMacroCandidateDiagnostic(
                        token.origin, active_guard, token.spelling,
                        "SOURCE_MACRO_CANDIDATE_INPUT_MISSING",
                        "an identifier occupies a declaration-prefix macro position, but the external macro candidate universe is absent or incomplete",
                    )
                    if diagnostic not in diagnostics:
                        diagnostics.append(diagnostic)
                continue
            if token.spelling in stack:
                if diagnostics is not None:
                    diagnostics.append(SourceMacroCandidateDiagnostic(
                        token.origin, active_guard, token.spelling,
                        "SOURCE_MACRO_RECURSIVE_EXPANSION",
                        "recursive macro token is disabled by the expansion stack and remains unexpanded"))
                continue
            alternatives: list[tuple[SourceAlternative, int]] = []
            for ordinal, binding in enumerate(bindings):
                branch_guard = arena.and_(active_guard, binding.guard)
                if arena.satisfiable(branch_guard) is Proof.NO:
                    continue
                value = binding.value
                projected = macro_binding_replacement(items, index, value, ordinal)
                if projected is None:
                    continue
                if not alternatives and invocations is not None:
                    if context is None:
                        raise ValueError("macro invocation has no source context")
                    invocation = SourceMacroInvocation(
                        token.origin, token.spelling, scan_context, offset + index)
                    invocations.append(invocation)
                replacement, consumed = projected.tokens, projected.consumed
                if projected.diagnostic[0] and diagnostics is not None:
                    diagnostics.append(SourceMacroCandidateDiagnostic(
                        token.origin, branch_guard, token.spelling,
                        *projected.diagnostic))
                if (isinstance(value, UnknownMacroValue)
                        and token.spelling in candidate_names
                        and not candidate_universe_complete
                        and diagnostics is not None):
                    diagnostic = SourceMacroCandidateDiagnostic(
                        token.origin, branch_guard, token.spelling,
                        "SOURCE_MACRO_CANDIDATES_INCOMPLETE",
                        "compile metadata lists candidate definitions but does not declare a complete macro universe")
                    if diagnostic not in diagnostics:
                        diagnostics.append(diagnostic)
                if isinstance(value, (
                        UndefinedMacroValue, ExternalMacroUndefinedValue,
                        UnknownMacroValue)):
                    nested_replacement: tuple[SourceItem, ...] = replacement
                else:
                    nested_replacement = expand(
                        replacement, (*stack, token.spelling), branch_guard,
                        depth + 1, MacroExpansionArmID(
                            token.origin, token.macro_epoch, token.spelling, ordinal))
                alternatives.append((SourceAlternative(
                    MacroExpansionArmID(
                        token.origin, token.macro_epoch, token.spelling, ordinal),
                    branch_guard, nested_replacement), consumed))
            if not alternatives:
                continue
            continuation_position = max(consumed for _alternative, consumed in alternatives)
            completed_alternatives = tuple(
                SourceAlternative(
                    alternative.arm_id,
                    alternative.guard,
                    (*alternative.items,
                     *items[consumed:continuation_position]),
                )
                for alternative, consumed in alternatives
            )
            suffix = expand(tuple(items[continuation_position:]), stack,
                            active_guard, depth + 1, scan_context,
                            offset + continuation_position)
            if (len(completed_alternatives) == 1
                    and completed_alternatives[0].guard == active_guard):
                return (*items[:index], *completed_alternatives[0].items, *suffix)
            choice = SourceChoice(
                completed_alternatives,
                macro_expansion_choice_key(token.origin, token.spelling),
                arena.or_(*(alternative.guard
                            for alternative in completed_alternatives)))
            return (*items[:index], choice, *suffix)
        return items

    if context is None:
        raise ValueError("macro rescan has no source event context")
    return expand(tokens, (), guard, 0, context)


_NON_MACRO_DECLARATION_PREFIXES = frozenset({
    "integer", "real", "logical", "character", "complex", "type",
    "class", "procedure", "double",
})


def _is_declaration_prefix_macro(tokens: tuple[SourceToken, ...], index: int) -> bool:
    """Recognize the bounded `DECL :: name` syntax-macro position.

    This deliberately does not classify arbitrary uppercase identifiers as
    missing macros. Other grammar positions are owned by the parser-stage
    syntax-macro diagnostic once the guarded parser consumes the token DAG.
    """
    token = tokens[index]
    if token.spelling.lower() in _NON_MACRO_DECLARATION_PREFIXES:
        return False
    before = index - 1
    while before >= 0 and tokens[before].spelling.isspace():
        before -= 1
    if before >= 0 and tokens[before].origin.source_span.start_line == token.origin.source_span.start_line:
        return False
    after = index + 1
    while after < len(tokens) and tokens[after].spelling.isspace():
        after += 1
    return after < len(tokens) and tokens[after].spelling == "::"


def _macro_expansion_token(
    token: SourceToken, invocation: SourceToken, macro_name: str,
    alternative_ordinal: int, definition_key: tuple[str | int, ...],
) -> SourceToken:
    invocation_origin = invocation.origin
    expansion = ExpansionID(
        invocation_origin.expansion_id,
        ("macro", *definition_key, macro_name,
         *_identity_key(invocation_origin)),
        alternative_ordinal,
    )
    origin = OriginID(token.origin.file_id, token.origin.source_span, expansion)
    return SourceToken(token.spelling, origin, invocation.macro_epoch)


def _substitute_function_macro(
    replacement: tuple[SourceToken, ...],
    arguments: dict[str, tuple[SourceToken, ...]],
    invocation: SourceToken,
) -> tuple[SourceToken, ...]:
    """Apply # and ## before the ordinary recursive macro rescan."""
    placemarker = "\x00macro-placemarker"
    substituted: list[SourceToken] = []
    index = 0
    while index < len(replacement):
        token = replacement[index]
        if token.spelling == "#":
            parameter_index = index + 1
            while (parameter_index < len(replacement)
                   and replacement[parameter_index].spelling.isspace()):
                parameter_index += 1
            if parameter_index >= len(replacement):
                raise _MacroReplacementError("# has no following macro parameter")
            parameter = replacement[parameter_index].spelling
            actual = arguments.get(parameter)
            if actual is None:
                raise _MacroReplacementError(
                    "# operand is not a parameter of this function-like macro")
            raw = "".join(part.spelling for part in actual).strip()
            raw = re.sub(r"\s+", " ", raw)
            escaped = raw.replace("\\", "\\\\").replace('"', '\\"')
            substituted.append(SourceToken(
                f'"{escaped}"', token.origin, invocation.macro_epoch))
            index = parameter_index + 1
            continue
        if token.spelling in arguments:
            actual = arguments[token.spelling]
            previous = index - 1
            while previous >= 0 and replacement[previous].spelling.isspace():
                previous -= 1
            following = index + 1
            while (following < len(replacement)
                   and replacement[following].spelling.isspace()):
                following += 1
            adjacent_to_paste = (
                previous >= 0 and replacement[previous].spelling == "##"
            ) or (
                following < len(replacement)
                and replacement[following].spelling == "##"
            )
            if not actual and adjacent_to_paste:
                substituted.append(SourceToken(
                    placemarker, token.origin, invocation.macro_epoch))
            else:
                substituted.extend(actual)
        else:
            substituted.append(token)
        index += 1

    paste_positions = [i for i, token in enumerate(substituted)
                       if token.spelling == "##"]
    while paste_positions:
        paste = paste_positions[0]
        left = paste - 1
        while left >= 0 and substituted[left].spelling.isspace():
            left -= 1
        right = paste + 1
        while right < len(substituted) and substituted[right].spelling.isspace():
            right += 1
        if left < 0 or right >= len(substituted):
            raise _MacroReplacementError("## must have a token on both sides")
        left_spelling = substituted[left].spelling
        right_spelling = substituted[right].spelling
        if left_spelling == placemarker and right_spelling == placemarker:
            spelling = placemarker
        elif left_spelling == placemarker:
            spelling = right_spelling
        elif right_spelling == placemarker:
            spelling = left_spelling
        else:
            spelling = left_spelling + right_spelling
        pasted_tokens = tuple(part for part, _start, _end in _lexemes(spelling)
                              if not part.isspace())
        if (spelling != placemarker
                and (len(pasted_tokens) != 1 or pasted_tokens[0] != spelling)):
            raise _MacroReplacementError(
                f"## does not form exactly one preprocessing token: {spelling!r}")
        pasted = SourceToken(spelling, substituted[left].origin,
                             invocation.macro_epoch)
        substituted[left:right + 1] = [pasted]
        paste_positions = [i for i, token in enumerate(substituted)
                           if token.spelling == "##"]
    return tuple(token for token in substituted if token.spelling != placemarker)
