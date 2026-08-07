"""Unit tests for gap-test commit message naming (error_to_test_mods).

The commit message must derive from the agent-chosen descriptive test
name (gap_<cause>), never from the script preset stem — so a baseline
failure does not commit as "gap: baseline — BUILD_FAIL".

Run:  python3 -m pytest scripts_v2/tests/ -q
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.modules import error_to_test_mods as m  # noqa: E402


@pytest.mark.parametrize('test_name,expected', [
    ('gap_entry_equiv_bridge_dup_decl', 'gap: entry equiv bridge dup decl'),
    ('gap_common_member_order_2', 'gap: common member order 2'),
    ('test_gap_unit_example', 'gap: unit example'),
    ('some_other_name', 'gap: some other name'),
])
def test_gap_commit_message(test_name, expected):
    assert m.gap_commit_message(test_name) == expected


def test_gap_commit_message_never_uses_stem():
    """Regression: message must not embed the preset stem/baseline."""
    assert m.gap_commit_message('gap_x') != 'gap: baseline — BUILD_FAIL'
    assert m.gap_commit_message('gap_x') != 'gap: baseline'
