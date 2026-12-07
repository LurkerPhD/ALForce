"""Exact canonical token projection from normalized source DAGs."""

from __future__ import annotations

import pytest

from alforce.hir.guards import GuardArena
from alforce.hir.source_event_builder import (
    build_source_event_bundle,
    token_dag_from_source_bundle,
)
from alforce.hir.source_model import (
    ArmID,
    SourceAlternative,
    SourceChoice,
    SourceForm,
    SourceToken,
)
from alforce.lexer.lexer import Token, TokenKind
from alforce.parser.production_cursor import (
    CanonicalSourceInput,
    CanonicalTokenChoice,
    ReadToken,
    SourceArmPathEntry,
)
from alforce.parser.source_cursor_adapter import (
    _reject_choice_boundary_joins,
    build_canonical_source_input,
)


def _build_dag(
    text: str,
    path: str = "/src/adapter.f90",
    *,
    include_text: dict[str, str] | None = None,
    fixed_form: bool | None = None,
    fpp: bool = True,
):
    include_text = include_text or {}
    bundle = build_source_event_bundle(
        text, path,
        lambda name, _including: f"/src/{name}" if name in include_text else None,
        lambda included: include_text.get(included.removeprefix("/src/")),
    )
    dag = token_dag_from_source_bundle(
        bundle, fixed_form=fixed_form, fpp=fpp)
    return bundle, dag


def _read_tokens(value: CanonicalSourceInput) -> list[ReadToken]:
    result: list[ReadToken] = []
    for item in value.items:
        if isinstance(item, ReadToken):
            result.append(item)
        elif isinstance(item, CanonicalTokenChoice):
            for alternative in item.alternatives:
                result.extend(_read_tokens(alternative.input))
    return result


def _source_tokens(items):
    result = []
    for item in items:
        if isinstance(item, SourceToken):
            result.append(item)
        elif isinstance(item, SourceChoice):
            for alternative in item.alternatives:
                result.extend(_source_tokens(alternative.items))
    return result


def test_free_adapter_maps_split_suffix_prefix_and_numeric_normalization():
    bundle, dag = _build_dag(
        "program p\nx = 3_8\ny = 0. 0D0\nz = wp_'text'\nend program p\n")
    adapted = build_canonical_source_input(dag, "/src/adapter.f90", dag.normalization)
    source_tokens = _source_tokens(dag.items)
    reads = _read_tokens(adapted)

    numeric_kind = next(token for token in reads if token.lexeme == "3_8")
    assert numeric_kind.kind is TokenKind.INTEGER_LIT
    assert "".join(part.spelling for part in numeric_kind.source_slices) == "3_8"
    assert tuple(part.token.spelling for part in numeric_kind.source_slices) == ("3", "_8")
    assert all(any(part.token is original for original in source_tokens)
               for part in numeric_kind.source_slices)

    normalized_real = next(token for token in reads if token.kind is TokenKind.DOUBLE_LIT)
    assert normalized_real.lexeme == "0.0D0"
    assert tuple(part.spelling for part in normalized_real.source_slices) == ("0.", "0D0")

    character_prefix = next(token for token in reads if token.lexeme == "wp_")
    assert character_prefix.kind is TokenKind.IDENTIFIER
    assert "".join(part.spelling for part in character_prefix.source_slices) == "wp_"
    assert character_prefix.source_id == bundle.source_id
    following_string = reads[reads.index(character_prefix) + 1]
    assert following_string.kind is TokenKind.STRING_LIT
    assert following_string.lexeme == "'text'"
    assert len(character_prefix.source_slices) == 1
    assert len(following_string.source_slices) == 1


@pytest.mark.parametrize(
    ("path", "source", "fixed_form", "expected"),
    [
        ("/src/free.f90", "program p\nx=3_8\nend program p\n", False, "PROGRAM"),
        ("/src/fixed.f", "      PROGRAM P\n      X=3_8\n      END\n", True, "PROGRAM"),
    ],
)
def test_adapter_uses_explicit_source_form_and_maps_eol(
    path: str, source: str, fixed_form: bool, expected: str,
):
    _bundle, dag = _build_dag(source, path, fixed_form=fixed_form)
    adapted = build_canonical_source_input(dag, path, dag.normalization)
    tokens = _read_tokens(adapted)

    assert dag.normalization.form is (
        SourceForm.FIXED if fixed_form else SourceForm.FREE)
    assert tokens[0].value.upper() == expected
    assert any(token.kind is TokenKind.EOL
               and token.lexeme == "\n"
               and token.source_slices for token in tokens)
    assert tokens[-1].kind is TokenKind.EOF


