"""Unit tests for the report contract (agent output schema validation).

Run:  python3 -m pytest scripts_v2/tests/ -q
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import report  # noqa: E402


def _good():
    return {'schema_version': 1, 'id': 'gap_aaa', 'conclusion': 'fixed',
            'root_cause': 'x', 'files_changed': ['src/passes/a.py'],
            'verification': [{'command': 'pytest t', 'result': 'pass'}]}


def test_valid_report():
    assert report.validate_report(_good(), 'gap_aaa') == []


def test_wrong_id():
    errs = report.validate_report({**_good(), 'id': 'other'}, 'gap_aaa')
    assert any('does not match' in e for e in errs)


def test_files_out_of_scope():
    errs = report.validate_report({**_good(), 'files_changed': ['tests/x.f']},
                                  'gap_aaa')
    assert any('out of scope' in e for e in errs)
    errs = report.validate_report({**_good(), 'files_changed': ['src/']}, 'gap_aaa')
    assert errs == []  # src/ prefix is the boundary; a dir entry passes


def test_bad_conclusion():
    errs = report.validate_report({**_good(), 'conclusion': 'maybe'}, 'gap_aaa')
    assert any('conclusion' in e for e in errs)


def test_empty_files_changed():
    errs = report.validate_report({**_good(), 'files_changed': []}, 'gap_aaa')
    assert any('non-empty' in e for e in errs)


def test_verification_contract():
    errs = report.validate_report({**_good(), 'verification': []}, 'gap_aaa')
    assert any('verification' in e for e in errs)
    errs = report.validate_report(
        {**_good(), 'verification': [{'command': 'x', 'result': 'maybe'}]},
        'gap_aaa')
    assert any('result must be' in e for e in errs)


def test_schema_version():
    errs = report.validate_report({**_good(), 'schema_version': 2}, 'gap_aaa')
    assert any('schema_version' in e for e in errs)


def test_load_missing_file(tmp_path):
    rep, errs = report.validate_report_file(tmp_path / 'nope.json', 'gap_aaa')
    assert rep is None and any('missing' in e for e in errs)


def test_load_invalid_json(tmp_path):
    p = tmp_path / 'r.json'
    p.write_text('{not json', encoding='utf-8')
    rep, errs = report.validate_report_file(p, 'gap_aaa')
    assert rep is None and any('valid JSON' in e for e in errs)
