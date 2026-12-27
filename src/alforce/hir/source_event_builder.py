"""Build the lossless, typed source-event slice used by branch-aware R1."""

from __future__ import annotations

from datetime import datetime, timezone
import os
import re
import hashlib
from dataclasses import dataclass, replace
from typing import Callable, cast

from alforce.hir.semantic_values import (
    ExpansionID, FileID, GuardID, OriginID, SourceID, SourceSpan,
)
from alforce.hir.guards import GuardArena
from alforce.hir.source_epochs import SourceMacroEnvironmentIndex
from alforce.hir.source_normalization import (
    FixedFormNormalizerState, FreeFormNormalizerState,
    MappedFixedLogicalLine, MappedFreeLogicalLine, _BANG_DIRECTIVE,
    _is_cpp_directive, _is_fixed_format, _expand_fixed_form_tabs,
    _is_inside_hollerith, _is_inside_string, _strip_inline_comment,
    _in_spans, block_comment_spans, comment_free_spans,
    line_has_comment_syntax,
)
from alforce.lexer.lexer import FortranLexer, TokenKind, omp_directive
from alforce.hir.source_model import (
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
    SourceMacroInvocation, SourceMacroInvocationRoot, SourceExpansionEntry,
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
    SourceNormalizationConfig, SourceTokenProducerKind, SourceForm,
    SourceItem,
    UndefinedMacroValue,
    UnknownMacroValue,
)


_LEXEME = re.compile(
    r"\s+|(?:[A-Za-z_]\w*)|(?:\d+(?:\.\d*)?(?:[EeDd][+-]?\d+)?)"
    r"|(?:'(?:(?:'')|[^'])*'|\"(?:(?:\"\")|[^\"])*\")"
    r"|(?:##|&&|\|\||<<|>>|<=|>=|==|!=|->|::)"
    r"|(?:-{3,}|\*{3,}|={3,}|~{3,})|.",
    re.DOTALL,
)
_IDENT_RE = re.compile(r"[A-Za-z_]\w*")
_C_CODE_LINE = re.compile(
    r"^[cC][ \t]*(?:=|\(|%|,|::|=>)|^[cC][ \t]+(?:\+|\-|/|\*|\))"
)
_SOURCE_FORM_DIRECTIVE = re.compile(r"^\s*!\s*dir\$\s*(fixed|free)\s*$", re.I)
_DEFINE = re.compile(r"^\s*#\s*define\s+([A-Za-z_]\w*)(\(([^)]*)\))?(.*)$")
_UNDEF = re.compile(r"^\s*#\s*undef\s+([A-Za-z_]\w*)\b")
_PRAGMA_PUSH_MACRO = re.compile(r'^\s*#\s*pragma\s+push_macro\s*\(\s*"([A-Za-z_]\w*)"\s*\)')
_PRAGMA_POP_MACRO = re.compile(r'^\s*#\s*pragma\s+pop_macro\s*\(\s*"([A-Za-z_]\w*)"\s*\)')
_CONDITIONAL = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)$", re.I)


class _MacroReplacementError(ValueError):
    pass


# A synthesized paste operator, distinct from a literal ``##``: traditional
# cpp resolves the ``a/**/b`` paste idiom but passes a literal ``##`` through
# unchanged in an object-like macro (measured with ``gcc -E
# -traditional-cpp``).  Keeping the sentinel distinct lets object-like
# expansion resolve only the idiom and leave a literal ``##`` alone.
_COMMENT_PASTE = "\x00comment-paste"


def _file_id(path: str) -> FileID:
    # The source path identifies a file; generated/output paths never enter IDs.
    return FileID((os.path.normcase(os.path.realpath(path)),))


def _identity_key(value: object) -> tuple[str | int, ...]:
    if isinstance(value, OriginID):
        return value.identity_key()
    if isinstance(value, MacroEpochID):
        if value.predecessor is None:
            return ("macro-epoch", *value.event_origin.identity_key(), "root")
        return (
            "macro-epoch",
            *value.event_origin.identity_key(),
            "anchor",
            *value.predecessor.root_origin.identity_key(),
            value.predecessor.ordinal,
        )
    return (repr(value),)


def _origin(file_id: FileID, expansion: ExpansionID, line: int,
            start: int, end: int) -> OriginID:
    return OriginID(file_id, SourceSpan(line, start, line, end), expansion)


def _command_macros(
    operations: tuple[str, ...],
) -> dict[str, tuple[bool, MacroForm, tuple[str, ...], tuple[str, ...]]]:
    """Resolve ordered -D/-U operations before the first source token."""
    operation_re = re.compile(
        r"^-([DU])([A-Za-z_]\w*)(?:\(([^)]*)\))?(?:=(.*))?$", re.DOTALL)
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
    return final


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
    for set_index, candidate_set in enumerate(candidate_sets):
        operations = candidate_set.operations
        selector = candidate_set.selector_guard
        final = _command_macros(operations)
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


def _replacement_tokens(
    text: str, file_id: FileID, expansion: ExpansionID,
    line_number: int, epoch: MacroEpochID,
) -> tuple[SourceToken, ...]:
    """Lex a ``#define`` replacement list after translation-phase-3 removal.

    C11 6.4/3 removes block comments before directives are processed; flang's
    ``Preprocessing.md`` states the same for replacement lists ("old style C
    comments are ignored in directives and removed from the bodies of macro
    definitions").  Storing the comment text is what leaked PRIMA's
    ``300 /* 1MB > 10^5*DOUBLE ... */`` into expansion sites, where the prose
    re-lexed as Fortran.

    gfortran's ``-cpp`` runs cpp in traditional mode, which also keeps the
    old ``/**/`` token-paste idiom working.  Traditional cpp does NOT fuse at
    definition time: it tokenizes ``x/**/y`` as ``x``, comment, ``y`` so that
    ``x`` and ``y`` still bind as macro parameters, and pastes only when the
    macro is expanded (measured with ``gcc -E -traditional-cpp``:
    ``#define P1(x,y) x/**/y`` with ``P1(foo,bar)`` yields ``foobar``).

    So this function drops each comment but, where a comment sits directly
    between two word tokens (no blank on either side, both sides
    identifier/number characters), emits the ``##`` operator that this layer
    already resolves after parameter substitution
    (``_apply_token_pastes``).  A comment with a blank on either side, or
    between non-word neighbours (``f(/**/x)``), is simply removed — the
    surviving tokens stay separate, which is what gfortran produces.

    Each code segment is lexed on its own (offsets shifted back to the full
    replacement text), so an apostrophe inside the comment prose can never
    be mistaken for the start of a character literal.
    """
    spans, _ends_in_block = block_comment_spans(text)
    if not spans:
        return _tokens(text, file_id, expansion, line_number, epoch)

    def segment_tokens(start: int, end: int) -> tuple[SourceToken, ...]:
        return tuple(
            SourceToken(spelling,
                        _origin(file_id, expansion, line_number,
                                start + lexeme_start, start + lexeme_end),
                        epoch)
            for spelling, lexeme_start, lexeme_end
            in _lexemes(text[start:end])
        )

    segments: list[tuple[int, int]] = []
    cursor = 0
    for span_start, span_stop in spans:
        segments.append((cursor, span_start))
        cursor = span_stop
    segments.append((cursor, len(text)))

    result: list[SourceToken] = []
    previous_last: SourceToken | None = None
    for segment_start, segment_end in segments:
        tokens = segment_tokens(segment_start, segment_end)
        if (previous_last is not None and tokens
                and _word_pastes(previous_last.spelling, tokens[0].spelling)):
            result.append(SourceToken(_COMMENT_PASTE, previous_last.origin, epoch))
        result.extend(tokens)
        if tokens:
            previous_last = tokens[-1]
    return tuple(result)


def _word_pastes(left: str, right: str) -> bool:
    """True when deleting a comment between *left* and *right* fuses them.

    Traditional cpp pastes only a token boundary that can still form one
    preprocessing token — an identifier or number character on each side.
    ``wrap_``/``P`` pastes, ``(``/``x`` does not.
    """
    return (bool(left) and bool(right)
            and (left[-1].isalnum() or left[-1] == "_")
            and (right[0].isalnum() or right[0] == "_"))


def _line_tokens(
    line_text: str, file_id: FileID, expansion: ExpansionID,
    line_number: int, epoch: MacroEpochID, *, allow_comment_coalesce: bool,
    prev_continued: bool = False,
    fixed_form: bool = False,
) -> tuple[SourceToken, ...]:
    if allow_comment_coalesce:
        body = line_text.rstrip("\r\n")
        stripped = body.lstrip()
        is_pure_bang = stripped.startswith("!") and _BANG_DIRECTIVE.match(stripped) is None
        is_col1_star = (
            (fixed_form or not prev_continued)
            and body.startswith("*")
            and not body.startswith("*$")
        )
        is_col1_c = (
            len(body) >= 1
            and body[0] in ("c", "C")
            and (
                (fixed_form and body[:2] not in ("c$", "C$"))
                or (
                    not prev_continued
                    and (
                        len(body) == 1
                        or (body[1] in " \t-*=!+#/" and _C_CODE_LINE.match(body) is None)
                    )
                )
            )
        )
        if is_pure_bang or is_col1_star or is_col1_c:
            eol = line_text[len(body):]
            out: list[SourceToken] = []
            if body:
                out.append(SourceToken(
                    body,
                    _origin(file_id, expansion, line_number, 1, len(body) + 1),
                    epoch,
                ))
            if eol:
                eol_start = len(body) + 1
                out.append(SourceToken(
                    eol,
                    _origin(file_id, expansion, line_number, eol_start, eol_start + len(eol)),
                    epoch,
                ))
            return tuple(out)
    return _tokens(line_text, file_id, expansion, line_number, epoch)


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
    epoch_ids = [epoch]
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

    prev_continued = False
    for line_number, line in enumerate(lines, 1):
        payload: SourceEventPayload
        body = line.rstrip("\r\n")
        directive_match = _CONDITIONAL.match(body) if body.lstrip().startswith("#") else None
        origin = _origin(file_id, expansion, line_number, 1, max(1, len(body) + 1))
        origins.append(origin)
        if directive_match:
            prev_continued = False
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
            repl = _replacement_tokens(
                (replacement or "").lstrip(), file_id, expansion, line_number,
                epoch)
            payload = SourceMacroDefineEvent(name, form, parameters, repl)
            events.append(SourceEvent(origin, active_guard(), epoch, payload))
            append_source_text(line, line_number, active_guard())
            epoch = MacroEpochID(origin, epoch.anchor)
            epoch_ids.append(epoch)
            continue

        undef_match = _UNDEF.match(body)
        if undef_match:
            payload = SourceMacroUndefEvent(undef_match.group(1))
            events.append(SourceEvent(origin, active_guard(), epoch, payload))
            append_source_text(line, line_number, active_guard())
            epoch = MacroEpochID(origin, epoch.anchor)
            epoch_ids.append(epoch)
            continue

        push_match = _PRAGMA_PUSH_MACRO.match(body)
        pop_match = _PRAGMA_POP_MACRO.match(body)
        if push_match:
            append_source_text(line, line_number, active_guard())
            continue
        if pop_match:
            payload = SourceMacroDefineEvent(pop_match.group(1), MacroForm.OBJECT, (), ())
            events.append(SourceEvent(origin, active_guard(), epoch, payload))
            append_source_text(line, line_number, active_guard())
            epoch = MacroEpochID(origin, epoch.anchor)
            epoch_ids.append(epoch)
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
                    expansion, origin.local_site_key(), ordinal)
                assert include_kind is not None
                payload = SourceIncludeEvent(
                    included_file, included_expansion, include_kind)
                events.append(SourceEvent(origin, active_guard(), epoch, payload))
                append_source_text(line, line_number, active_guard())
                continue

        # Unknown directives stay as exact source text. Whitespace is retained
        # as lexemes so later stages can reproduce fixed/free source spelling.
        tokens = _line_tokens(
            line, file_id, expansion, line_number, epoch,
            allow_comment_coalesce=(not external_macro_candidates and len(epoch_ids) == 1),
            prev_continued=prev_continued,
        )
        events.append(SourceEvent(origin, active_guard(), epoch,
                                  SourceTextEvent(tokens)))
        stripped_body = body.strip()
        if stripped_body and not stripped_body.startswith("!"):
            prev_continued = stripped_body.endswith("&")

    identity = SourceID(("source-file", *file_id.key, hashlib.sha256(
        source_text.encode("utf-8", errors="surrogateescape")).hexdigest()))
    return SourceFile(file_id, tuple(origins), (), tuple(events), arena.snapshot(),
                      identity, tuple(epoch_ids),
                      (SourceExpansionEntry(expansion, epoch_ids[0]),))


