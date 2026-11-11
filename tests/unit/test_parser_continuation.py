from src.ast_nodes import Program
from src.diagnostics import DiagnosticCollector
from src.lexer.lexer import FortranLexer
from src.parser.parser import FortranParser


def _tokens(source: str, path: str = "continuation.f90"):
    return FortranLexer(source, path, free_format=True).tokenize()


def test_parser_continuation_checkpoint_forks_unit_context_independently():
    parser = FortranParser(_tokens(
        "module m\ninteger, parameter :: n=4\nend module m\n"))
    module = parser.parse_module()
    parser.diagnostics.error("P000", "existing diagnostic")
    checkpoint = parser.continuation_checkpoint()

    first = parser.fork_at_checkpoint(_tokens("program first\nend\n"),
                                      checkpoint, position=0)
    second = parser.fork_at_checkpoint(_tokens("program second\nend\n"),
                                       checkpoint, position=0)

    assert checkpoint.token_position == parser.pos
    assert first._scope_units["m"] is module
    assert second._scope_units["m"] is module
    assert first._param_values["n"] == 4
    assert second._param_values["n"] == 4
    assert first.diagnostics is not second.diagnostics
    assert len(first.diagnostics.diagnostics) == 1
    assert len(second.diagnostics.diagnostics) == 1

    first._param_values["branch_local"] = 1
    first._scope_units["branch_local"] = Program(name="branch_local")
    first.diagnostics.error("P001", "branch-only diagnostic")

    assert "branch_local" not in second._param_values
    assert "branch_local" not in second._scope_units
    assert len(second.diagnostics.diagnostics) == 1
    assert "branch_local" not in parser._param_values


def test_parser_continuation_restore_preserves_position_and_pending_records():
    parser = FortranParser(_tokens("program p\nend\n"))
    parser.pos = 1
    parser._pending_directives.append("pending-directive")
    parser._pending_decls = [Program(name="pending-declaration")]
    checkpoint = parser.continuation_checkpoint()
    restored = FortranParser(_tokens("program q\nend\n"))
    restored.restore_continuation(checkpoint)

    assert restored.pos == 1
    assert restored._pending_directives == ["pending-directive"]
    assert restored._pending_directives is not parser._pending_directives
    assert restored._pending_decls == parser._pending_decls
    assert restored._pending_decls is not parser._pending_decls
    assert isinstance(restored.diagnostics, DiagnosticCollector)


def test_parser_continuation_preserves_nested_if_branch_phases():
    parser = FortranParser(_tokens(
        "program p\n"
        "if (.true.) then\n"
        "if (.false.) then\n"
        "else if (.true.) then\n"
        "else\n"
    ))
    parser.parse()
    checkpoint = parser.continuation_checkpoint()
    assert checkpoint.open_construct_stack == ("IF", "IF")
    assert checkpoint.if_branch_stack == ("THEN", "ELSE")

    restored = FortranParser(_tokens("program q\nend\n"))
    restored.restore_continuation(checkpoint)
    assert restored.continuation_checkpoint().if_branch_stack == (
        "THEN", "ELSE")

    elseif_parser = FortranParser(_tokens(
        "program p\n"
        "if (.true.) then\n"
        "else if (.false.) then\n"
    ))
    elseif_parser.parse()
    elseif_checkpoint = elseif_parser.continuation_checkpoint()
    assert elseif_checkpoint.open_construct_stack == ("IF",)
    assert elseif_checkpoint.if_branch_stack == ("ELSEIF",)
    elseif_restored = FortranParser(_tokens("program q\nend\n"))
    elseif_restored.restore_continuation(elseif_checkpoint)
    assert elseif_restored.continuation_checkpoint().if_branch_stack == (
        "ELSEIF",)


def test_top_level_parser_checkpoint_resumes_at_shared_next_unit():
    tokens = _tokens(
        "program first\nend program first\n"
        "program shared\nend program shared\n")
    parser = FortranParser(tokens)
    parsed = []

    assert parser.parse_next_unit(parsed)
    assert [unit.name for unit in parsed] == ["first"]
    checkpoint = parser.continuation_checkpoint()

    branch = parser.fork_at_checkpoint(tokens, checkpoint)
    suffix_units = []
    assert branch.parse_next_unit(suffix_units)
    assert [unit.name for unit in suffix_units] == ["shared"]
    assert not branch.parse_next_unit(suffix_units)
