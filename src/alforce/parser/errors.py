"""Located grammar errors shared by the parser and production kernel."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from alforce.lexer.lexer import Token
    from alforce.parser.production_cursor import ReadToken


class ParseError(Exception):
    def __init__(self, msg: str, token: Token | ReadToken | None = None) -> None:
        if token is not None:
            msg = f"{msg} at line {token.line}, col {token.col}: '{token.value}'"
        super().__init__(msg)
