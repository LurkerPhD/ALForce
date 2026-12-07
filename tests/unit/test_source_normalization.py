from alforce.hir.guards import GuardArena
from alforce.hir.semantic_values import ExpansionID, OriginID, SourceSpan
from alforce.hir.source_event_builder import _file_id, _tokens
from alforce.hir.source_model import MacroEpochID
from alforce.hir.source_normalization import (
    FixedFormNormalizerState,
    FreeFormNormalizerState,
    _join_fixed_format,
    _join_fixed_format_mapped,
)
from alforce.lexer.lexer import FortranLexer


def test_mapped_fixed_core_matches_legacy_text_for_supported_cases():
    directive = "#if " + "FEATURE " * 12
    lines = [
        "      X = 1 +",
        "     1 2",
        "C fixed comment ! stays a comment",
        "      S = 'AB!",
        "     1CD'",
        "      H = 4H!ABC",
        "      T = 1\t+ 2",
        directive,
        "      Y = 3",
        "#endif",
    ]
    origins = [[(line_index, column) for column in range(len(line))]
               for line_index, line in enumerate(lines)]

    expected = _join_fixed_format(lines, fc="gfortran")
    actual, output_origins = _join_fixed_format_mapped(
        lines, origins, fc="gfortran")

    assert actual == expected
    assert len(actual) == len(output_origins)
    assert all(len(line) == len(origin_map)
               for line, origin_map in zip(actual, output_origins, strict=True))


def test_fixed_continuation_forks_are_guard_local_and_keep_physical_token_spans():
    arena = GuardArena()
    guard_a = arena.atom(("file", "main.F"), ("epoch", 0), ("A",))
    guard_b = arena.not_(guard_a)
    file_id = _file_id("/src/branch-fixed.F")
    expansion = ExpansionID(None, ("test", "fixed-branch"), 0)
    environment_origin = OriginID(file_id, SourceSpan(0, 0, 0, 0), expansion)
    epoch = MacroEpochID(environment_origin, None)
    prefix = _tokens("      AB\n", file_id, expansion, 1, epoch)
    continuation_a = _tokens("     1CD\n", file_id, expansion, 2, epoch)
    continuation_b = _tokens("     1EF\n", file_id, expansion, 3, epoch)

    common = FixedFormNormalizerState(arena.true()).feed(prefix)
    arm_a = common.fork(guard_a).feed(continuation_a).finish()
    arm_b = common.fork(guard_b).feed(continuation_b).finish()

    line_a = next(line for line in arm_a.lines if "ABCD" in line.text)
    line_b = next(line for line in arm_b.lines if "ABEF" in line.text)
    start_a = line_a.text.index("ABCD")
    start_b = line_b.text.index("ABEF")
    source_lines_a = {
        source.origin.source_span.start_line
        for source in line_a.character_sources[start_a:start_a + 4]
        if source is not None
    }
    source_lines_b = {
        source.origin.source_span.start_line
        for source in line_b.character_sources[start_b:start_b + 4]
        if source is not None
    }

    assert arm_a.guard == guard_a
    assert arm_b.guard == guard_b
    assert source_lines_a == {1, 2}
    assert source_lines_b == {1, 3}
    assert len(FixedFormNormalizerState.merge_identical(
        (common.fork(guard_a).feed(continuation_a),
         common.fork(guard_b).feed(continuation_b)), arena)) == 2


def test_fixed_quote_hollerith_comments_and_cpp_directives_keep_lineage():
    arena = GuardArena()
    file_id = _file_id("/src/fixed-state.F")
    expansion = ExpansionID(None, ("test", "fixed-state"), 0)
    environment_origin = OriginID(file_id, SourceSpan(0, 0, 0, 0), expansion)
    epoch = MacroEpochID(environment_origin, None)
    lines = (
        "      S = 'AB\n",
        "     1CD'\n",
        "      H = 6HABC\n",
        "     1DEF\n",
        "      X = 1 +\n",
        "C comment between continuation lines\n",
        "     1 2 ! trailing comment\n",
        "      Y = 3 ! separate statement\n",
        "#if " + "FEATURE " * 12 + "\n",
    )
    state = FixedFormNormalizerState(arena.true())
    for line_number, line in enumerate(lines, 1):
        state = state.feed(_tokens(line, file_id, expansion, line_number, epoch))
    result = state.finish()
    normalized = [line.text for line in result.lines]
    legacy = _join_fixed_format(list(lines), fc="gfortran")

    assert normalized == legacy
    assert any("S = 'AB" in line and "CD'" in line for line in normalized)
    assert any("H = 6HABC" in line and "DEF" in line for line in normalized)
    assert "      X = 1 + 2 \n" in normalized
    assert "      Y = 3 \n" in normalized
    assert "comment between" not in "".join(normalized)
    assert "trailing comment" not in "".join(normalized)
    directive = next(line for line in result.lines if line.text.startswith("#if"))
    assert len(directive.text) > 72
    assert len(directive.text) == len(directive.character_sources)
    for line in result.lines:
        assert len(line.text) == len(line.character_sources)