def test_fixed_form_labeled_statement_maps_its_exact_statement_token():
    source = "      PROGRAM P\n   20 CONTINUE\n      END\n"
    path = "/src/fixed-label.f"
    _bundle, dag = _build_dag(source, path, fixed_form=True)

    adapted = build_canonical_source_input(dag, path, dag.normalization)
    tokens = _read_tokens(adapted)
    statement = next(token for token in tokens
                     if token.value.upper() == "CONTINUE")

    assert statement.line == 2
    assert statement.lexeme == "CONTINUE"
    assert tuple(part.spelling for part in statement.source_slices) == ("CONTINUE",)
    assert statement.source_slices[0].token.origin.source_span.start_column == 7


def test_fixed_form_statement_field_indentation_keeps_exact_token_column():
    source = "      PROGRAM P\n        X=1\n      END\n"
    path = "/src/fixed-indented-statement.f"
    _bundle, dag = _build_dag(source, path, fixed_form=True)

    adapted = build_canonical_source_input(dag, path, dag.normalization)
    tokens = _read_tokens(adapted)
    name = next(token for token in tokens if token.value.upper() == "X")

    assert name.line == 2
    assert name.source_slices[0].token.origin.source_span.start_column == 9
    assert tuple(part.spelling for part in name.source_slices) == ("X",)


@pytest.mark.parametrize(
    ("source", "value", "kind", "source_parts"),
    [
        ("      INTEGER CNT(5),CNT 1(5)\n", "CNT1", TokenKind.IDENTIFIER,
         ("CNT", "1")),
        ("      IF (K. LE .0.0001) X=1\n", ".LE.", TokenKind.OPERATOR,
         (".", "LE", ".")),
        ("      DATA NAME / 4 HRCOV /\n", "4HRCOV", TokenKind.HOLLERITH,
         ("4", "HRCOV")),
    ],
)
def test_fixed_form_blank_insensitive_lexemes_keep_disjoint_source_slices(
        source: str, value: str, kind: TokenKind, source_parts: tuple[str, ...],
):
    path = "/src/fixed-spaced-lexeme.f"
    _bundle, dag = _build_dag(source, path, fixed_form=True)

    adapted = build_canonical_source_input(dag, path, dag.normalization)
    token = next(token for token in _read_tokens(adapted)
                 if token.kind is kind and token.value.upper() == value.upper())

    assert token.lexeme.upper().replace(" ", "") == value.upper().replace(" ", "")
    assert tuple(part.spelling for part in token.source_slices) == source_parts


def test_free_form_trailing_hex_radix_maps_its_written_spelling():
    path = "/src/trailing-hex-radix.f90"
    _bundle, dag = _build_dag("integer :: iz\ndata iz /'abc'z/\nend\n",
                              path, fixed_form=False)

    adapted = build_canonical_source_input(dag, path, dag.normalization)
    token = next(token for token in _read_tokens(adapted)
                 if token.kind is TokenKind.HEX_LIT)

    assert token.lexeme == "'abc'z"
    assert "".join(part.spelling for part in token.source_slices) == "'abc'z"


def test_nested_choices_keep_arm_identity_path_and_common_suffix_once():
    _bundle, dag = _build_dag(
        "#if OUTER\n#if INNER\nx=1\n#else\nx=2\n#endif\n"
        "#else\nx=3\n#endif\ny=4\n")
    adapted = build_canonical_source_input(dag, "/src/adapter.f90", dag.normalization)

    def compare(source_items, canonical_input, inherited):
        canonical_choices = [
            item for item in canonical_input.items
            if isinstance(item, CanonicalTokenChoice)]
        source_choices = [item for item in source_items
                          if isinstance(item, SourceChoice)]
        assert len(canonical_choices) == len(source_choices)
        for source_choice, canonical_choice in zip(
                source_choices, canonical_choices, strict=True):
            assert canonical_choice.source_choice is source_choice
            assert tuple((arm.arm_id, arm.guard) for arm in canonical_choice.alternatives) == tuple(
                (arm.arm_id, arm.guard) for arm in source_choice.alternatives)
            for source_arm, canonical_arm in zip(
                    source_choice.alternatives, canonical_choice.alternatives, strict=True):
                expected_path = inherited + (
                    SourceArmPathEntry(source_arm.arm_id, source_arm.guard),)
                assert canonical_arm.input.inherited_arm_path == expected_path
                compare(source_arm.items, canonical_arm.input, expected_path)

    compare(dag.items, adapted, ())
    assert sum(isinstance(item, CanonicalTokenChoice) for item in adapted.items) == 1
    assert any(isinstance(item, ReadToken) and item.value == "y"
               for item in adapted.items)
    assert sum(token.value == "y" for token in _read_tokens(adapted)) == 1


def test_repeated_include_keeps_expansion_identity_and_original_token_objects():
    _bundle, dag = _build_dag(
        '#include "unit.inc"\n#include "unit.inc"\n',
        include_text={"unit.inc": "x = 1\n"})
    adapted = build_canonical_source_input(dag, "/src/adapter.f90", dag.normalization)
    x_tokens = [token for token in _read_tokens(adapted) if token.value == "x"]

    assert len(x_tokens) == 2
    origins = [token.source_slices[0].token.origin for token in x_tokens]
    assert origins[0].file_id == origins[1].file_id
    assert origins[0].source_span == origins[1].source_span
    assert origins[0].expansion_id != origins[1].expansion_id
    dag_tokens = _source_tokens(dag.items)
    assert all(any(token.source_slices[0].token is original for original in dag_tokens)
               for token in x_tokens)


