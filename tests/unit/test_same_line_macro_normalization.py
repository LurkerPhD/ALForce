"""Safe physical-line boundaries preserve independent source choices."""

from dataclasses import fields, is_dataclass

import pytest

from src.hir.guards import GuardArena, Proof
from src.hir.semantic_values import ExpansionID, OriginID, SourceSpan
from src.hir.source_event_builder import (
    _file_id, _normalize_expanded_source_items, _tokens,
    build_source_event_bundle, token_dag_from_source_bundle,
)
import src.hir.source_event_builder as event_builder
from src.hir.source_model import (
    ArmID, MacroEpochID, MacroExpansionArmID, SourceAlternative, SourceChoice,
    SourceDummyArgument, SourceFieldValueChoice, SourceGuardedOrdinal,
    SourceScalarValue, SourceSyntaxClass, SourceToken,
)
from src.hir.source_normalization import FixedFormNormalizerState, FreeFormNormalizerState
from src.hir.source_program_builder import (
    build_source_program, source_program_from_data, source_program_to_data,
)
from src.lexer.lexer import FortranLexer, TokenKind
from src.parser.guarded import parse_token_dag
from src.parser.parser import FortranParser


def _instances(value, kind):
    if isinstance(value, kind):
        yield value
    if is_dataclass(value):
        for field in fields(value):
            yield from _instances(getattr(value, field.name), kind)
    elif isinstance(value, tuple):
        for item in value:
            yield from _instances(item, kind)