def test_fixed_logical_eol_origin_tracks_last_continuation_after_comments():
    arena = GuardArena()
    file_id = _file_id("/src/fixed-eol-origin.F")
    expansion = ExpansionID(None, ("test", "fixed-eol-origin"), 0)
    environment_origin = OriginID(file_id, SourceSpan(0, 0, 0, 0), expansion)
    epoch = MacroEpochID(environment_origin, None)
    lines = (
        "      X = 1 +\n",
        "C comment between continuation lines\n",
        "     1 2\n",
        "      Y = 3\n",
        "#if FEATURE\n",
    )
    state = FixedFormNormalizerState(arena.true())
    for line_number, line in enumerate(lines, 1):
        state = state.feed(_tokens(line, file_id, expansion, line_number, epoch))
    normalized = state.finish().lines
    x_line = next(line for line in normalized if "X = 1 + 2" in line.text)
    y_line = next(line for line in normalized if "Y = 3" in line.text)
    assert x_line.character_sources[-1] is not None
    assert x_line.character_sources[-1].origin.source_span.start_line == 3
    assert y_line.character_sources[-1] is not None
    assert y_line.character_sources[-1].origin.source_span.start_line == 4


def test_fixed_finish_does_not_reassign_eol_to_trailing_blank_or_comment():
    for suffix in (("C trailing comment\n",), ("\n",),
                   ("C trailing comment\n", "\n")):
        arena = GuardArena()
        file_id = _file_id("/src/fixed-trailing-eol.F")
        expansion = ExpansionID(None, ("test", "fixed-trailing-eol"), 0)
        environment_origin = OriginID(file_id, SourceSpan(0, 0, 0, 0), expansion)
        epoch = MacroEpochID(environment_origin, None)
        lines = ("      X = 1\n", *suffix)
        state = FixedFormNormalizerState(arena.true())
        for line_number, line in enumerate(lines, 1):
            state = state.feed(_tokens(line, file_id, expansion,
                                       line_number, epoch))
        result = state.finish().lines
        assert len(result) == 1
        assert "X = 1" in result[0].text
        eol_source = result[0].character_sources[-1]
        assert eol_source is not None
        assert eol_source.origin.source_span.start_line == 1


def test_fixed_state_preserves_ifort_and_fpp_configuration():
    arena = GuardArena()
    guard_ifort = arena.atom(("file", "ifort"), ("epoch", 0), ("ifort",))
    guard_default = arena.not_(guard_ifort)
    file_id = _file_id("/src/ifort-fixed.F")
    expansion = ExpansionID(None, ("test", "ifort-fpp"), 0)
    environment_origin = OriginID(file_id, SourceSpan(0, 0, 0, 0), expansion)
    epoch = MacroEpochID(environment_origin, None)
    lines = ("      S = 'AB\n", "     1CD'\n",
             "      H = 6HABC\n", "     1DEF\n")

    state = FixedFormNormalizerState(
        arena.true(), fc="ifort", fpp=False)
    for line_number, line in enumerate(lines, 1):
        state = state.feed(_tokens(line, file_id, expansion, line_number, epoch))
    mapped = [line.text for line in state.finish().lines]
    expected = _join_fixed_format(list(lines), fc="ifort", fpp=False)

    assert mapped == expected
    assert any("S = 'ABCD'" in line for line in mapped)
    assert any("H = 6HABCDEF" in line for line in mapped)
    assert _join_fixed_format(list(lines), fc="gfortran", fpp=True) != expected

    incompatible = FixedFormNormalizerState.merge_identical((
        FixedFormNormalizerState(guard_ifort, "ifort", False),
        FixedFormNormalizerState(guard_default, "gfortran", True),
    ), arena)
    assert len(incompatible) == 2