class _MutableSourceFile:
    __slots__ = ("file_id", "origins", "events", "expansion_entries")

    def __init__(self, file_id: FileID) -> None:
        self.file_id = file_id
        self.origins: list[OriginID] = []
        self.events: list[SourceEvent] = []
        self.expansion_entries: list[SourceExpansionEntry] = []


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
        if arena.may_be_satisfiable(missing):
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
    true_guard = arena.true()
    false_guard = arena.false()
    if guard == true_guard:
        if arena.may_be_satisfiable(true_guard):
            return (GuardedMacroBinding(guard, value),)
        return ()
    if guard == false_guard:
        if old_bindings is None:
            if arena.may_be_satisfiable(true_guard):
                return (GuardedMacroBinding(
                    true_guard, UnknownMacroValue(environment_origin, name)),)
            return ()
        return old_bindings
    if old_bindings is None:
        old_bindings = (GuardedMacroBinding(
            true_guard, UnknownMacroValue(environment_origin, name)),)
    outside_guard = arena.not_(guard)
    remaining: list[GuardedMacroBinding] = []
    for binding in old_bindings:
        residual = arena.and_(binding.guard, outside_guard)
        if residual != false_guard and arena.may_be_satisfiable(residual):
            remaining.append(GuardedMacroBinding(residual, binding.value))
    if arena.may_be_satisfiable(guard):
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
        fixed_form: bool | None = None,
        compiler_predefines: tuple[str | tuple[str, str], ...] = (),
        active_operations: tuple[str, ...] = (),
    ) -> None:
        self.include_resolver = include_resolver
        self.source_loader = source_loader
        self.candidates = external_macro_candidates
        self.candidate_universe_complete = candidate_universe_complete
        self.candidate_sets = candidate_sets
        self.arena = arena
        self.fixed_form = fixed_form
        self.compiler_predefines = compiler_predefines
        self.active_operations = active_operations
        self.epoch: MacroEpochID | None = None
        self.environment_origin: OriginID | None = None
        self.macro_slots: dict[str, tuple[GuardedMacroBinding, ...]] = {}
        self.macro_epochs: list[MacroEpochSnapshot] = []
        self._macro_push_stack: dict[str, list[tuple[GuardedMacroBinding, ...] | None]] = {}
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

        record.expansion_entries.append(SourceExpansionEntry(expansion, self.epoch))
        if root:
            # Record build flags as ordinary epoch updates. The external
            # candidate inventory and its uncovered domain remain intact.
            macros = _command_macros(self.active_operations)
            for predef in self.compiler_predefines:
                if isinstance(predef, tuple):
                    predef_name, predef_value = predef
                else:
                    predef_name, predef_value = predef, "1"
                if predef_name not in self.macro_slots and predef_name not in macros:
                    replacement_tokens = tuple(
                        spelling for spelling, _start, _end in _lexemes(predef_value)
                    )
                    macros[predef_name] = (
                        True, MacroForm.OBJECT, (), replacement_tokens,
                    )
            for idx, (name, (defined, form, params, spellings)) in enumerate(macros.items()):
                origin = _origin(file_id, expansion, 0, idx + 1, idx + 1)
                record.origins.append(origin)
                update: SourceMacroDefineEvent | SourceMacroUndefEvent
                binding: MacroBindingValue
                if defined:
                    parameters = tuple(SourceToken(p, origin, self.epoch) for p in params)
                    tokens = tuple(SourceToken(t, origin, self.epoch) for t in spellings)
                    update = SourceMacroDefineEvent(name, form, parameters, tokens)
                    binding = SourceMacroDefinitionValue(origin, form, parameters, tokens)
                else:
                    update = SourceMacroUndefEvent(name)
                    binding = UndefinedMacroValue(origin)
                record.events.append(SourceEvent(origin, self.arena.true(), self.epoch, update))
                record.events.append(SourceEvent(
                    origin, self.arena.true(), self.epoch, SourceTextEvent(())))
                self._advance_macro(origin, name, self.arena.true(), binding)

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
            if not self.frames:
                b = line_text.rstrip("\r\n")
                s = b.lstrip()
                if not s or (s[0] == "!" and not s.startswith("!$")) or (
                    in_fixed and not prev_continued and b[:1] in ("c", "C", "*", "d", "D") and b[1:2] != "$"
                ):
                    record.events.append(SourceEvent(
                        origin, self.arena.true(), self.epoch,
                        SourceTextEvent((SourceToken(
                            line_text, _origin(file_id, expansion, line_number, 1, len(line_text) + 1),
                            self.epoch),)),
                    ))
                    return
            record.events.append(SourceEvent(
                origin, active_guard(), self.epoch,
                SourceTextEvent(_tokens(line_text, file_id, expansion,
                                         line_number, self.epoch)),
            ))

        prev_continued = False
        in_fixed = self.fixed_form is True
        for line_number, line in enumerate(lines, 1):
            body = line.rstrip("\r\n")
            if in_fixed:
                sf_match = _SOURCE_FORM_DIRECTIVE.match(body)
                if sf_match and sf_match.group(1).lower() == "free":
                    in_fixed = False
            origin = _origin(file_id, expansion, line_number, 1,
                             max(1, len(body) + 1))
            record.origins.append(origin)
            directive_match = (_CONDITIONAL.match(body)
                               if body.lstrip().startswith("#") else None)
            if directive_match:
                prev_continued = False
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
                    _replacement_tokens(
                        (replacement or "").lstrip(), file_id, expansion,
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

            push_match = _PRAGMA_PUSH_MACRO.match(body)
            if push_match:
                name = push_match.group(1)
                self._macro_push_stack.setdefault(name, []).append(
                    self.macro_slots.get(name)
                )
                append_text(line, line_number, origin)
                continue

            pop_match = _PRAGMA_POP_MACRO.match(body)
            if pop_match:
                name = pop_match.group(1)
                stack = self._macro_push_stack.get(name)
                if stack:
                    saved = stack.pop()
                    guard = active_guard()
                    assert self.epoch is not None
                    repl_toks: tuple[SourceToken, ...] = ()
                    if saved:
                        for b in saved:
                            if isinstance(b.value, SourceMacroDefinitionValue):
                                repl_toks = b.value.replacement
                                break
                    record.events.append(SourceEvent(
                        origin, guard, self.epoch,
                        SourceMacroDefineEvent(name, MacroForm.OBJECT, (), repl_toks),
                    ))
                    append_text(line, line_number, origin)
                    self._advance_macro(
                        origin, name, guard,
                        SourceMacroDefinitionValue(origin, MacroForm.OBJECT, (), repl_toks),
                    )
                else:
                    append_text(line, line_number, origin)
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
                    expansion, origin.local_site_key(), ordinal)
                assert include_kind is not None
                record.events.append(SourceEvent(
                    origin, active_guard(), self.epoch,
                    SourceIncludeEvent(target, child_expansion, include_kind),
                ))
                append_text(line, line_number, origin)
                if resolved is None:
                    if active_guard() == self.arena.true():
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
                SourceTextEvent(_line_tokens(
                    line, file_id, expansion, line_number, self.epoch,
                    allow_comment_coalesce=(not self.macro_slots),
                    prev_continued=prev_continued,
                    fixed_form=in_fixed,
                )),
            ))
            stripped_body = body.strip()
            if (stripped_body and not stripped_body.startswith("!")
                    and not (in_fixed and body[:1] in ("c", "C", "*"))):
                prev_continued = stripped_body.endswith("&")

        if len(self.frames) > conditional_entry_depth:
            for frame in self.frames[conditional_entry_depth:]:
                self.diagnostics.append(SourceEventDiagnostic(
                    frame.origin, "SOURCE_CONDITIONAL_UNTERMINATED",
                    "conditional group has no matching #endif before file end"))
            del self.frames[conditional_entry_depth:]
        self.active_paths.remove(canonical_path)

    def _snapshot(self, changed_name: str | None = None) -> MacroEpochSnapshot:
        assert self.epoch is not None
        names = sorted(self.macro_slots) if changed_name is None else (changed_name,)
        slots = tuple(GuardedMacroSlot(name, self.macro_slots[name]) for name in names)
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
        start = 0
        end = len(tokens)
        while start < end and tokens[start].isspace():
            start += 1
        while end > start and tokens[end - 1].isspace():
            end -= 1
        trimmed = tokens[start:end]
        while len(trimmed) >= 2 and trimmed[0] == "(" and trimmed[-1] == ")":
            depth = 0
            matched_outer = True
            for idx, tok in enumerate(trimmed):
                if tok == "(":
                    depth += 1
                elif tok == ")":
                    depth -= 1
                    if depth == 0 and idx < len(trimmed) - 1:
                        matched_outer = False
                        break
            if not matched_outer or depth != 0:
                break
            trimmed = trimmed[1:-1]
            s2 = 0
            e2 = len(trimmed)
            while s2 < e2 and trimmed[s2].isspace():
                s2 += 1
            while e2 > s2 and trimmed[e2 - 1].isspace():
                e2 -= 1
            trimmed = trimmed[s2:e2]
        for op, combinator in (("||", self.arena.or_), ("&&", self.arena.and_)):
            parts: list[tuple[str, ...]] = []
            cur: list[str] = []
            depth = 0
            found_op = False
            for tok in trimmed:
                if tok == "(":
                    depth += 1
                elif tok == ")":
                    depth -= 1
                if depth == 0 and tok == op:
                    found_op = True
                    parts.append(tuple(cur))
                    cur = []
                else:
                    cur.append(tok)
            if found_op:
                parts.append(tuple(cur))
                if all(any(not t.isspace() for t in part) for part in parts):
                    return combinator(*(self._condition_guard(part, origin) for part in parts))
        if trimmed and trimmed[0] == "!" and len(trimmed) > 1:
            return self.arena.not_(self._condition_guard(trimmed[1:], origin))
        text = "".join(trimmed).strip()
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
                _identity_key(origin), self._environment_key(), trimmed, {})
        # Expand source/external macro definitions against the current guarded
        # epoch. Residual identifiers remain symbolic macro values in the
        # arena, so `#define F FEATURE; #if F` is equivalent to `#if FEATURE`.
        return self._expanded_condition(trimmed, origin, (), 0)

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
                    _identity_key(origin), ("compilation-external-env",), tokens)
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
            _identity_key(origin), ("compilation-external-env",), tokens, None)

    def _advance_macro(self, origin: OriginID, name: str, guard: GuardID,
                       value: MacroBindingValue) -> None:
        assert self.epoch is not None
        if self.environment_origin is None:
            raise ValueError("macro update precedes the source environment event")
        self.macro_slots[name] = updated_macro_slot(
            self.macro_slots.get(name), self.environment_origin,
            name, guard, value, self.arena)
        predecessor = self.epoch
        self.epoch = MacroEpochID(origin, predecessor.anchor)
        self.macro_epochs.append(self._snapshot(name))


