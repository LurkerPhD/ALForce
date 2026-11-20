"""Tests for the same-artifact macro-matrix verdict aggregator."""
import importlib.util
from pathlib import Path


_PATH = Path(__file__).resolve().parents[1] / 'flow' / 'verify_matrix.py'
_SPEC = importlib.util.spec_from_file_location('verify_matrix', _PATH)
assert _SPEC and _SPEC.loader
verify_matrix = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(verify_matrix)


def test_macro_matrix_fails_if_any_configuration_differs(tmp_path):
    fake_verify = tmp_path / 'fake_verify.py'
    fake_verify.write_text(
        'import pathlib, sys\n'
        '_, name, cpp, ref, verdict, status = sys.argv\n'
        'pathlib.Path(verdict).write_text(\n'
        '    pathlib.Path(status).read_text().strip() + "\\n")\n')
    default_status = tmp_path / 'default.status'
    wide_status = tmp_path / 'wide.status'
    default_status.write_text('PASS')
    wide_status.write_text('DIFF')
    verdict = tmp_path / 'verdict.txt'

    result = verify_matrix.main([
        'case', str(verdict), str(fake_verify), 'cpp-default', 'ref-default',
        str(default_status), 'wide', 'cpp-wide', 'ref-wide', str(wide_status)])

    assert result == 0
    assert verdict.read_text() == 'DIFF\n'


def test_macro_matrix_preserves_timeout_when_no_row_diffs(tmp_path):
    fake_verify = tmp_path / 'fake_verify.py'
    fake_verify.write_text(
        'import pathlib, sys\n'
        '_, name, cpp, ref, verdict, status = sys.argv\n'
        'pathlib.Path(verdict).write_text(\n'
        '    pathlib.Path(status).read_text().strip() + "\\n")\n')
    default_status = tmp_path / 'default.status'
    wide_status = tmp_path / 'wide.status'
    default_status.write_text('PASS')
    wide_status.write_text('TIMEOUT')
    verdict = tmp_path / 'verdict.txt'

    result = verify_matrix.main([
        'case', str(verdict), str(fake_verify), 'cpp-default', 'ref-default',
        str(default_status), 'wide', 'cpp-wide', 'ref-wide', str(wide_status)])

    assert result == 0
    assert verdict.read_text() == 'TIMEOUT\n'