def _free_tokens(source: str, line_offset: int = 1):
    file_id = _file_id("/src/free-normalization.f90")
    expansion = ExpansionID(None, ("test", "free-normalization"), 0)
    environment_origin = OriginID(file_id, SourceSpan(0, 0, 0, 0), expansion)
    epoch = MacroEpochID(environment_origin, None)
    return tuple(
        _tokens(line, file_id, expansion, line_number + line_offset - 1, epoch)
        for line_number, line in enumerate(source.splitlines(keepends=True), 1)
    )


def _lexical_values(source: str):
    return [(token.kind, token.value)
            for token in FortranLexer(source, free_format=True).tokenize()]


def test_free_continuation_joins_split_token_like_lexer():
    source = "X = SOME&\n&NAME\n"
    state = FreeFormNormalizerState(GuardArena().true())
    for line in _free_tokens(source):
        state = state.feed(line)
    normalized = "".join(line.text for line in state.finish().lines)

    assert normalized == "X = SOMENAME\n"
    assert _lexical_values(source) == _lexical_values(normalized)


def test_free_continuation_keeps_comments_out_and_character_ampersands():
    source = (
        "X = 1 & ! inline comment\n"
        "  ! whole-line comment\n"
        "  + 2\n"
        "S = 'left &\n"
        "  &right!' ! outside literal comment\n"
    )
    state = FreeFormNormalizerState(GuardArena().true())
    for line in _free_tokens(source):
        state = state.feed(line)
    result = state.finish()
    normalized = "".join(line.text for line in result.lines)

    assert _lexical_values(source) == _lexical_values(normalized)
    assert "inline comment" not in normalized
    assert "whole-line comment" not in normalized
    assert "outside literal comment" not in normalized
    assert "X = 1 + 2\n" in normalized
    assert "S = 'left right!'\n" in normalized
    for line in result.lines:
        assert len(line.text) == len(line.character_sources)
        assert all(source is not None for source in line.character_sources)
    x_line = next(line for line in result.lines if line.text.startswith("X ="))
    s_line = next(line for line in result.lines if line.text.startswith("S ="))
    x_newline = x_line.character_sources[-1]
    s_newline = s_line.character_sources[-1]
    assert x_newline is not None and x_newline.origin.source_span.start_line == 3
    assert s_newline is not None and s_newline.origin.source_span.start_line == 5


def test_free_continuation_forks_keep_guard_and_physical_origins():
    arena = GuardArena()
    guard_a = arena.atom(("file", "main.f90"), ("epoch", 0), ("A",))
    guard_b = arena.not_(guard_a)
    source_lines = _free_tokens("X = VALUE&\n", line_offset=1)
    common = FreeFormNormalizerState(arena.true()).feed(source_lines[0])
    arm_a = common.fork(guard_a).feed(
        _free_tokens("&ONE\n", line_offset=2)[0]).finish()
    arm_b = common.fork(guard_b).feed(
        _free_tokens("&TWO\n", line_offset=3)[0]).finish()

    line_a = next(line for line in arm_a.lines if "VALUEONE" in line.text)
    line_b = next(line for line in arm_b.lines if "VALUETWO" in line.text)
    start_a = line_a.text.index("VALUEONE")
    start_b = line_b.text.index("VALUETWO")
    origins_a = {
        token.origin.source_span.start_line
        for token in line_a.character_sources[start_a:start_a + 9]
        if token is not None
    }
    origins_b = {
        token.origin.source_span.start_line
        for token in line_b.character_sources[start_b:start_b + 9]
        if token is not None
    }

    assert arm_a.guard == guard_a
    assert arm_b.guard == guard_b
    assert origins_a == {1, 2}
    assert origins_b == {1, 3}
    assert len(FreeFormNormalizerState.merge_identical((
        common.fork(guard_a).feed(_free_tokens("&ONE\n", line_offset=2)[0]),
        common.fork(guard_b).feed(_free_tokens("&TWO\n", line_offset=3)[0]),
    ), arena)) == 2