def build_source_event_bundle(
    source_text: str,
    source_path: str,
    include_resolver: Callable[[str, str], str | None],
    source_loader: Callable[[str], str | None],
    external_macro_candidates: tuple[ExternalMacroCandidate, ...] = (),
    guard_arena: GuardArena | None = None,
    external_macro_candidate_universe_complete: bool = False,
    external_macro_candidate_sets: tuple[ExternalMacroCandidateSet, ...] = (),
    fixed_form: bool | None = None,
    compiler_predefines: tuple[str | tuple[str, str], ...] = (),
    active_operations: tuple[str, ...] = (),
) -> SourceEventBundle:
    arena = guard_arena or GuardArena()
    root_file_id = _file_id(source_path)
    candidate_sets = _resolve_candidate_sets(
        external_macro_candidates, external_macro_candidate_sets,
        external_macro_candidate_universe_complete, root_file_id, arena)
    state = _RecursiveEventScan(
        include_resolver, source_loader, external_macro_candidates,
        external_macro_candidate_universe_complete,
        candidate_sets, arena, fixed_form=fixed_form,
        compiler_predefines=compiler_predefines, active_operations=active_operations)
    root_expansion = ExpansionID(None, ("root", *root_file_id.key), 0)
    state.scan(source_text, source_path, root_expansion, root=True)
    if state.frames:
        frame = state.frames[-1]
        state.diagnostics.append(SourceEventDiagnostic(
            frame.origin, "SOURCE_CONDITIONAL_UNTERMINATED",
            "conditional group has no matching #endif"))
    guard_domain = state.arena.snapshot()
    identity = hashlib.sha256(repr((
        root_file_id.key,
        tuple((file_id.key, state.content_hashes[file_id])
              for file_id in state.file_order),
    )).encode("utf-8")).hexdigest()
    files = tuple(
        SourceFile(file_id, tuple(state.files[file_id].origins), (),
                   tuple(state.files[file_id].events), guard_domain, SourceID((identity,)),
                   tuple(epoch.epoch_id for epoch in state.macro_epochs),
                   tuple(state.files[file_id].expansion_entries))
        for file_id in state.file_order
    )
    return SourceEventBundle(
        SourceID((identity,)), files, tuple(state.macro_epochs),
        tuple(state.diagnostics), guard_domain)


def source_event_file_to_data(source_file: SourceFile) -> dict:
    from alforce.hir.source_checkpoint import source_checkpoint_to_data
    return source_checkpoint_to_data(source_file)


def source_event_bundle_to_data(bundle: SourceEventBundle) -> dict:
    from alforce.hir.source_checkpoint import source_checkpoint_to_data
    return source_checkpoint_to_data(bundle)


def source_event_bundle_from_data(data: dict[str, object]) -> SourceEventBundle:
    from alforce.hir.source_checkpoint import source_checkpoint_from_data
    return cast(SourceEventBundle, source_checkpoint_from_data(data, SourceEventBundle))


def source_token_dag_to_data(dag: SourceTokenDAG) -> dict[str, object]:
    from alforce.hir.source_checkpoint import source_checkpoint_to_data
    return source_checkpoint_to_data(dag)


def source_token_dag_from_data(data: dict[str, object]) -> SourceTokenDAG:
    from alforce.hir.source_checkpoint import source_checkpoint_from_data
    return cast(SourceTokenDAG, source_checkpoint_from_data(data, SourceTokenDAG))


def source_text_from_event_file_data(data: dict) -> str:
    from alforce.hir.source_checkpoint import source_checkpoint_from_data
    source_file = source_checkpoint_from_data(data, SourceFile)
    return "".join(token.spelling for event in source_file.events
                   if isinstance(event.payload, SourceTextEvent)
                   for token in event.payload.tokens)


def _event_file_bundle(source_file: SourceFile) -> SourceEventBundle:
    """Project typed file events to the same canonical epoch delta authority."""
    arena = GuardArena.from_snapshot(source_file.guard_domain)
    slots: dict[str, tuple[GuardedMacroBinding, ...]] = {}
    snapshots: list[MacroEpochSnapshot] = []
    environment_origin: OriginID | None = None
    for event in source_file.events:
        payload = event.payload
        if isinstance(payload, SourceMacroEnvironmentEvent):
            environment_origin = event.origin
            slots = initial_macro_slots(payload.candidates, event.origin, arena)
            snapshots.append(MacroEpochSnapshot(event.macro_epoch, tuple(
                GuardedMacroSlot(name, slots[name]) for name in sorted(slots))))
        elif isinstance(payload, (SourceMacroDefineEvent, SourceMacroUndefEvent)):
            if environment_origin is None:
                raise ValueError("source event file has no root environment")
            value: MacroBindingValue = (SourceMacroDefinitionValue(
                event.origin, payload.form, payload.parameters, payload.replacement)
                if isinstance(payload, SourceMacroDefineEvent) else UndefinedMacroValue(event.origin))
            slots[payload.name] = updated_macro_slot(
                slots.get(payload.name), environment_origin, payload.name, event.guard, value, arena)
            snapshots.append(MacroEpochSnapshot(MacroEpochID(event.origin, event.macro_epoch.anchor),
                (GuardedMacroSlot(payload.name, slots[payload.name]),)))
    return SourceEventBundle(source_file.source_id, (source_file,), tuple(snapshots), (),
                             source_file.guard_domain)


_CPP_FORTRAN_EXTS = frozenset({
    '.F', '.F77', '.FOR', '.FTN', '.F90', '.F95', '.F03', '.F08', '.fpp', '.FPP',
})
_NON_CPP_FORTRAN_EXTS = frozenset({
    '.f', '.f77', '.for', '.ftn', '.f90', '.f95', '.f03', '.f08',
})
_CPP_MONTHS = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)


def path_uses_cpp(path: str) -> bool:
    """True when C preprocessing applies to *path* by extension."""
    ext = os.path.splitext(path)[1]
    if ext in _CPP_FORTRAN_EXTS:
        return True
    if ext in _NON_CPP_FORTRAN_EXTS:
        return False
    return True


def standard_cpp_date_time_predefines(
    now: datetime | None = None,
) -> tuple[tuple[str, str], tuple[str, str]]:
    """Return standard CPP/FPP ``__DATE__`` and ``__TIME__`` predefined macros.

    Formatted per C11 6.10.8.1 (``"Mmm dd yyyy"`` with space-padded single-digit
    day and English month abbreviation, and ``"hh:mm:ss"``). Honors
    ``SOURCE_DATE_EPOCH`` when set to an integer timestamp (matching GCC/gfortran).
    """
    if now is None:
        epoch_env = os.environ.get("SOURCE_DATE_EPOCH")
        if epoch_env is not None:
            try:
                now = datetime.fromtimestamp(int(epoch_env), tz=timezone.utc)
            except (ValueError, OSError, OverflowError):
                now = datetime.now()
        else:
            now = datetime.now()
    month = _CPP_MONTHS[now.month - 1]
    date_literal = f'"{month} {now.day:2d} {now.year:04d}"'
    time_literal = f'"{now.hour:02d}:{now.minute:02d}:{now.second:02d}"'
    return (("__DATE__", date_literal), ("__TIME__", time_literal))


def _source_file_uses_cpp(source_file: SourceFile) -> bool:
    """True when C preprocessing applies to *source_file* by extension."""
    path = str(source_file.file_id.key[0]) if source_file.file_id.key else ""
    return path_uses_cpp(path)


def token_dag_from_source_file(
    source_file: SourceFile, *, fixed_form: bool | None = None,
    fc: str = "gfortran", fpp: bool = True, cpp: bool | None = None,
) -> SourceTokenDAG:
    """Turn conditional source events into a shared-suffix token DAG."""
    arena = GuardArena.from_snapshot(source_file.guard_domain)
    effective_fixed = (_source_file_uses_fixed_form(source_file)
                       if fixed_form is None else fixed_form)
    effective_cpp = _source_file_uses_cpp(source_file) if cpp is None else bool(cpp)
    items = _token_dag_from_events(
        source_file.events, arena=arena, fixed_form=effective_fixed,
        cpp=effective_cpp)
    items = _normalize_expanded_source_items(
        items, arena, fixed_form=effective_fixed, fc=fc, fpp=fpp)
    dag = SourceTokenDAG(
        source_file.source_id, items, (), arena.snapshot(),
        _event_file_bundle(source_file), SourceNormalizationConfig(
            SourceTokenProducerKind.DIRECT_FILE,
            SourceForm.FIXED if effective_fixed else SourceForm.FREE,
            fc, fpp, effective_cpp),
        (), source_file.epoch_ids)
    from alforce.hir.source_macro_provenance import _register_attested_dag
    _register_attested_dag(dag)
    return dag


def _flatten_bundle_events(
    file_id: FileID,
    expansion: ExpansionID | None,
    files: dict[FileID, SourceFile],
    flattened: list[SourceEvent | _IncludeBoundary],
) -> None:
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
            _flatten_bundle_events(
                event.payload.included_file, event.payload.expansion_id,
                files, flattened)
            if event.payload.included_file in files:
                flattened.append(replace(boundary, entering=False))
            continue
        flattened.append(event)


