"""f2c_check's CHECK grammar: HAS, NOT, and COUNT.

A codegen-check test's verdict is asserted by CHECK lines in the source.  The
grammar is deliberately tiny, and each verb must be able to FAIL — a check
whose assertion form can never be violated is not a check.

``COUNT n`` exists because some verdicts are a NUMBER, not a presence: a
paired ``#if``/``#endif`` (exactly 2), a table that must not be flattened
(exactly 512 assignments), an escaped quote that must occur once.  ``HAS`` is
satisfied by any nonzero count and ``NOT`` by zero, so neither can state a
count — a count-shaped regression would pass both.  These tests pin that.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECK = ROOT / 'scripts_v2' / 'util' / 'f2c_check.py'


def _run_check(tmp_path, src_lines: list[str], cpp: str, name='t'):
    """Write a source with CHECK lines and a generated .cpp, run f2c_check."""
    src = tmp_path / f'{name}.f90'
    src.write_text('\n'.join(['! CODEGEN_CHECK'] + src_lines) + '\n')
    gen = tmp_path / 'build' / 'gen' / name
    gen.mkdir(parents=True)
    (gen / f'{name}.cpp').write_text(cpp)
    r = subprocess.run(
        [sys.executable, str(CHECK), '--name', name, '--src', str(src),
         '--build-dir', str(tmp_path / 'build')],
        capture_output=True, text=True)
    return r


def test_count_passes_at_the_exact_number(tmp_path):
    r = _run_check(tmp_path, ['! CHECK: COUNT 2 #if defined(_OPENMP)'],
                   '#if defined(_OPENMP)\nA\n#endif\n#if defined(_OPENMP)\nB\n#endif\n')
    assert r.returncode == 0, r.stdout + r.stderr


def test_count_fails_below_the_number(tmp_path):
    """The verb is discriminating: one instead of two must redden."""
    r = _run_check(tmp_path, ['! CHECK: COUNT 2 #if defined(_OPENMP)'],
                   '#if defined(_OPENMP)\nA\n#endif\n')
    assert r.returncode == 1, 'COUNT 2 must fail when the pattern occurs once'
    assert 'expected 2 occurrence(s), found 1' in r.stdout


def test_count_fails_above_the_number(tmp_path):
    """A third occurrence is a defect too (the paired guard lost its pair)."""
    r = _run_check(tmp_path, ['! CHECK: COUNT 2 #endif'],
                   '#endif\n#endif\n#endif\n')
    assert r.returncode == 1
    assert 'expected 2 occurrence(s), found 3' in r.stdout


def test_count_zero_is_usable(tmp_path):
    r = _run_check(tmp_path, ['! CHECK: COUNT 0 forbidden_name'],
                   'int main() { return 0; }\n')
    assert r.returncode == 0, r.stdout + r.stderr


def test_has_and_not_still_behave(tmp_path):
    r = _run_check(tmp_path, ['! CHECK: HAS present_thing',
                              '! CHECK: NOT absent_thing'],
                   'present_thing\n')
    assert r.returncode == 0, r.stdout + r.stderr
    # and HAS can fail
    r2 = _run_check(tmp_path, ['! CHECK: HAS missing_thing'],
                    'present_thing\n', name='t2')
    assert r2.returncode == 1


def test_a_count_is_not_satisfied_by_a_has(tmp_path):
    """The distinction the verb was added for: HAS passes where COUNT must not.

    A file carrying the pattern the WRONG number of times — the case a plain
    HAS would wave through — must redden under COUNT.
    """
    cpp = '#if defined(_OPENMP)\nA\n#endif\n'          # 1, but the check wants 2
    has = _run_check(tmp_path, ['! CHECK: HAS #if defined(_OPENMP)'], cpp,
                     name='has')
    cnt = _run_check(tmp_path, ['! CHECK: COUNT 2 #if defined(_OPENMP)'], cpp,
                     name='cnt')
    assert has.returncode == 0, 'HAS is satisfied by a single occurrence'
    assert cnt.returncode == 1, 'COUNT 2 must not accept a single occurrence'
