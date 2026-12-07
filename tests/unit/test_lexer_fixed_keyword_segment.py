"""Unit tests for fixed-form blank-insensitive identifier merging with keyword segments."""

from alforce.hir.source_event_builder import build_source_event_file, token_dag_from_source_file
from alforce.lexer.lexer import FortranLexer, TokenKind
from alforce.parser.guarded import parse_token_dag


def test_fixed_form_subroutine_and_entry_names_merge_keyword_segments() -> None:
    source = (
        "      SUBROUTINE NA1 2 IF (*,A,N,B,INT)\n"
        "      INTEGER A(1), N, INT\n"
        "      REAL B\n"
        "      IF (N .GT. 12) RETURN 1\n"
        "      ENTRY NK1 2 IF (*,C,N,B,INT)\n"
        "      IF (N .GT. 12) RETURN 1\n"
        "      END\n"
    )
    tokens = FortranLexer(source, free_format=False).tokenize()
    sub_idx = next(i for i, t in enumerate(tokens) if t.kind is TokenKind.KEYWORD and t.value == "SUBROUTINE")
    assert tokens[sub_idx + 1].kind is TokenKind.IDENTIFIER
    assert tokens[sub_idx + 1].value == "NA12IF"

    entry_idx = next(i for i, t in enumerate(tokens) if t.kind is TokenKind.KEYWORD and t.value == "ENTRY")
    assert tokens[entry_idx + 1].kind is TokenKind.IDENTIFIER
    assert tokens[entry_idx + 1].value == "NK12IF"

    dag = token_dag_from_source_file(build_source_event_file(source, "/src/na12if.f"), fixed_form=True)
    parsed = parse_token_dag(dag, source_path="/src/na12if.f", free_format=False)
    assert len(parsed.items) == 1
    sub = parsed.items[0]
    assert sub.name == "NA12IF"
    assert sub.alternate_returns == 1
    assert [p if p.get("type") == "alt_return" else p["name"] for p in sub.params] == [
        {"type": "alt_return", "index": 1}, "A", "N", "B", "INT"
    ]
    entries = [n for n in sub.body if getattr(n, "is_entry", False)]
    assert len(entries) == 1
    entry = entries[0]
    assert entry.name == "NK12IF"
    assert entry.alternate_returns == 1
    assert [p if p.get("type") == "alt_return" else p["name"] for p in entry.params] == [
        {"type": "alt_return", "index": 1}, "C", "N", "B", "INT"
    ]


def test_fixed_and_free_form_nonmerge_keyword_boundaries() -> None:
    cases = [
        ("      ERROR STOP 1\n", False, ["ERROR", "STOP", "1"]),
        ("      ENTRY FOO RESULT(R)\n", False, ["ENTRY", "FOO", "RESULT", "(", "R", ")"]),
        ("      SUBROUTINE FOO BIND(C)\n", False, ["SUBROUTINE", "FOO", "BIND", "(", "C", ")"]),
        ("      CASE DEFAULT\n", False, ["CASE", "DEFAULT"]),
        ("      RANK DEFAULT\n", False, ["RANK", "DEFAULT"]),
        ("      DO 10 I = 1, N\n", False, ["DO", "10", "I", "=", "1", ",", "N"]),
        ("      ASSIGN 10 TO I\n", False, ["ASSIGN", "10", "TO", "I"]),
        ("rank default\n", True, ["rank", "DEFAULT"]),
    ]
    for line, free_format, expected in cases:
        toks = [
            t.value
            for t in FortranLexer(line, free_format=free_format).tokenize()
            if t.kind not in (TokenKind.EOL, TokenKind.EOF)
        ]
        assert toks == expected, f"line={line!r} got={toks!r}"
