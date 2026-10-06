"""Unit tests for the unified log.action interface in log.py.

``log.action`` is the single output interface for every tagged line.  It
accepts only the fixed :class:`Action` members, each mapped to a fixed tag
color, so INFO/OK/WARN/FAIL/ERROR and the lifecycle markers
(AGENT/COMMIT/...) are visually consistent and a misspelled action fails
loudly instead of rendering an unlisted tag.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from alcorpora.verify import log  # noqa: E402
from alcorpora.verify.log import ACTION_COLORS, Action  # noqa: E402


def test_every_action_has_a_color():
    """The fixed mapping covers exactly the fixed action set."""
    assert set(Action) == set(ACTION_COLORS)


def test_marker_action_renders_mapped_color_bold(capsys):
    """Lifecycle markers render their mapped color, bold tag + message."""
    log.action("hello", action=Action.F2C)
    out = capsys.readouterr().out
    assert f"{log.C['cyan']}F2C{log.C['reset']}" in out
    assert f"{log.C['bold']}hello{log.C['reset']}" in out


def test_level_action_renders_plain(capsys):
    """Level lines (INFO/OK/...) render their color without bolding."""
    log.action("done", action=Action.OK)
    out = capsys.readouterr().out
    assert f"{log.C['green']}OK{log.C['reset']}] done" in out
    assert f"{log.C['bold']}done{log.C['reset']}" not in out


def test_action_defaults_to_info(capsys):
    """No action given → INFO (cyan), matching the old log.info default."""
    log.action("hello")
    out = capsys.readouterr().out
    assert f"{log.C['cyan']}INFO{log.C['reset']}" in out


def test_action_rejects_unknown_action(capsys):
    """A non-Enum action value fails loudly (KeyError), never renders."""
    try:
        log.action("hello", action='NOPE')  # type: ignore[arg-type]
    except KeyError:
        return
    raise AssertionError("unknown action must fail loudly")


def test_old_level_api_converged_into_action():
    """The per-level defs (info/ok/warn/fail/error/verify/agent) are folded
    into log.action(action=...)."""
    for name in ('info', 'ok', 'warn', 'fail', 'error', 'verify', 'agent'):
        assert not hasattr(log, name), f'log.{name} must be removed'
    assert Action.AGENT in ACTION_COLORS
    assert Action.INFO in ACTION_COLORS
    assert not hasattr(log, 'agent')
    assert Action.AGENT in ACTION_COLORS
