"""The ``${TREE}`` / ``${CORPUS}`` placeholders and their expand/escape machinery.

When ``ALCorpora`` (``alcorpora.tree_anchor``) is importable on ``sys.path``,
re-export its definitions directly so monorepo/PDD/EDD consumers share the exact
``ProtocolError`` class identity.  When ``alforce`` is installed standalone
without ``ALCorpora``, fall back to an identical pure-stdlib implementation.
"""

from __future__ import annotations

from pathlib import Path

try:
    from alcorpora.tree_anchor import (  # type: ignore[import-not-found]
        CORPUS,
        PLACEHOLDERS,
        TREE,
        ProtocolError,
        check_tree_invariant,
        expand_tree,
    )
except ModuleNotFoundError:
    TREE = '${TREE}'
    CORPUS = '${CORPUS}'
    PLACEHOLDERS = (TREE, CORPUS)

    class ProtocolError(ValueError):  # type: ignore[no-redef]
        """A protocol (or one of its anchors) that cannot be read as one."""

    def check_tree_invariant(text: str) -> str | None:
        """``None`` when *text* may hold placeholders, else why it may not."""
        i = 0
        while i < len(text):
            if text[i] != '$':
                i += 1
                continue
            if text[i:i + 2] == '$$':
                i += 2
                continue
            for name in PLACEHOLDERS:
                if text[i:i + len(name)] == name:
                    i += len(name)
                    break
            else:
                return (
                    'a bare "$" is reserved — write a literal dollar as "$$" '
                    'and a placeholder as one of '
                    + ', '.join(repr(p) for p in PLACEHOLDERS)
                )
        return None

    def expand_tree(
        text: str,
        tree: str | Path,
        corpus: str | Path | None = None,
    ) -> str:
        """Replace :data:`TREE` with *tree* (and :data:`CORPUS` with *corpus*)."""
        why = check_tree_invariant(text)
        if why:
            raise ProtocolError(f'cannot expand {text!r}: {why}')
        if corpus is None and CORPUS in text:
            raise ProtocolError(
                f'cannot expand {text!r}: it carries {CORPUS}, the anchor for '
                f'the corpus checkout the protocol sits beside, and no '
                f'directory was given for it (corpus=...)'
            )
        out: list[str] = []
        i = 0
        while i < len(text):
            if text[i:i + 2] == '$$':
                out.append('$')
                i += 2
            elif text[i:i + len(TREE)] == TREE:
                out.append(str(tree))
                i += len(TREE)
            elif text[i:i + len(CORPUS)] == CORPUS:
                out.append(str(corpus))
                i += len(CORPUS)
            else:
                out.append(text[i])
                i += 1
        return ''.join(out)