def _build(source, fixed, monkeypatch):
    path = "/src/same-line.F" if fixed else "/src/same-line.F90"
    bundle = build_source_event_bundle(source, path, lambda *_: None, lambda *_: None)
    raw = []
    original = event_builder._normalize_expanded_source_items

    def capture(items, *args, **kwargs):
        raw.append(items)
        return original(items, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(event_builder, "_normalize_expanded_source_items", capture)
        dag = token_dag_from_source_bundle(bundle)
    syntax = parse_token_dag(dag, source_path=path, free_format=not fixed)
    program = build_source_program(syntax, bundle, dag)
    assert source_program_from_data(source_program_to_data(program)) == program
    assert len(raw) == 1
    return raw[0], dag, program


def _mapping(slot):
    return {entry.key: entry.value for entry in slot.value.entries}


def _params(program):
    node = next(node for node in program.nodes
                if node.syntax_class is SourceSyntaxClass.SUBROUTINE)
    return next(field.items for field in node.fields if field.field_key == ("params",))


@pytest.mark.parametrize("fixed", [False, True])
@pytest.mark.parametrize("count", range(1, 7))
def test_same_physical_line_has_exact_independent_choices_and_one_shared_suffix(fixed, count, monkeypatch):
    definitions = "".join(
        f"#if SLOT_{i}\n#define D{i} left{i}\n#else\n#define D{i} right{i}\n#endif\n"
        for i in range(count))
    pad = "      " if fixed else ""
    separator = "," if fixed else ", "
    source = definitions + pad + "subroutine worker(" + separator.join(
        f"D{i}" for i in range(count)) + ")\n" + pad + "return\n" + pad + "end subroutine worker\n"
    from src.parser.statement_kernel import StatementKernel
    from src.parser.production_machine import SimpleStatementPhase

    returns = []
    original = StatementKernel._step_simple_statement

    def count_return(self, machine, item, frame):
        if frame.phase is SimpleStatementPhase.ENTER:
            obs = item.cursor.peek()
            if obs is not None and getattr(obs, "value", "").upper() == "RETURN":
                returns.append(True)
        return original(self, machine, item, frame)

    monkeypatch.setattr(StatementKernel, "_step_simple_statement", count_return)
    raw, dag, program = _build(source, fixed, monkeypatch)
    raw_choices = [choice for choice in _instances(raw, SourceChoice)
                   if isinstance(choice.alternatives[0].arm_id, MacroExpansionArmID)]
    choices = tuple(_instances(dag.items, SourceChoice))
    fields_ = tuple(_instances(program.nodes, SourceFieldValueChoice))
    assert len(raw_choices) == len(choices) == len(fields_) == count
    assert len(returns) == 1
    assert sum(token.spelling == ")" for token in _instances(dag.items, SourceToken)) == 1
    assert sum(node.syntax_class is SourceSyntaxClass.RETURN for node in program.nodes) == 1
    assert len(_params(program)) == count
    for i, (original_choice, choice, field) in enumerate(zip(raw_choices, choices, fields_, strict=True)):
        expected = tuple((arm.arm_id, arm.guard) for arm in original_choice.alternatives)
        assert tuple((arm.arm_id, arm.guard) for arm in choice.alternatives) == expected
        assert tuple((arm.arm_id, arm.guard) for arm in field.alternatives) == expected
        assert field.source_guard == choice.source_guard == original_choice.source_guard
        for arm_index, (raw_arm, dag_arm, field_arm) in enumerate(zip(
                original_choice.alternatives, choice.alternatives, field.alternatives, strict=True)):
            name = f"{'left' if arm_index == 0 else 'right'}{i}"
            raw_token = next(token for token in raw_arm.items if token.spelling == name)
            token = next(token for token in dag_arm.items if isinstance(token, SourceToken)
                         and token.spelling == name)
            assert token.origin == raw_token.origin
            assert token.macro_epoch == raw_token.macro_epoch
            assert raw_token.origin in token.contributing_origins
            slots = tuple(_instances(field_arm.value, SourceDummyArgument))
            assert len(slots) == 1
            assert _mapping(slots[0])["name"] == SourceScalarValue(name.upper())
            assert slots[0].source_tokens[0].origin == raw_token.origin
            assert slots[0].source_guard == raw_arm.guard


@pytest.mark.parametrize("fixed", [False, True])
@pytest.mark.parametrize("inside", [False, True])
def test_shared_and_arm_local_commas_keep_alternate_return_profiles(fixed, inside, monkeypatch):
    count = 3
    definitions = "".join(
        f"#if SLOT_{i}\n#define D{i} *,*{',' if inside else ''}\n"
        f"#else\n#define D{i} name{i}{',' if inside else ''}\n#endif\n"
        for i in range(count))
    pad = "      " if fixed else ""
    middle = (" ".join(f"D{i}" for i in range(count)) + " *" if inside
              else ",".join(f"D{i}" for i in range(count)) + ",*")
    raw, dag, program = _build(definitions + pad + "subroutine worker(*," + middle + ")\n"
                               + pad + "end subroutine worker\n", fixed, monkeypatch)
    choices = tuple(_instances(dag.items, SourceChoice))
    params = _params(program)
    assert len(choices) == count
    assert len(params) == count + 2
    assert all(isinstance(value, SourceFieldValueChoice) for value in params[1:-1])
    suffix = params[-1]
    index = _mapping(suffix)["index"]
    assert isinstance(index, SourceGuardedOrdinal)
    assert index.base == 2
    assert len(index.increments) == count
    arena = GuardArena.from_snapshot(program.guard_domain)
    for arm_index, expected in ((0, 2 + count * 2), (1, 2)):
        guard = arena.and_(*(choice.alternatives[arm_index].guard for choice in choices))
        assert index.base + sum(term.increment for term in index.increments
                                if arena.implies(guard, term.guard) is Proof.YES) == expected
    raw_choices = [choice for choice in _instances(raw, SourceChoice)
                   if isinstance(choice.alternatives[0].arm_id, MacroExpansionArmID)]
    for original, normalized in zip(raw_choices, choices, strict=True):
        for original_arm, arm in zip(original.alternatives, normalized.alternatives, strict=True):
            if inside:
                source_commas = [token.origin for token in original_arm.items if token.spelling == ","]
                assert source_commas
                assert [token.origin for token in arm.items if isinstance(token, SourceToken)
                        and token.spelling == ","] == source_commas


@pytest.mark.parametrize("fixed", [False, True])
def test_related_nested_macro_remains_nested_and_adjacent_macro_is_shared(fixed, monkeypatch):
    definitions = ("#if INNER\n#define A *,*,\n#else\n#define A name,\n#endif\n"
                   "#if OUTER\n#define OUT A\n#else\n#define OUT peer,\n#endif\n"
                   "#if INDEPENDENT\n#define B *,\n#else\n#define B other,\n#endif\n")
    pad = "      " if fixed else ""
    _raw, dag, program = _build(definitions + pad + "subroutine worker(*,OUT B *)\n"
                                + pad + "end subroutine worker\n", fixed, monkeypatch)
    choices = tuple(_instances(dag.items, SourceChoice))
    assert len(choices) == 3
    assert len(_params(program)) == 4
    outer, nested, independent = choices
    assert outer.alternatives[0].arm_id.macro_name == "OUT"
    assert nested.alternatives[0].arm_id.macro_name == "A"
    assert independent.alternatives[0].arm_id.macro_name == "B"
    assert all(independent not in tuple(_instances(arm.items, SourceChoice))
               for arm in outer.alternatives)
    arena = GuardArena.from_snapshot(program.guard_domain)
    assert arena.implies(nested.source_guard, outer.alternatives[0].guard) is Proof.YES
    index = _mapping(_params(program)[-1])["index"]
    assert isinstance(index, SourceGuardedOrdinal)
    for outer_arm, inner_arm, independent_arm, expected in ((0, 0, 0, 5), (0, 1, 1, 2), (1, 0, 0, 3)):
        guard = arena.and_(outer.alternatives[outer_arm].guard,
                           independent.alternatives[independent_arm].guard,
                           nested.alternatives[inner_arm].guard if outer_arm == 0 else arena.true())
        assert index.base + sum(term.increment for term in index.increments
                                if arena.implies(guard, term.guard) is Proof.YES) == expected


@pytest.mark.parametrize("fixed", [False, True])
def test_physical_continuation_after_partial_cut_keeps_header_and_lineage(fixed, monkeypatch):
    definitions = "".join(f"#if A{i}\n#define D{i} l{i}\n#else\n#define D{i} r{i}\n#endif\n"
                          for i in range(3))
    header = ("      subroutine worker(D0,D1,\n     1 D2,tail)\n" if fixed else
              "subroutine worker(D0,D1, &\n &D2,tail)\n")
    pad = "      " if fixed else ""
    _raw, dag, program = _build(definitions + header + pad + "return\n" + pad
                                + "end subroutine worker\n", fixed, monkeypatch)
    assert len(tuple(_instances(dag.items, SourceChoice))) == 3
    assert len(_params(program)) == 4
    tail = _params(program)[-1]
    assert _mapping(tail)["name"] == SourceScalarValue("TAIL")
    assert tail.source_tokens[0].origin.source_span.start_line == len(definitions.splitlines()) + 2
    closing = next(token for token in _instances(dag.items, SourceToken) if token.spelling == ")")
    assert closing.origin.source_span.start_line == len(definitions.splitlines()) + 2


def _lexical(text, fixed):
    return tuple((token.kind, token.value) for token in FortranLexer(text, free_format=not fixed).tokenize()
                 if token.kind not in (TokenKind.EOF, TokenKind.EOL))


def _local_dag(prefix, arms, suffix):
    arena = GuardArena()
    file = _file_id("/src/lexical-boundary.F")
    expansion = ExpansionID(None, ("lexical",), 0)
    origin = OriginID(file, SourceSpan(0, 0, 0, 0), expansion)
    epoch = MacroEpochID(origin, None)
    sequence = list(_tokens(prefix, file, expansion, 1, epoch))
    guards = []
    for i, replacements in enumerate(arms):
        guard = arena.atom(("local-choice", i), (), ("active",))
        guards.append(guard)
        conditional = OriginID(file, SourceSpan(i + 2, 1, i + 2, 1), expansion)
        sequence.append(SourceChoice(tuple(SourceAlternative(
            ArmID(conditional, n), branch, _tokens(text, file, expansion, i + 2, epoch))
            for n, (branch, text) in enumerate(zip((guard, arena.not_(guard)), replacements, strict=True))),
            ("local", i), arena.true()))
    sequence.extend(_tokens(suffix, file, expansion, 5, epoch))
    return tuple(sequence), arena, guards


def _project(items, guard, arena):
    result = []
    for item in items:
        if isinstance(item, SourceToken):
            result.append(item)
        elif isinstance(item, SourceChoice):
            matches = [arm for arm in item.alternatives if arena.implies(guard, arm.guard) is Proof.YES]
            assert len(matches) == 1
            result.extend(_project(matches[0].items, guard, arena))
    return tuple(result)


@pytest.mark.parametrize("fixed", [False, True])
@pytest.mark.parametrize("kind", ["quote", "hollerith", "comment", "identifier"])
def test_comma_inside_lexical_data_never_becomes_a_cut(fixed, kind):
    pad = "      " if fixed else ""
    pieces = {
        "quote": (("'AB,", "'CD,"), ("EF'", "GH'")),
        "hollerith": (("4HAB,", "4HCD,"), ("X", "Y")),
        "comment": (("1 ! ignored,", "2 ! ignored,"), ("BAD", "WORSE")),
        "identifier": (("LE", "RI"), ("FT", "GHT")),
    }
    prefix = "subroutine worker(" if kind == "identifier" else "print *,"
    suffix = ")\n" if kind == "identifier" else "\n"
    items, arena, guards = _local_dag(pad + prefix, pieces[kind], suffix)
    normalized = _normalize_expanded_source_items(items, arena, fixed_form=fixed, fc="gfortran", fpp=True)
    for active in (True, False):
        guard = arena.and_(*(atom if active else arena.not_(atom) for atom in guards))
        source_tokens = _project(items, guard, arena)
        state = (FixedFormNormalizerState(guard) if fixed else FreeFormNormalizerState(guard))
        expected = state.feed(source_tokens).finish().lines
        actual = "".join(token.spelling for token in _project(normalized, guard, arena))
        assert _lexical(actual, fixed) == _lexical("".join(line.text for line in expected), fixed)
        if kind == "comment":
            assert "BAD" not in actual and "WORSE" not in actual


@pytest.mark.parametrize("fc,fpp", [("gfortran", True), ("ifort", False)])
@pytest.mark.parametrize("prefix", ["      X=" + " " * 58, "\tX=" + " " * 58])
def test_fixed_column_72_difference_preserves_guard_local_normalization(fc, fpp, prefix):
    items, arena, guards = _local_dag(prefix, (("A,", "LONG,"), ("B", "CC")), "\n     1 + 1\n")
    normalized = _normalize_expanded_source_items(items, arena, fixed_form=True, fc=fc, fpp=fpp)
    for first, second in ((True, True), (False, True), (True, False), (False, False)):
        guard = arena.and_(guards[0] if first else arena.not_(guards[0]),
                           guards[1] if second else arena.not_(guards[1]))
        projected = _project(items, guard, arena)
        # Feed actual physical cards to the same existing column/continuation authority.
        lines, current = [], []
        for token in projected:
            for fragment in token.spelling.splitlines(keepends=True):
                current.append(SourceToken(fragment, token.origin, token.macro_epoch))
                if fragment.endswith(("\n", "\r")):
                    lines.append(tuple(current))
                    current = []
        if current:
            lines.append(tuple(current))
        state = FixedFormNormalizerState(guard, fc=fc, fpp=fpp)
        for line in lines:
            state = state.feed(line)
        expected = "".join(line.text for line in state.finish().lines)
        actual = "".join(token.spelling for token in _project(normalized, guard, arena))
        assert _lexical(actual, True) == _lexical(expected, True)