def test_ambiguous_choice_boundary_that_joins_a_numeric_lexeme_is_rejected():
    _bundle, dag = _build_dag("x=3_8\n")
    source_tokens = _source_tokens(dag.items)
    number = next(token for token in source_tokens if token.spelling == "3")
    suffix = next(token for token in source_tokens if token.spelling == "_8")
    guard = GuardArena.from_snapshot(dag.guard_domain).true()
    source_choice = SourceChoice(
        (SourceAlternative(ArmID(number.origin, 0), guard, (suffix,)),),
        ("ambiguous-token-boundary",), guard)
    fragmented = (number, source_choice)

    with pytest.raises(ValueError, match="cuts across a lexer-recognized token"):
        _reject_choice_boundary_joins(fragmented, source_choice, dag.normalization)


def test_fixed_form_choice_boundary_uses_the_fixed_form_lexer():
    _bundle, dag = _build_dag(
        "      PROGRAM P\n      X=3_8\n      END\n",
        "/src/fixed.f", fixed_form=True)
    source_tokens = _source_tokens(dag.items)
    number = next(token for token in source_tokens if token.spelling == "3")
    suffix = next(token for token in source_tokens if token.spelling == "_8")
    guard = GuardArena.from_snapshot(dag.guard_domain).true()
    source_choice = SourceChoice(
        (SourceAlternative(ArmID(number.origin, 0), guard, (suffix,)),),
        ("fixed-ambiguous-boundary",), guard)

    with pytest.raises(ValueError, match="cuts across a lexer-recognized token"):
        _reject_choice_boundary_joins((number, source_choice), source_choice,
                                      dag.normalization)


def test_explicit_whitespace_and_continuation_keep_lexical_boundaries():
    _bundle, continued_dag = _build_dag(
        "program p\nx=1.0&\n &D0\nend\n")
    continued = build_canonical_source_input(
        continued_dag, "/src/adapter.f90", continued_dag.normalization)
    real = next(token for token in _read_tokens(continued)
                if token.kind is TokenKind.DOUBLE_LIT)
    assert real.lexeme == "1.0D0"
    assert len(real.source_slices) >= 1

    _bundle, spaced_dag = _build_dag("x=3 _8\n")
    source_tokens = _source_tokens(spaced_dag.items)
    number = next(token for token in source_tokens if token.spelling == "3")
    suffix = next(token for token in source_tokens if token.spelling == "_8")
    whitespace = next(token for token in source_tokens if token.spelling.isspace())
    guard = GuardArena.from_snapshot(spaced_dag.guard_domain).true()
    source_choice = SourceChoice(
        (SourceAlternative(ArmID(number.origin, 0), guard, (suffix,)),),
        ("whitespace-separated-boundary",), guard)
    _reject_choice_boundary_joins(
        (number, whitespace, source_choice), source_choice, spaced_dag.normalization)


def test_adapter_rejects_inconsistent_normalization_and_unmappable_lexer_span():
    _bundle, dag = _build_dag("x=3_8\n")
    wrong = dag.normalization.__class__(
        dag.normalization.producer, SourceForm.FIXED,
        dag.normalization.fc, dag.normalization.fpp)
    if wrong == dag.normalization:
        wrong = dag.normalization.__class__(
            dag.normalization.producer, SourceForm.FREE,
            dag.normalization.fc, not dag.normalization.fpp)
    with pytest.raises(ValueError, match="normalization differs"):
        build_canonical_source_input(dag, "/src/adapter.f90", wrong)

    fake = Token(TokenKind.INTEGER_LIT, "4_8", 1, 1, "/src/fake.f90")
    with pytest.raises(ValueError, match="ambiguous normalized source span"):
        from alforce.parser.source_cursor_adapter import _line_starts, _token_character_offsets
        _token_character_offsets(fake, "4_9", _line_starts("4_9"))


@pytest.mark.parametrize("fpp", [False, True])
def test_adapter_obeys_dag_fpp_setting_without_lexing_cpp_directives(fpp: bool):
    _bundle, dag = _build_dag(
        "#define K 3\nprogram p\nx=K\nend program p\n",
        fpp=fpp)
    adapted = build_canonical_source_input(dag, "/src/adapter.f90", dag.normalization)
    tokens = _read_tokens(adapted)

    assert dag.normalization.fpp is fpp
    assert all(token.kind is not TokenKind.CPP_DIRECTIVE for token in tokens)
    assert any(token.kind is TokenKind.EOL and token.source_slices for token in tokens)