def token_dag_from_source_bundle(
    bundle: SourceEventBundle, *, fixed_form: bool | None = None,
    fc: str = "gfortran", fpp: bool = True, cpp: bool | None = None,
) -> SourceTokenDAG:
    """Expand include edges into one guarded token DAG in source order."""
    effective_fixed = (_source_file_uses_fixed_form(bundle.files[0])
                       if fixed_form is None and bundle.files else bool(fixed_form))
    effective_cpp = (
        (_source_file_uses_cpp(bundle.files[0]) if bundle.files else True)
        if cpp is None else bool(cpp)
    )
    normalization = SourceNormalizationConfig(
        SourceTokenProducerKind.EXPANDED_BUNDLE,
        SourceForm.FIXED if effective_fixed else SourceForm.FREE,
        fc, fpp, effective_cpp)
    if not bundle.files:
        dag = SourceTokenDAG(bundle.source_id, (), (), bundle.guard_domain, bundle,
                             normalization)
        from alforce.hir.source_macro_provenance import _register_attested_dag
        _register_attested_dag(dag)
        return dag
    arena = GuardArena.from_snapshot(bundle.guard_domain)
    files = {source_file.file_id: source_file for source_file in bundle.files}
    flattened: list[SourceEvent | _IncludeBoundary] = []
    _flatten_bundle_events(bundle.files[0].file_id, None, files, flattened)
    snapshots = SourceMacroEnvironmentIndex(bundle.macro_epochs)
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
        candidate_universe_complete, arena, invocations,
        fixed_form=effective_fixed, cpp=effective_cpp)
    items = _normalize_expanded_source_items(
        items, arena, fixed_form=effective_fixed, fc=fc, fpp=fpp)
    dag = SourceTokenDAG(bundle.source_id, items, tuple(diagnostics),
                         arena.snapshot(), bundle, normalization, tuple(invocations),
                         tuple(snapshot.epoch_id for snapshot in bundle.macro_epochs))
    from alforce.hir.source_macro_provenance import _register_attested_dag
    _register_attested_dag(dag)
    return dag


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
    # Pending fixed-form lines are branch-specific while normalization is
    # guard-split; flushing them before the fork rejoins would emit a second
    # SourceChoice under the fork's already-materialized continuation key.
    defer_statement_flush: bool = False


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
    tautology_cache: dict[GuardID, bool] = {}
    union_cache: dict[tuple[GuardID, ...], GuardID] = {}

    def union_branch_guards(branches: tuple[_NormalizationBranch, ...]) -> GuardID:
        key = tuple(branch.guard for branch in branches)
        cached = union_cache.get(key)
        if cached is None:
            cached = arena.or_(*key)
            union_cache[key] = cached
        return cached

    def is_tautology(guard: GuardID) -> bool:
        if guard == arena.true():
            return True
        cached = tautology_cache.get(guard)
        if cached is None:
            cached = arena.provably_implies(arena.true(), guard)
            tautology_cache[guard] = cached
        return cached

    def state_has_fixed_normalizer(cur_state: _NormalizationState) -> bool:
        if isinstance(cur_state, _NormalizationCursor):
            return isinstance(cur_state.normalizer, FixedFormNormalizerState)
        return any(
            state_has_fixed_normalizer(branch.state)
            for branch in cur_state.alternatives
        )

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
        last_run_tok: SourceToken | None = None
        last_run_start = 0
        last_run_scanned_end = 0
        for spelling, start, end in _lexemes(line.text):
            s0 = start - 1
            e0 = end - 1
            first = mapped[s0] if s0 < len(mapped) else None
            contributors: list[SourceToken]
            if first is not None and (e0 - s0 == 1 or all(m is first for m in mapped[s0:e0])):
                contributors = [first]
            else:
                contributors = []
                last_src: SourceToken | None = None
                for source in mapped[s0:e0]:
                    source = source or fallback
                    if source is None or source is last_src:
                        continue
                    last_src = source
                    if all(
                        source.origin != previous.origin
                        or source.macro_epoch != previous.macro_epoch
                        for previous in contributors
                    ):
                        contributors.append(source)
                if not contributors:
                    continue
            if len(contributors) == 1:
                src_tok = contributors[0]
                orig = src_tok.origin
                cspan = orig.source_span
                if cspan.start_line == cspan.end_line and len(src_tok.spelling) > len(spelling):
                    s0 = start - 1
                    if (src_tok is last_run_tok and last_run_start <= s0
                            and all(mapped[k] is src_tok for k in range(last_run_scanned_end, s0))):
                        run_start = last_run_start
                    else:
                        run_start = s0
                        while run_start > 0 and mapped[run_start - 1] is src_tok:
                            run_start -= 1
                    last_run_tok = src_tok
                    last_run_start = run_start
                    last_run_scanned_end = end - 1
                    rel_start = s0 - run_start
                    if src_tok.spelling[rel_start:rel_start + len(spelling)] == spelling:
                        sub_origin = OriginID(
                            orig.file_id,
                            SourceSpan(
                                cspan.start_line,
                                cspan.start_column + rel_start,
                                cspan.start_line,
                                cspan.start_column + rel_start + len(spelling),
                            ),
                            orig.expansion_id,
                        )
                        result.append(SourceToken(
                            spelling, sub_origin, src_tok.macro_epoch, (sub_origin,)
                        ))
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
                state.pending_prefix, state.physical_fragment, True)
        return _ForkedNormalizationCursor(
            state.continuation_key,
            tuple(_NormalizationBranch(
                branch.arm_id, arena.and_(branch.guard, guard),
                fork(branch.state, guard))
                  for branch in state.alternatives))

    def state_signature(state: _NormalizationCursor) -> tuple[object, ...]:
        if isinstance(state.normalizer, FixedFormNormalizerState):
            fixed_normalizer = state.normalizer
            return ("fixed", state.physical_line, fixed_normalizer.fc, fixed_normalizer.fpp,
                    fixed_normalizer.pending_lines, fixed_normalizer.completed_lines,
                    fixed_normalizer.continuation_prefix_emitted,
                    state.include_stack, state.pending_prefix, state.physical_fragment)
        free_normalizer = state.normalizer
        return ("free", state.physical_line, free_normalizer.pending_text,
                free_normalizer.pending_sources, free_normalizer.completed_lines,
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
            guard = union_branch_guards(branches)
            if is_tautology(guard):
                guard = arena.true()
            cursor = concrete[0]
            return _NormalizationCursor(
                guard, replace(cursor.normalizer, guard=guard),
                cursor.physical_line, cursor.include_stack,
                cursor.pending_prefix, cursor.physical_fragment,
                cursor.defer_statement_flush)
        if len(concrete) >= 2:
            groups: dict[tuple[object, ...], list[_NormalizationBranch]] = {}
            ordered_items: list[tuple[str, object]] = []
            for branch in branches:
                if isinstance(branch.state, _NormalizationCursor):
                    sig = state_signature(branch.state)
                    bucket = groups.get(sig)
                    if bucket is None:
                        groups[sig] = [branch]
                        ordered_items.append(("group", sig))
                    else:
                        bucket.append(branch)
                else:
                    ordered_items.append(("raw", branch))
            if len(groups) < len(concrete):
                merged: list[_NormalizationBranch] = []
                for kind, payload in ordered_items:
                    if kind == "raw":
                        merged.append(cast(_NormalizationBranch, payload))
                    else:
                        bucket = groups[cast(tuple[object, ...], payload)]
                        if len(bucket) == 1:
                            merged.append(bucket[0])
                        else:
                            first = bucket[0]
                            assert isinstance(first.state, _NormalizationCursor)
                            g = union_branch_guards(tuple(bucket))
                            if is_tautology(g):
                                g = arena.true()
                            cur = _NormalizationCursor(
                                g, replace(first.state.normalizer, guard=g),
                                first.state.physical_line, first.state.include_stack,
                                first.state.pending_prefix, first.state.physical_fragment,
                                first.state.defer_statement_flush)
                            merged.append(_NormalizationBranch(first.arm_id, g, cur))
                branches = tuple(merged)
        return _ForkedNormalizationCursor(key, branches)

    def factor_branch_outputs(
        branches: tuple[_NormalizationBranch, ...],
        outputs: tuple[tuple[SourceItem, ...], ...],
        key: tuple[str | int, ...],
        enclosing_guard: GuardID | None = None,
    ) -> tuple[SourceItem, ...]:
        """Hoist identical token prefixes/suffixes outside a guarded choice."""
        if not outputs or all(not output for output in outputs):
            return ()
        covered: GuardID | None = None
        if (enclosing_guard is not None
                and bool(key) and key[0] == "after-conditional"):
            covered = union_branch_guards(branches)
            if not arena.provably_implies(enclosing_guard, covered):
                return (SourceChoice(tuple(
                    SourceAlternative(branch.arm_id, branch.guard, output)
                    for branch, output in zip(branches, outputs, strict=True)),
                    key, covered),)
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
        if covered is None:
            covered = union_branch_guards(branches)
        choice = SourceChoice(tuple(
            SourceAlternative(branch.arm_id, branch.guard, middle)
            for branch, middle in zip(branches, middles, strict=True)), key,
            covered)
        return (*prefix, choice, *suffix)

    def drain(cursor: _NormalizationCursor
              ) -> tuple[_NormalizationCursor, tuple[SourceItem, ...]]:
        def render(lines: tuple[MappedFixedLogicalLine | MappedFreeLogicalLine, ...]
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
            prefix, items = render(state.completed_lines)
            return replace(
                cursor, normalizer=replace(state, completed_lines=()),
                pending_prefix=prefix), items
        free_state = cursor.normalizer
        prefix, items = render(free_state.completed_lines)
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
        normalizer = cursor.normalizer
        if isinstance(normalizer, FixedFormNormalizerState):
            fixed_fed = normalizer.feed(
                line, allow_statement_flush=not cursor.defer_statement_flush)
            cursor = replace(cursor, normalizer=fixed_fed)
        else:
            cursor = replace(cursor, normalizer=normalizer.feed(line))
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
            if not token.spelling:
                return state, ()
            if "\n" not in token.spelling and "\r" not in token.spelling:
                def _append_plain(cur: _NormalizationState) -> _NormalizationState:
                    if isinstance(cur, _ForkedNormalizationCursor):
                        return _ForkedNormalizationCursor(
                            cur.continuation_key,
                            tuple(
                                _NormalizationBranch(
                                    b.arm_id, b.guard, _append_plain(b.state)
                                )
                                for b in cur.alternatives
                            ),
                        )
                    return replace(cur, physical_line=(*cur.physical_line, token))
                return _append_plain(state), ()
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
    comment_opener_cache: dict[int, frozenset[int]] = {}
    comment_opener_sequences: dict[int, tuple[_NormalizationInputItem, ...]] = {}

    def comment_opener_indices(
        sequence: tuple[_NormalizationInputItem, ...],
    ) -> frozenset[int]:
        """Item positions whose ``!`` token opens an inline comment.

        A ``!`` comment tail is not program text: fixed-form truncation at
        column 72 can cut it without touching the statement, so it must not
        extend the physical width bound.  The physical line is classified by
        ``comment_free_spans`` — the shared comment authority — so a ``!``
        inside a literal or Hollerith payload, or on a sentinelled directive
        line, is program text and does not open a comment.
        """
        key = id(sequence)
        cached = comment_opener_cache.get(key)
        if cached is not None:
            return cached
        comment_opener_sequences[key] = sequence
        openers: set[int] = set()
        line_chars: list[str] = []
        candidates: list[tuple[int, int]] = []
        block_state = False

        def flush() -> None:
            nonlocal block_state
            if not line_chars:
                candidates.clear()
                return
            text = "".join(line_chars)
            code_spans, block_state = comment_free_spans(
                text, fixed_form=fixed_form, in_block_comment=block_state)
            for item_index, offset in candidates:
                if not _in_spans(offset, code_spans):
                    openers.add(item_index)
            line_chars.clear()
            candidates.clear()

        for index, item in enumerate(sequence):
            if isinstance(item, SourceToken):
                spelling = item.spelling
                at_token_start = True
                for char in spelling:
                    if char in ("\n", "\r"):
                        flush()
                        at_token_start = True
                        continue
                    if at_token_start and char == "!":
                        candidates.append((index, len(line_chars)))
                    at_token_start = False
                    line_chars.append(char)
            elif line_chars:
                # A mid-line choice expands to code between the line prefix
                # and any later token.  A neutral non-quote character keeps
                # the recorded offsets valid and lets the shared comment
                # scanner judge only the fixed prefix and tokens we know.
                line_chars.append("0")
        flush()
        result = frozenset(openers)
        comment_opener_cache[key] = result
        return result

    def remaining_physical_widths(
        sequence: tuple[_NormalizationInputItem, ...], following: int,
    ) -> tuple[int, ...]:
        """Memoized suffix bounds, in columns, over DAG edges.

        The bound reaches the last non-blank, non-comment character of the
        current physical line: fixed-form columns past 72 are discarded, so
        neither trailing column filler nor an inline ``!`` comment tail can
        carry program text across the column-72 cut.
        """
        key = (id(sequence), following)
        cached = width_cache.get(key)
        if cached is not None:
            return cached
        width_sequences[id(sequence)] = sequence
        comment_openers = comment_opener_indices(sequence)
        bounds = [following]
        width = following
        for index in range(len(sequence) - 1, -1, -1):
            item = sequence[index]
            if isinstance(item, SourceToken):
                if index in comment_openers:
                    # Program text ends before this token; the comment tail
                    # contributes no code columns.
                    width = 0
                else:
                    spelling = item.spelling
                    newline = len(spelling)
                    for marker in ("\n", "\r"):
                        position = spelling.find(marker)
                        if position != -1 and position < newline:
                            newline = position
                    if newline != len(spelling):
                        # The line ends inside this token; trailing blanks before
                        # the break are column filler, not code columns.
                        width = len(spelling[:newline].rstrip())
                    elif width:
                        # Tabs in the statement field occupy one column under
                        # both compiler modes; the initial field is handled by
                        # _expand_fixed_form_tabs on the complete prefix.
                        width += len(spelling)
                    else:
                        width = len(spelling.rstrip())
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

    def safe_after_open_paren(item: SourceItem) -> bool:
        """Every nested arm must prove that '(' cannot start '(/'."""
        if isinstance(item, SourceChoice):
            return bool(item.alternatives) and all(
                arm.items and safe_after_open_paren(arm.items[0])
                for arm in item.alternatives)
        if not isinstance(item, SourceToken):
            return False
        leading = item.spelling.lstrip()
        return bool(leading) and not leading.startswith("/")

    def partial_boundary_lines(
        cursor: _NormalizationCursor, remaining_width: int, choice: SourceChoice,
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
        if isinstance(normalizer, FixedFormNormalizerState) and not cursor.physical_fragment:
            columns = len(_expand_fixed_form_tabs(raw, normalizer.fc))
            if columns + remaining_width > 72:
                return ()
        physical = cursor.physical_line
        if cursor.physical_fragment and fixed:
            anchor = physical[0]
            physical = (SourceToken("      ", anchor.origin, anchor.macro_epoch), *physical)
        lines: tuple[MappedFixedLogicalLine | MappedFreeLogicalLine, ...]
        if isinstance(normalizer, FixedFormNormalizerState):
            # Feeding the partial line may complete a batch of earlier statements.
            lines = normalizer.feed(
                physical,
                allow_statement_flush=not cursor.defer_statement_flush,
            ).finish().lines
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
        if not significant:
            return ()
        last = significant[-1]
        if last.kind is TokenKind.OPERATOR and last.value in ("+", "-"):
            # An exponent sign can become part of a literal when the next
            # macro expands to digits. Only split a standalone operator.
            preview_tokens = FortranLexer(
                lines[-1].text[:-1] + "0\n", free_format=not fixed).tokenize()
            if preview_tokens[:len(significant)] != significant:
                return ()
        elif (last.kind is not TokenKind.DELIMITER or last.value not in (",", "(", ")", "]", ";")):
            # Trailing whitespace already separates the prefix's last token
            # from any arm's first token, so the two lexings cannot merge
            # across the cut; keep a string or Hollerith body whole.
            if not (raw and raw[-1] in " \t"):
                return ()
            line_text = lines[-1].text.rstrip("\r\n")
            if _is_inside_string(line_text) or _is_inside_hollerith(line_text):
                return ()
        else:
            line_text = lines[-1].text.rstrip("\r\n")
            if _is_inside_string(line_text) or _is_inside_hollerith(line_text):
                return ()
        # The first list item needs the same independent choice as later
        # items. Keep the prefix pending if an arm could complete "(/" or
        # its leading token is not yet known.
        if significant[-1].value == "(" and not safe_after_open_paren(choice):
            return ()
        return lines

    def _is_clean_empty_free_cursor(cursor: _NormalizationCursor) -> bool:
        return (
            not cursor.physical_line
            and cursor.pending_prefix is None
            and isinstance(cursor.normalizer, FreeFormNormalizerState)
            and not cursor.normalizer.pending_text
            and not cursor.normalizer.completed_lines
        )

    def factor_partial_boundary(
        state: _NormalizationState, remaining_width: int, choice: SourceChoice,
    ) -> tuple[_NormalizationState, tuple[SourceItem, ...]]:
        if isinstance(state, _ForkedNormalizationCursor):
            branches: list[_NormalizationBranch] = []
            outputs: list[tuple[SourceItem, ...]] = []
            changed = False
            for branch in state.alternatives:
                child, emitted = factor_partial_boundary(branch.state, remaining_width, choice)
                if child is not branch.state or emitted:
                    changed = True
                branches.append(_NormalizationBranch(branch.arm_id, branch.guard, child))
                outputs.append(emitted)
            if not changed:
                return state, ()
            if any(
                isinstance(b.state, _NormalizationCursor)
                and b.state.physical_fragment
                and isinstance(b.state.normalizer, FreeFormNormalizerState)
                for b in branches
            ):
                branches = [
                    _NormalizationBranch(
                        b.arm_id, b.guard, replace(b.state, physical_fragment=True),
                    )
                    if isinstance(b.state, _NormalizationCursor)
                    and not b.state.physical_fragment
                    and _is_clean_empty_free_cursor(b.state)
                    else b
                    for b in branches
                ]
            return collapse(state.continuation_key, tuple(branches)), factor_branch_outputs(
                tuple(branches), tuple(outputs), state.continuation_key)
        lines = partial_boundary_lines(state, remaining_width, choice)
        if not lines:
            return state, ()
        last = lines[-1]
        prefix = MappedFreeLogicalLine(last.text[:-1], last.character_sources[:-1])
        emitted = tuple(item for line in (*lines[:-1], prefix) for item in line_items(line))
        normalizer = state.normalizer
        reset: FixedFormNormalizerState | FreeFormNormalizerState
        if isinstance(normalizer, FixedFormNormalizerState):
            reset = replace(normalizer, pending_lines=(), completed_lines=(),
                            continuation_prefix_emitted=True)
        else:
            reset = replace(normalizer, pending_text="", pending_sources=(), completed_lines=())
        return replace(state, normalizer=reset, physical_line=(), physical_fragment=True), emitted

    def choice_boundary_line(
        cursor: _NormalizationCursor,
    ) -> tuple[tuple[MappedFixedLogicalLine | MappedFreeLogicalLine, ...],
               MappedFreeLogicalLine, int] | None:
        if cursor.physical_line or cursor.normalizer.completed_lines:
            return None
        prefix = cursor.pending_prefix
        prefix_text = prefix.text if prefix is not None else ""
        prefix_sources = prefix.character_sources if prefix is not None else ()
        normalizer = cursor.normalizer
        if isinstance(normalizer, FreeFormNormalizerState):
            completed: tuple[MappedFixedLogicalLine | MappedFreeLogicalLine, ...] = ()
            text = prefix_text + normalizer.pending_text
            sources = (*prefix_sources, *normalizer.pending_sources)
            free_format = True
        else:
            logical_lines = normalizer._flush_pending()
            if logical_lines and not logical_lines[-1].text.endswith("\n"):
                return None
            if len(logical_lines) > 1:
                first, *middle, suffix = logical_lines
                if prefix is not None:
                    first_line: MappedFixedLogicalLine | MappedFreeLogicalLine = MappedFreeLogicalLine(
                        prefix.text + first.text,
                        (*prefix.character_sources, *first.character_sources))
                else:
                    first_line = first
                completed = (first_line, *middle)
                text = suffix.text[:-1]
                sources = suffix.character_sources[:-1]
            else:
                completed = ()
                maybe_suffix = logical_lines[0] if logical_lines else None
                text = prefix_text + (maybe_suffix.text[:-1] if maybe_suffix is not None else "")
                sources = (*prefix_sources, *(maybe_suffix.character_sources[:-1] if maybe_suffix is not None else ()))
            free_format = False
        if not text:
            return None
        tokens = FortranLexer(text + "\n", free_format=free_format).tokenize()
        commas = [token for token in tokens
                  if token.kind is TokenKind.DELIMITER and token.value == ","]
        comma_slices = [(start, end) for spelling, start, end in _lexemes(text)
                        if spelling == ","]
        if not commas or len(comma_slices) != len(commas):
            return None
        # The lexer's fixed/free preprocessing can change reported columns.
        # Equal comma counts independently establish the last lexeme's offset;
        # ambiguous Hollerith or comment contents stay on the unsplit path.
        cut = comma_slices[-1][1] - 1
        while cut < len(text) and text[cut].isspace():
            cut += 1
        return completed, MappedFreeLogicalLine(text, tuple(sources)), cut

    def can_factor_choice_boundary(state: _NormalizationState) -> bool:
        if isinstance(state, _ForkedNormalizationCursor):
            return bool(state.alternatives) and all(
                can_factor_choice_boundary(branch.state)
                for branch in state.alternatives)
        return choice_boundary_line(state) is not None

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

        boundary = choice_boundary_line(state)
        if boundary is None:
            raise ValueError("choice boundary lost its mapped logical line")
        completed, line, cut = boundary
        emitted = (*tuple(item for complete in completed for item in line_items(complete)),
                   *line_items(MappedFreeLogicalLine(
                       line.text[:cut], line.character_sources[:cut])))
        remaining = MappedFreeLogicalLine(
            line.text[cut:], line.character_sources[cut:])
        normalizer = state.normalizer
        # This is a token-boundary cut, not a physical/logical line ending.
        # Keep the unfinished list open so the parser can continue it with
        # the selected arm and the following shared suffix.
        reset: FixedFormNormalizerState | FreeFormNormalizerState
        if isinstance(normalizer, FreeFormNormalizerState):
            reset = replace(normalizer, pending_text=remaining.text,
                            pending_sources=remaining.character_sources,
                            completed_lines=())
            prefix = None
        else:
            reset = replace(normalizer, pending_lines=(), completed_lines=(),
                            continuation_prefix_emitted=True)
            prefix = remaining if remaining.text else None
        return replace(state, normalizer=reset, pending_prefix=prefix), emitted

    def state_pending_omp(cur_state: _NormalizationState) -> bool:
        if not isinstance(cur_state, _NormalizationCursor):
            return False
        normalizer = cur_state.normalizer
        if (not isinstance(normalizer, FixedFormNormalizerState)
                or not normalizer.pending_lines):
            return False
        last = "".join(
            tok.spelling for tok in normalizer.pending_lines[-1]
        ).rstrip("\r\n")
        return omp_directive(last) is not None

    first_fixed_cont_cache: dict[tuple[int, int, str, bool], bool | None] = {}
    first_fixed_cont_seqs: dict[int, tuple[_NormalizationInputItem, ...]] = {}

    def _scan_first_fixed_continues(
        seq: tuple[_NormalizationInputItem, ...], start_pos: int, fc_mode: str,
        prev_omp: bool = False,
    ) -> bool | None:
        key = (id(seq), start_pos, fc_mode, prev_omp)
        if key in first_fixed_cont_cache:
            return first_fixed_cont_cache[key]
        first_fixed_cont_seqs[id(seq)] = seq
        idx = start_pos
        n_seq = len(seq)
        res: bool | None = None
        while idx < n_seq:
            cur_item = seq[idx]
            if isinstance(cur_item, SourceChoice):
                arm_results = [
                    _scan_first_fixed_continues(
                        cast(tuple[_NormalizationInputItem, ...], alt.items), 0,
                        fc_mode, prev_omp)
                    for alt in cur_item.alternatives
                ]
                if any(r is True for r in arm_results):
                    res = True
                    break
                is_partial = not is_tautology(cur_item.source_guard)
                if not is_partial and all(r is False for r in arm_results):
                    res = False
                    break
                idx += 1
                continue
            if not isinstance(cur_item, SourceToken):
                # Textual include boundaries carry no column 6. Look through
                # them for the next physical line, which may continue the
                # pending statement on either side of the include.
                idx += 1
                continue
            # Scan physical lines within this contiguous SourceToken run.
            line_chunks: list[str] = []
            decided: bool | None = None
            while idx < n_seq and isinstance(seq[idx], SourceToken):
                sp = cast(SourceToken, seq[idx]).spelling
                if "\n" not in sp and "\r" not in sp:
                    line_chunks.append(sp)
                    idx += 1
                    continue
                for frag in sp.splitlines(keepends=True):
                    line_chunks.append(frag)
                    if frag.endswith(("\n", "\r")):
                        raw_line = "".join(line_chunks).rstrip("\r\n")
                        line_chunks.clear()
                        if (_is_cpp_directive(raw_line)
                                or _SOURCE_FORM_DIRECTIVE.fullmatch(raw_line) is not None):
                            decided = False
                            break
                        if raw_line.strip() == "":
                            continue
                        omp_line = omp_directive(raw_line)
                        if (omp_line is not None and omp_line[1]
                                and not prev_omp):
                            omp_line = None
                        if raw_line[0] in "Cc*!" and omp_line is None:
                            continue
                        prev_omp = omp_line is not None
                        expanded = _expand_fixed_form_tabs(raw_line, fc_mode)
                        decided = len(expanded) >= 6 and expanded[5] not in (" ", "0", "\t")
                        break
                if decided is not None:
                    break
                idx += 1
            if decided is not None:
                res = decided
                break
            if line_chunks:
                # A physical line split by a guarded choice already fixes its
                # own column-6 field once six expanded columns precede the
                # choice; what follows the choice cannot change the marker.
                prefix = "".join(line_chunks)
                omp_line = omp_directive(prefix) if prefix.strip() else None
                if omp_line is not None and omp_line[1] and not prev_omp:
                    omp_line = None
                comment_line = (
                    bool(prefix.strip())
                    and prefix[0] in "Cc*!"
                    and omp_line is None
                )
                if comment_line or _is_cpp_directive(prefix):
                    res = True
                    break
                expanded = _expand_fixed_form_tabs(prefix, fc_mode)
                if len(expanded) >= 6:
                    res = expanded[5] not in (" ", "0", "\t")
                else:
                    res = True
                break
        first_fixed_cont_cache[key] = res
        return res

    def _first_fixed_line_continues_at(
        seq: tuple[_NormalizationInputItem, ...], start_pos: int, fc_mode: str,
        following_continues: bool = False, prev_omp: bool = False,
    ) -> bool:
        scanned = _scan_first_fixed_continues(seq, start_pos, fc_mode, prev_omp)
        return scanned if scanned is not None else following_continues

    def _pending_fixed_is_complete(
        cursor: _NormalizationCursor, seq: tuple[_NormalizationInputItem, ...],
        start_pos: int, following_continues: bool,
    ) -> bool:
        normalizer = cursor.normalizer
        if (not isinstance(normalizer, FixedFormNormalizerState)
                or cursor.physical_line
                or cursor.physical_fragment
                or not normalizer.pending_lines):
            return False
        flushed = normalizer._flush_pending()
        if flushed:
            last_text = flushed[-1].text.rstrip("\r\n")
            if _is_inside_string(last_text) or _is_inside_hollerith(last_text):
                return False
        last_is_omp = bool(flushed) and omp_directive(
            flushed[-1].text.rstrip("\r\n")) is not None
        return not _first_fixed_line_continues_at(
            seq, start_pos, normalizer.fc, following_continues, last_is_omp)

    def _flush_complete_fixed(
        cursor: _NormalizationCursor,
    ) -> tuple[_NormalizationCursor, tuple[SourceItem, ...]]:
        normalizer = cursor.normalizer
        assert isinstance(normalizer, FixedFormNormalizerState)
        lines: tuple[MappedFixedLogicalLine | MappedFreeLogicalLine, ...] = (
            *normalizer.completed_lines, *normalizer._flush_pending())
        prefix = cursor.pending_prefix
        if prefix is not None and lines:
            first_l, *rest_l = lines
            lines = (
                MappedFreeLogicalLine(
                    prefix.text + first_l.text,
                    (*prefix.character_sources, *first_l.character_sources)),
                *rest_l,
            )
            prefix = None
        emitted = tuple(it for line in lines for it in line_items(line))
        reset = replace(
            normalizer,
            pending_lines=(),
            completed_lines=(),
            continuation_prefix_emitted=False,
        )
        return replace(cursor, normalizer=reset, pending_prefix=prefix), emitted

    def normalize_sequence(
        sequence: tuple[_NormalizationInputItem, ...], state: _NormalizationState,
        following_width: int = 0, following_continues: bool = False,
        *,
        boundary_decided: bool = False,
    ) -> tuple[tuple[SourceItem, ...], _NormalizationState]:
        """Consume DAG items into normalized source items.

        ``boundary_decided`` marks the per-branch recursive call made after the
        enclosing cursor already ran the statement-flush, partial-boundary and
        comma-boundary factoring collectively over every live branch.  Running
        those steps again per branch would let one arm commit a line prefix the
        sibling arm could not, breaking the shared cursor invariant.
        """
        output: list[SourceItem] = []
        has_choice = any(isinstance(it, SourceChoice) for it in sequence)
        widths = remaining_physical_widths(sequence, following_width) if has_choice else ()
        entry_defer = (state.defer_statement_flush
                       if isinstance(state, _NormalizationCursor) else False)

        def flush_complete_fixed_state(
            cur_state: _NormalizationState, start_pos: int,
        ) -> tuple[_NormalizationState, tuple[SourceItem, ...]]:
            """Flush complete pending fixed-form lines through any nested fork."""
            if isinstance(cur_state, _NormalizationCursor):
                if _pending_fixed_is_complete(
                    cur_state, sequence, start_pos, following_continues,
                ):
                    return _flush_complete_fixed(cur_state)
                return cur_state, ()
            flushed_branches: list[_NormalizationBranch] = []
            flushed_outputs: list[tuple[SourceItem, ...]] = []
            changed = False
            for br in cur_state.alternatives:
                next_br_state, br_out = flush_complete_fixed_state(
                    br.state, start_pos)
                if next_br_state is not br.state or br_out:
                    changed = True
                flushed_branches.append(
                    _NormalizationBranch(br.arm_id, br.guard, next_br_state))
                flushed_outputs.append(br_out)
            if not changed:
                return cur_state, ()
            factored = factor_branch_outputs(
                tuple(flushed_branches),
                tuple(flushed_outputs),
                cur_state.continuation_key,
            )
            return collapse(
                cur_state.continuation_key, tuple(flushed_branches)), factored

        position = 0
        seq_len = len(sequence)
        while position < seq_len:
            # A nested fork returns a concrete cursor carrying its own defer
            # flag; the flush policy of this sequence is the one that entered.
            if (isinstance(state, _NormalizationCursor)
                    and state.defer_statement_flush != entry_defer):
                state = replace(state, defer_statement_flush=entry_defer)
            item = sequence[position]
            if isinstance(item, SourceToken):
                if isinstance(state, _NormalizationCursor):
                    buf: list[SourceToken] = list(state.physical_line)
                    had_initial = bool(buf)
                    # Batch-collect plain physical lines in FixedForm to avoid O(N^2) tuple copies in feed().
                    if (
                        not had_initial
                        and isinstance(state.normalizer, FixedFormNormalizerState)
                        and not state.include_stack
                        and state.pending_prefix is None
                        and not state.physical_fragment
                        and not state.normalizer.completed_lines
                    ):
                        batch_lines: list[tuple[SourceToken, ...]] = list(state.normalizer.pending_lines)
                        switched = False
                        while position < seq_len:
                            tok = sequence[position]
                            if not isinstance(tok, SourceToken):
                                break
                            spelling = tok.spelling
                            if "\n" not in spelling and "\r" not in spelling:
                                buf.append(tok)
                            else:
                                for fragment in spelling.splitlines(keepends=True):
                                    buf.append(SourceToken(
                                        fragment, tok.origin, tok.macro_epoch,
                                        tok.contributing_origins))
                                    if fragment.endswith(("\n", "\r")):
                                        line_tup = tuple(buf)
                                        buf.clear()
                                        line_text = "".join(t.spelling for t in line_tup).rstrip("\r\n")
                                        directive = _SOURCE_FORM_DIRECTIVE.fullmatch(line_text)
                                        if directive is not None or _is_cpp_directive(line_text):
                                            state = replace(
                                                state,
                                                normalizer=replace(
                                                    state.normalizer,
                                                    pending_lines=tuple(batch_lines),
                                                ),
                                            )
                                            batch_lines.clear()
                                            state, emitted = feed_line(state, line_tup)
                                            output.extend(emitted)
                                            if not isinstance(state.normalizer, FixedFormNormalizerState):
                                                switched = True
                                                position += 1
                                                break
                                        else:
                                            batch_lines.append(line_tup)
                                if switched:
                                    break
                            position += 1
                        if not switched and batch_lines and isinstance(state.normalizer, FixedFormNormalizerState):
                            state = replace(
                                state,
                                normalizer=replace(
                                    state.normalizer,
                                    pending_lines=tuple(batch_lines),
                                ),
                            )
                        if buf:
                            state = replace(state, physical_line=tuple(buf))
                        continue
                    while position < seq_len:
                        tok = sequence[position]
                        if not isinstance(tok, SourceToken):
                            break
                        spelling = tok.spelling
                        if "\n" not in spelling and "\r" not in spelling:
                            buf.append(tok)
                        else:
                            for fragment in spelling.splitlines(keepends=True):
                                buf.append(SourceToken(
                                    fragment, tok.origin, tok.macro_epoch,
                                    tok.contributing_origins))
                                if fragment.endswith(("\n", "\r")):
                                    state, emitted = feed_line(state, tuple(buf))
                                    output.extend(emitted)
                                    buf.clear()
                                    if state.physical_fragment:
                                        state = replace(state, physical_fragment=False)
                        position += 1
                    if buf or had_initial:
                        state = replace(state, physical_line=tuple(buf))
                    continue
                state, emitted = feed_token(state, item)
                output.extend(emitted)
                position += 1
                continue
            if isinstance(item, _IncludeBoundary):
                state, emitted = apply_include_boundary(state, item)
                output.extend(emitted)
                position += 1
                continue
            if not isinstance(item, SourceChoice):
                output.append(item)
                position += 1
                continue
            is_partial_choice = not is_tautology(item.source_guard)
            if not boundary_decided:
                if is_partial_choice:
                    state, pre_flushed = flush_complete_fixed_state(state, position)
                    output.extend(pre_flushed)
                remaining_width = widths[position]
                state, partial_output = factor_partial_boundary(state, remaining_width, item)
                output.extend(partial_output)
                if not fixed_form or _first_fixed_line_continues_at(
                    sequence, position, fc, following_continues,
                    state_pending_omp(state),
                ):
                    state, boundary_output = factor_choice_boundary(state)
                    output.extend(boundary_output)
            if isinstance(state, _ForkedNormalizationCursor):
                branch_outputs: list[tuple[SourceItem, ...]] = []
                branches: list[_NormalizationBranch] = []
                after_continues = (
                    _first_fixed_line_continues_at(
                        sequence, position + 1, fc, following_continues,
                        state_pending_omp(state))
                    if state_has_fixed_normalizer(state)
                    else False
                )
                for branch in state.alternatives:
                    if not arena.may_be_satisfiable(branch.guard):
                        continue
                    child_items, child_state = normalize_sequence(
                        (item,), branch.state, widths[position + 1],
                        after_continues, boundary_decided=True)
                    branch_outputs.append(child_items)
                    branches.append(_NormalizationBranch(
                        branch.arm_id, branch.guard, child_state))
                if branches:
                    output.extend(factor_branch_outputs(
                        tuple(branches), tuple(branch_outputs),
                        state.continuation_key))
                    state = collapse(state.continuation_key, tuple(branches))
                position += 1
                continue

            entry_state = state
            is_fixed_entry = (
                isinstance(state, _NormalizationCursor)
                and isinstance(state.normalizer, FixedFormNormalizerState)
            )
            arm_fc = (
                state.normalizer.fc
                if is_fixed_entry and isinstance(state.normalizer, FixedFormNormalizerState)
                else fc
            )
            after_continues = (
                _first_fixed_line_continues_at(
                    sequence, position + 1, arm_fc, following_continues,
                    state_pending_omp(state))
                if is_fixed_entry
                else False
            )
            alternatives: list[SourceAlternative] = []
            branches = []
            entry_implies_source: bool | None = None
            for alternative in item.alternatives:
                branch_guard = arena.and_(state.guard, alternative.guard)
                if state.guard != arena.true() and not arena.may_be_satisfiable(branch_guard):
                    continue
                branch_state = fork(state, alternative.guard)
                branch_items, branch_state = normalize_sequence(
                    cast(tuple[_NormalizationInputItem, ...],
                         alternative.items), branch_state, widths[position + 1],
                    after_continues)
                if is_partial_choice:
                    branch_state, arm_flushed = flush_complete_fixed_state(
                        branch_state, position + 1)
                    branch_items = (*branch_items, *arm_flushed)
                if can_factor_choice_boundary(branch_state):
                    if entry_implies_source is None:
                        entry_implies_source = arena.provably_implies(
                            entry_state.guard, item.source_guard
                        )
                    if not entry_implies_source:
                        branch_state, arm_boundary = factor_choice_boundary(branch_state)
                        branch_items = (*branch_items, *arm_boundary)
                alternatives.append(SourceAlternative(
                    alternative.arm_id, branch_guard, branch_items))
                branches.append(_NormalizationBranch(
                    alternative.arm_id, branch_guard, branch_state))
            if not branches:
                position += 1
                continue
            state = collapse(item.continuation_key, tuple(branches))
            if isinstance(state, _NormalizationCursor) and (
                state_signature(state) == state_signature(entry_state)
                or arena.provably_implies(entry_state.guard, state.guard)
            ):
                state = replace(
                    state,
                    guard=entry_state.guard,
                    normalizer=replace(
                        state.normalizer, guard=entry_state.guard),
                )
            if (not isinstance(state, _ForkedNormalizationCursor)
                    or any(alternative.items for alternative in alternatives)):
                sole_toplevel = (
                    not output
                    and position + 1 == len(items)
                    and entry_state.guard == arena.true()
                )
                output.extend(factor_branch_outputs(
                    tuple(branches),
                    tuple(alternative.items for alternative in alternatives),
                    item.continuation_key,
                    None if sole_toplevel else entry_state.guard))
            position += 1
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
    return _merge_split_source_choices((*output, *final_output))


def _merge_split_source_choices(
    items: tuple[SourceItem, ...],
) -> tuple[SourceItem, ...]:
    """Recombine consecutive fragments of one split guarded choice.

    A guarded choice whose arms leave pending fixed-form statements in
    differing normalizer states is materialized lazily: the arm output
    emitted at one boundary and the output flushed at a later boundary become
    two adjacent ``SourceChoice`` nodes carrying the same continuation key
    and matching arm identities.  Each fragment is a slice of the same choice,
    so concatenating the corresponding arms restores the single choice its
    key denotes.  Choices in different arms (repeated projections under
    disjoint guards) are never adjacent siblings and stay distinct.
    """
    rebuilt: list[SourceItem] = []
    for item in items:
        if isinstance(item, SourceChoice):
            merged_alternatives = tuple(
                SourceAlternative(
                    alternative.arm_id, alternative.guard,
                    _merge_split_source_choices(alternative.items),
                    alternative.diagnostic)
                for alternative in item.alternatives)
            if any(
                    new_arm.items is not old_arm.items
                    for new_arm, old_arm in zip(
                        merged_alternatives, item.alternatives, strict=True)):
                item = SourceChoice(
                    merged_alternatives, item.continuation_key,
                    item.source_guard)
        if (isinstance(item, SourceChoice) and rebuilt
                and isinstance(rebuilt[-1], SourceChoice)
                and _same_split_choice_fragments(rebuilt[-1], item)):
            previous = cast(SourceChoice, rebuilt[-1])
            merged_items = tuple(
                _merge_split_source_choices(
                    (*previous_arm.items, *next_arm.items))
                for previous_arm, next_arm in zip(
                    previous.alternatives, item.alternatives, strict=True))
            rebuilt[-1] = SourceChoice(
                tuple(
                    SourceAlternative(
                        previous_arm.arm_id, previous_arm.guard, arm_items,
                        previous_arm.diagnostic)
                    for previous_arm, arm_items in zip(
                        previous.alternatives, merged_items, strict=True)),
                previous.continuation_key, previous.source_guard)
        else:
            rebuilt.append(item)
    return tuple(rebuilt)


def _same_split_choice_fragments(
    first: SourceChoice, second: SourceChoice,
) -> bool:
    if (first.continuation_key != second.continuation_key
            or first.source_guard != second.source_guard
            or len(first.alternatives) != len(second.alternatives)):
        return False
    return all(
        left.arm_id == right.arm_id and left.guard == right.guard
        and left.diagnostic == right.diagnostic
        for left, right in zip(
            first.alternatives, second.alternatives, strict=True))

def _code_token_mask(
    tokens: tuple[SourceToken, ...],
    code_spans: tuple[tuple[int, int], ...],
) -> tuple[bool, ...]:
    """Mark each token that begins in program text rather than a comment.

    A token belongs to program text when its first character lies in a
    ``comment_free_spans`` range.  Comment tokens still flow into the
    normalized source (they are retained losslessly), but macro expansion
    never scans them: translation phase 3 removes them first.
    """
    mask: list[bool] = []
    offset = 0
    for token in tokens:
        mask.append(bool(token.spelling) and _in_spans(offset, code_spans))
        offset += len(token.spelling)
    return tuple(mask)


def _blank_span_tokens(
    tokens: tuple[SourceToken, ...],
    spans: tuple[tuple[int, int], ...],
) -> tuple[SourceToken, ...]:
    """Replace the characters inside *spans* with spaces.

    Translation phase 3 removes C block comments before the Fortran tokenizer
    runs (C11 6.4/3), so a ``/* ... */`` body must never reach the Fortran
    prescanner: free-form re-lexing would read its prose as operators and
    identifiers and the scanner's blank-insensitive name merge (``July 2020``
    -> ``July2020``) could produce a token with no contiguous source span.
    Replacing the characters (rather than deleting them) keeps every token's
    origin span and the run's character offsets intact; whitespace is never
    program text.
    """
    if not spans:
        return tokens
    blanked: list[SourceToken] = []
    offset = 0
    for token in tokens:
        spelling = token.spelling
        end = offset + len(spelling)
        if not spelling or not any(
                start < end and stop > offset for start, stop in spans):
            blanked.append(token)
            offset = end
            continue
        chars = list(spelling)
        for start, stop in spans:
            for position in range(max(start, offset), min(stop, end)):
                chars[position - offset] = " "
        blanked.append(SourceToken(
            "".join(chars), token.origin, token.macro_epoch,
            token.contributing_origins))
        offset = end
    return tuple(blanked)


def _token_dag_from_events(
    events: tuple[SourceEvent | _IncludeBoundary, ...],
    snapshots: SourceMacroEnvironmentIndex | None = None,
    diagnostics: list[SourceMacroCandidateDiagnostic] | None = None,
    candidate_names: set[str] | None = None,
    candidate_universe_complete: bool = False,
    arena: GuardArena | None = None,
    invocations: list[SourceMacroInvocation] | None = None,
    fixed_form: bool = False,
    cpp: bool = True,
) -> tuple[_NormalizationInputItem, ...]:
    if arena is None:
        raise ValueError("token-DAG construction requires an authoritative GuardArena")
    output: list[_NormalizationInputItem] = []
    output_stack: list[list[_NormalizationInputItem]] = [output]
    choice_stack: list[dict[str, object]] = []
    block_comment_open = False
    c_include_depth = 0
    in_fixed = fixed_form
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
            if event.kind is SourceIncludeKind.CPP:
                c_include_depth += 1 if event.entering else -1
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
        # Translation phase 3 removes C block comments before the Fortran
        # tokenizer sees the text (C11 6.4/3); gfortran's traditional cpp
        # knows only the C comment forms.  A `/* ... */` body is therefore
        # not Fortran source at all — in free form its prose would re-lex as
        # operators and identifiers (``July 2020`` -> ``July2020``), a token
        # with no contiguous source span.  Blank the comment characters
        # before both the macro rescan and the normalizer, from the same
        # authority that already decides where comments live.
        text = "".join(token.spelling for token in tokens)
        if text.lstrip().startswith("!"):
            form_directive = _SOURCE_FORM_DIRECTIVE.fullmatch(text.rstrip("\r\n"))
            if form_directive is not None and not block_comment_open:
                # `!dir$ fixed|free` governs the following lines; track it in
                # both directions so column-1 comment masking matches the
                # source form.  A line inside a multi-line block comment is
                # comment text, not a directive.
                in_fixed = form_directive.group(1).lower() == "fixed"
        strip_c_comments = cpp or c_include_depth > 0
        block_open_before = block_comment_open
        if strip_c_comments:
            block_spans, block_comment_open = block_comment_spans(
                text, fixed_form=in_fixed, in_block_comment=block_open_before)
            tokens = _blank_span_tokens(tokens, block_spans)
        else:
            block_spans = ()
            block_comment_open = False
        if snapshots is None:
            output_stack[-1].extend(tokens)
            continue
        # Translation phase 3 also means a macro name inside a `!` comment or
        # a `/* */` body is not a macro use, and a candidate name appearing
        # there cannot make the source depend on the macro universe.  Comment
        # tokens are still retained in the normalized output (as blanks);
        # only the expansion scan is restricted.
        code_mask: tuple[bool, ...] | None = None
        if block_spans or line_has_comment_syntax(text, fixed_form=in_fixed):
            code_spans, _ends_in_block = comment_free_spans(
                text, fixed_form=in_fixed, in_block_comment=block_open_before,
                strip_block_comments=strip_c_comments)
            code_mask = _code_token_mask(tokens, code_spans)
        output_stack[-1].extend(_expand_macro_tokens(
            tokens, event.guard, snapshots,
            diagnostics, candidate_names,
            candidate_universe_complete, arena, invocations,
            SourceMacroInvocationRoot(event.origin), code_mask))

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
        replacement: tuple[SourceToken, ...]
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
        try:
            replacement = _apply_token_pastes(
                replacement, token, operators=(_COMMENT_PASTE,))
        except _MacroReplacementError as exc:
            replacement = (token,)
            diagnostic = ("SOURCE_MACRO_REPLACEMENT_INVALID", str(exc))
        consumed = index + 1
    expansion_key = (_identity_key(value.origin)
                     if isinstance(value, SourceMacroDefinitionValue)
                     else _identity_key(value.candidate_id))
    expansion = ExpansionID(
        token.origin.expansion_id,
        ("macro", *expansion_key, token.spelling,
         *token.origin.local_site_key()),
        ordinal,
    )
    replacement = tuple(_macro_expansion_token(part, token, expansion)
                        for part in replacement)
    return _MacroBindingReplacement(replacement, consumed, diagnostic)


def _expand_macro_tokens_rec(
    items: tuple[SourceToken, ...],
    stack: tuple[str, ...],
    active_guard: GuardID,
    depth: int,
    scan_context: SourceMacroInvocationRoot | MacroExpansionArmID,
    offset: int,
    snapshot: SourceMacroEnvironmentIndex,
    diagnostics: list[SourceMacroCandidateDiagnostic] | None,
    candidate_names: set[str],
    candidate_universe_complete: bool,
    arena: GuardArena,
    invocations: list[SourceMacroInvocation] | None,
    context: SourceMacroInvocationRoot | MacroExpansionArmID,
    code_mask: tuple[bool, ...] | None = None,
) -> tuple[SourceItem, ...]:
    if depth > 128:
        if diagnostics is not None and items:
            diagnostics.append(SourceMacroCandidateDiagnostic(
                items[0].origin, active_guard, stack[-1] if stack else "",
                "SOURCE_MACRO_EXPANSION_DEPTH",
                "macro rescan exceeded the bounded expansion depth"))
        return items
    for index, token in enumerate(items):
        if code_mask is not None and not code_mask[index]:
            continue
        sp = token.spelling
        if not sp or not (sp[0].isalpha() or sp[0] == "_") or _IDENT_RE.fullmatch(sp) is None:
            continue
        bindings = snapshot.lookup(token.macro_epoch, token.spelling)
        if not bindings:
            if (not candidate_universe_complete
                    and _is_declaration_prefix_macro(
                        items, index,
                        arena=arena, active_guard=active_guard, code_mask=code_mask,
                    )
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
            if not arena.may_be_satisfiable(branch_guard):
                continue
            value = binding.value
            projected = macro_binding_replacement(items, index, value, ordinal)
            if projected is None:
                continue
            if not alternatives and invocations is not None:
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
                nested_replacement = _expand_macro_tokens_rec(
                    replacement, (*stack, token.spelling), branch_guard,
                    depth + 1, MacroExpansionArmID(
                        token.origin, token.macro_epoch, token.spelling, ordinal),
                    0, snapshot, diagnostics, candidate_names,
                    candidate_universe_complete, arena, invocations, context)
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
        suffix = _expand_macro_tokens_rec(
            tuple(items[continuation_position:]), stack,
            active_guard, depth + 1, scan_context,
            offset + continuation_position,
            snapshot, diagnostics, candidate_names,
            candidate_universe_complete, arena, invocations, context,
            None if code_mask is None else code_mask[continuation_position:])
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


def _expand_macro_tokens(
    tokens: tuple[SourceToken, ...], guard: GuardID,
    snapshot: SourceMacroEnvironmentIndex | None,
    diagnostics: list[SourceMacroCandidateDiagnostic] | None = None,
    candidate_names: set[str] | None = None,
    candidate_universe_complete: bool = False,
    arena: GuardArena | None = None,
    invocations: list[SourceMacroInvocation] | None = None,
    context: SourceMacroInvocationRoot | MacroExpansionArmID | None = None,
    code_mask: tuple[bool, ...] | None = None,
) -> tuple[SourceItem, ...]:
    """Expand guarded macro definitions without selecting a build variant."""
    if snapshot is None:
        return tokens
    if arena is None:
        raise ValueError("macro expansion requires the token-DAG GuardArena")
    if context is None:
        raise ValueError("macro rescan has no source event context")
    return _expand_macro_tokens_rec(
        tokens, (), guard, 0, context, 0,
        snapshot, diagnostics, candidate_names or set(),
        candidate_universe_complete, arena, invocations, context,
        code_mask,
    )


_NON_MACRO_DECLARATION_PREFIXES = frozenset({
    "integer", "real", "logical", "character", "complex", "type",
    "class", "procedure", "double", "doubleprecision", "doublecomplex",
    # F2018 access, import, and attribute specification statements may start
    # with these keywords before an optional `::` and a name list.
    "public", "private", "import", "allocatable", "asynchronous",
    "codimension", "contiguous", "dimension", "external", "intrinsic",
    "optional", "pointer", "protected", "save", "target", "value", "volatile",
    # Other specification statements with the same leading `keyword ::`
    # shape, including type-bound procedure and enumeration statements.
    "use", "generic", "final", "enumerator",
})

_NON_MACRO_STATEMENT_KEYWORDS = _NON_MACRO_DECLARATION_PREFIXES | frozenset({
    "subroutine", "function", "program", "module", "submodule", "block",
    "blockdata", "end", "call", "include", "common", "equivalence", "data",
    "parameter", "implicit", "print", "read", "write", "open", "close",
    "inquire", "backspace", "rewind", "endfile", "stop", "error", "return",
    "goto", "go", "do", "if", "else", "elseif", "endif", "select", "case",
    "where", "elsewhere", "endwhere", "forall", "endforall", "cycle", "exit",
    "allocate", "deallocate", "nullify", "assign", "format", "entry",
    "contains", "interface", "abstract", "enum", "sequence", "intent",
    "bind", "pure", "elemental", "impure", "recursive", "non_recursive",
    "byte", "sync", "lock", "unlock", "critical", "associate", "change",
    "flush", "wait", "namelist", "structure", "record", "union", "map",
    "automatic", "static", "continue", "pause", "enddo", "endselect",
    "endtype", "endinterface", "endsubroutine", "endfunction", "endprogram",
    "endmodule", "endsubmodule", "endblock", "endblockdata", "endenum",
    "endassociate", "endcritical", "endprocedure", "then", "default",
    "precision", "kind", "len", "only", "operator", "assignment",
    "nopass", "pass", "deferred", "non_overridable", "extends", "bind",
    "recursive", "result", "while", "concurrent", "do", "to", "forall",
})


def _is_declaration_prefix_macro(
    tokens: tuple[SourceToken, ...],
    index: int,
    *,
    arena: GuardArena | None = None,
    active_guard: GuardID | None = None,
    code_mask: tuple[bool, ...] | None = None,
) -> bool:
    """Recognize `DECL :: name` or guarded external type-spec `MACRO name`.

    For the space-separated F77/F90 form (`MACRO name`), require that
    *active_guard* strictly implies ``defined(MACRO)`` so ordinary undeclared
    identifiers or bogus syntax outside a defining preprocessor guard are not
    misclassified as missing macro inputs.
    """
    token = tokens[index]
    low = token.spelling.lower()
    if low in _NON_MACRO_DECLARATION_PREFIXES:
        return False
    before = index - 1
    while before >= 0 and tokens[before].spelling.isspace():
        before -= 1
    if (before >= 0
            and tokens[before].spelling != ";"
            and tokens[before].origin.source_span.start_line == token.origin.source_span.start_line):
        return False
    after = index + 1
    while after < len(tokens) and tokens[after].spelling.isspace():
        after += 1
    if after >= len(tokens):
        return False
    if code_mask is not None and not code_mask[after]:
        return False
    if tokens[after].spelling == "::":
        return True
    if (arena is not None and active_guard is not None
            and low not in _NON_MACRO_STATEMENT_KEYWORDS
            and tokens[after].origin.source_span.start_line == token.origin.source_span.start_line
            and _IDENT_RE.fullmatch(tokens[after].spelling) is not None
            and arena.implies_macro_defined(active_guard, token.spelling)):
        return True
    return False


def _macro_expansion_token(
    token: SourceToken, invocation: SourceToken, expansion: ExpansionID,
) -> SourceToken:
    origin = OriginID(token.origin.file_id, token.origin.source_span, expansion)
    return SourceToken(token.spelling, origin, invocation.macro_epoch)


def _substitute_function_macro(
    replacement: tuple[SourceToken, ...],
    arguments: dict[str, tuple[SourceToken, ...]],
    invocation: SourceToken,
) -> tuple[SourceToken, ...]:
    """Apply # and ## before the ordinary recursive macro rescan."""
    # Normalize pastes into `##`: the `_COMMENT_PASTE` sentinel that
    # `_replacement_tokens` emits for the traditional-cpp `wrap_/**/PROCEDURE`
    # idiom, and the literal `/**/` sequence still present in an externally
    # supplied (`-D`) replacement, which this layer does not strip.
    normalized_repl: list[SourceToken] = []
    ri = 0
    while ri < len(replacement):
        if (ri + 3 < len(replacement)
                and replacement[ri].spelling == "/"
                and replacement[ri + 1].spelling == "*"
                and replacement[ri + 2].spelling == "*"
                and replacement[ri + 3].spelling == "/"):
            normalized_repl.append(SourceToken(
                "##", replacement[ri].origin, invocation.macro_epoch))
            ri += 4
            continue
        if replacement[ri].spelling == _COMMENT_PASTE:
            normalized_repl.append(SourceToken(
                "##", replacement[ri].origin, invocation.macro_epoch))
            ri += 1
            continue
        normalized_repl.append(replacement[ri])
        ri += 1
    replacement = tuple(normalized_repl)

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

    return _apply_token_pastes(substituted, invocation)


def _apply_token_pastes(
    substituted: tuple[SourceToken, ...] | list[SourceToken],
    invocation: SourceToken,
    *, operators: tuple[str, ...] = ("##",),
) -> tuple[SourceToken, ...]:
    """Resolve every paste operator in a replacement against its neighbours.

    The operators are either the source ``##``, resolved after parameter
    substitution in a function-like macro, or the ``_COMMENT_PASTE`` sentinel
    that ``_replacement_tokens`` inserts for the traditional-cpp ``a/**/b``
    idiom.  Which are resolved is the caller's choice: an object-like macro
    resolves only the idiom (a literal ``##`` passes through, as gfortran
    does), while a function-like macro resolves ``##``.  A paste must still
    form exactly one preprocessing token.
    """
    placemarker = "\x00macro-placemarker"
    substituted = list(substituted)
    paste_positions = [i for i, token in enumerate(substituted)
                       if token.spelling in operators]
    while paste_positions:
        paste = paste_positions[0]
        left = paste - 1
        while left >= 0 and substituted[left].spelling.isspace():
            left -= 1
        right = paste + 1
        while right < len(substituted) and substituted[right].spelling.isspace():
            right += 1
        if left < 0 or right >= len(substituted):
            raise _MacroReplacementError("paste operator must have a token on both sides")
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
                           if token.spelling in operators]
    return tuple(token for token in substituted if token.spelling != placemarker)
