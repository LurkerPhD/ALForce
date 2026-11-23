import math
import random
import re
from pathlib import Path

from scripts_v2 import build_test_suites
from scripts_v2.build_test_suites import (_intrinsic_coverage,
                                          _fortran_code, _matrix_matches,
                                          classify_sources, greedy_set_cover)


def test_fixed_format_dot_f_is_parsed_as_fixed_format():
    fixed_source = '\n'.join([
        'C call should_not_match_comment()',
        '      program fixed_ok',
        '      integer x',
        '     & , y',
        '      x = abs(-2)',
        '      write(*, "(I3)") x',
        '      end',
    ]) + '\n'
    families = classify_sources(
        'fixed_ok', [fixed_source], has_branch=False, paths=[Path('fixed_ok.f')])

    assert families == {'M5_scalar_ctrl_array'}


def test_milestone_unlock_excludes_basic_print_write_and_m5_intrinsics():
    source = '''
program pure_m5
  integer :: a(4), i
  a = [(i * 2, i = 1, 4)]
  print *, abs(-3), sum(a)
  write(*, '(I4)') a(1)
end program
'''
    families = classify_sources('pure_m5', [source], has_branch=False)

    assert families == {'M5_scalar_ctrl_array'}


def test_milestone_unlock_assigns_highest_required_family_plus_orthogonal_branch():
    source = '''
module m
  type :: item
    integer, allocatable :: values(:)
  end type
contains
  subroutine work(x)
    integer :: x
    call helper(x)
    print *, x
  end subroutine
end module
'''
    families = classify_sources('sample', [source], has_branch=True)

    assert families == {'M7_derived_alloc_oop', 'M10_branch_matrix'}


def test_read_or_format_statement_promotes_to_m9():
    source = '''
program p
  integer :: x
  read(*, *) x
  write(*, *) x
end program
'''
    assert classify_sources('reads', [source], has_branch=False) == {'M9_io_construct_omp'}


def test_family_classifier_accepts_empty_source_list():
    assert classify_sources('unit_test', [], has_branch=False) == set()


def test_lazy_cover_matches_reference_greedy_order():
    rng = random.Random(12)
    universe = set(range(80))
    coverage = {
        f'case_{index:02d}': {item for item in universe if rng.random() < 0.2}
        for index in range(24)
    }
    coverage['case_00'].add(0)
    coverage['case_01'].add(1)

    target = math.ceil(len(universe) * 0.9)
    remaining = set(universe)
    expected = []
    candidates = {stem: set(items) for stem, items in coverage.items()}
    while len(universe) - len(remaining) < target:
        score, stem = max((len(items & remaining), name)
                          for name, items in candidates.items())
        assert score > 0
        expected.append(stem)
        remaining.difference_update(candidates.pop(stem))

    assert greedy_set_cover(coverage, target_ratio=0.9) == expected


def test_intrinsic_inventory_matches_calls_and_ignores_comments():
    result = _intrinsic_coverage({
        'uses_intrinsics': 'x = abs(y) + modulo(i, n)\n! size(a)\n',
        'no_inventory_call': 'print *, "abs(x)"\n'},
        {'ABS', 'MOD', 'MODULO', 'SIZE'})

    assert result == {'uses_intrinsics': {'ABS', 'MODULO'}}


def test_matrix_row_supports_fast_conjunctive_patterns():
    patterns = [re.compile(r'\bcall\b', re.I | re.S),
                re.compile(r'\bintent\s*\(\s*out\s*\)', re.I | re.S)]

    assert _matrix_matches(_fortran_code('call update(x) ! intent(out)'),
                           patterns) is False
    assert _matrix_matches(_fortran_code(
        'call update(x)\nsubroutine update(x, intent(out))'), patterns) is True


def test_build_core_suite_prefers_distinct_semantic_stems_and_excludes_blacklist(
        tmp_path, monkeypatch):
    monkeypatch.setattr(build_test_suites, 'ROOT', tmp_path)
    tests_dir = tmp_path / 'tests'
    (tests_dir / 'e2e_single').mkdir(parents=True)
    for stem, body in {
        'stem_both_a': 'subroutine s(x)\n  use m\n  integer :: x\nend\n',
        'stem_both_b': 'module m\n  integer :: v\nend module\nsubroutine k()\nend\n',
        'blacklisted_common': 'program bl\n  print *, 1\nend\n',
        'stem_branch': '#ifdef FOO\nprint *, 1\n#endif\nend\n',
    }.items():
        (tests_dir / 'e2e_single' / f'{stem}.f90').write_text(body)
    (tests_dir / 'e2e_single' / 'stem_branch.f90.branch').write_text('base|-DFOO\n')
    (tests_dir / 'blacklist.json').write_text('{"common": ["blacklisted_common"]}\n')

    matrix = tmp_path / 'matrix.tsv'
    matrix.write_text(
        'dimension\tfamily\tpattern\tall_patterns\tbranch_sidecar\n'
        'proc_def\tM6a_proc_def\t(?im)^\\s*subroutine\\b\t[]\t-\n'
        'mod_use\tM5e_module_use\t(?im)\\b(module|use)\\b\t[]\t-\n'
        'macro_mat\tM10_branch_matrix\t(?s)^\t[]\trequired\n'
    )
    inv_path = tmp_path / 'inv.tsv'
    inv_path.write_text('id\tcategory\trule_or_name\n')

    # stem_both_a has MORE arcs than stem_both_b so without distinctness preference
    # both proc_def and mod_use would collapse onto stem_both_a.
    branch_coverage = {
        'stem_both_a': {('src/a.py', 1, 2), ('src/a.py', 2, 3), ('src/a.py', 3, 4)},
        'stem_both_b': {('src/a.py', 1, 2)},
        'blacklisted_common': {('src/b.py', 10, 11)},
        'stem_branch': {('src/c.py', 20, 21)},
    }
    monkeypatch.setattr(build_test_suites.runner, 'TEST_DIR', tests_dir)
    monkeypatch.setattr(build_test_suites.runner, 'SINGLE_DIR', tests_dir / 'e2e_single')
    monkeypatch.setattr(build_test_suites.runner, 'BLACKLIST_PATH',
                        tests_dir / 'blacklist.json')
    monkeypatch.setattr(build_test_suites.runner, 'discover_tests',
                        lambda: ['stem_both_a', 'stem_both_b',
                                 'blacklisted_common', 'stem_branch'])
    monkeypatch.setattr(build_test_suites.runner, 'classify_test', lambda _s: 'e2e_single')

    out = tmp_path / 'core.txt'
    report = build_test_suites.build_core_suite(
        db_path=None, output=out, matrix_path=matrix, inventory_path=inv_path,
        coverage_data=(branch_coverage, set(), set(), '5f9125154'))
    chosen = set(out.read_text().splitlines())

    assert 'blacklisted_common' not in chosen
    assert report['semantic_dimensions']['proc_def'] != report['semantic_dimensions']['mod_use']
    assert report['coverage_source_rev'] == '5f9125154'


def test_core_without_optional_matrix_or_inventory(tmp_path, monkeypatch):
    tests_dir = tmp_path / 'tests'
    (tests_dir / 'e2e_single').mkdir(parents=True)
    (tests_dir / 'e2e_single' / 'sample.f90').write_text(
        'program sample\nprint *, abs(-1)\nend\n')
    monkeypatch.setattr(build_test_suites, 'ROOT', tmp_path)
    monkeypatch.setattr(build_test_suites.runner, 'TEST_DIR', tests_dir)
    monkeypatch.setattr(build_test_suites.runner, 'BLACKLIST_PATH', tests_dir / 'blacklist.json')
    monkeypatch.setattr(build_test_suites.runner, 'discover_tests', lambda: ['sample'])
    monkeypatch.setattr(build_test_suites.runner, 'classify_test', lambda _: 'e2e_single')
    output = tests_dir / 'suites' / 'core.txt'
    report = build_test_suites.build_core_suite(
        None, output, coverage_data=({'sample': {('src/a.py', 1, 2)}}, set(), set(), 'HEAD'))
    assert output.read_text() == 'sample\n'
    assert report['semantic_stems'] == 0
    assert report['semantic_dimensions'] == {}
    assert report['intrinsic_inventory_observed'] >= 1


def test_intrinsic_capabilities_and_external_procedure():
    external = 'program p\n real x, user_fn\n external user_fn\n x=user_fn(1.0)\n end\n'
    shadowed = 'program p\n real abs,x\n external abs\n x=abs(1.0)\n end\n'
    allocated = 'program p\n logical x\n x=allocated(a)\n end\n'
    iostat = 'program p\n logical x\n x=is_iostat_end(1)\n end\n'
    assert classify_sources('external_case', [external]) == {'M6b_call_stmtfunc'}
    assert classify_sources('shadowed', [shadowed]) == {'M6b_call_stmtfunc'}
    assert classify_sources('allocated_case', [allocated]) == {'M7_derived_alloc_oop'}
    assert classify_sources('iostat_case', [iostat]) == {'M9_io_construct_omp'}


def test_explicit_missing_core_inputs_fail_before_coverage(tmp_path):
    import pytest
    with pytest.raises(FileNotFoundError):
        build_test_suites.build_core_suite(None, tmp_path / 'core.txt',
                                          matrix_path=tmp_path / 'missing.tsv')
    with pytest.raises(FileNotFoundError):
        build_test_suites.build_core_suite(None, tmp_path / 'core.txt',
                                          inventory_path=tmp_path / 'missing.tsv')


def test_present_matrix_without_candidate_fails_closed(tmp_path, monkeypatch):
    import pytest
    tests_dir = tmp_path / 'tests'
    (tests_dir / 'e2e_single').mkdir(parents=True)
    (tests_dir / 'e2e_single' / 'sample.f90').write_text('program sample\nend\n')
    monkeypatch.setattr(build_test_suites, 'ROOT', tmp_path)
    monkeypatch.setattr(build_test_suites.runner, 'TEST_DIR', tests_dir)
    monkeypatch.setattr(build_test_suites.runner, 'BLACKLIST_PATH', tests_dir / 'blacklist.json')
    monkeypatch.setattr(build_test_suites.runner, 'discover_tests', lambda: ['sample'])
    monkeypatch.setattr(build_test_suites.runner, 'classify_test', lambda _: 'e2e_single')
    matrix = tmp_path / 'matrix.tsv'
    matrix.write_text('dimension\tfamily\tpattern\nmissing\tM5_scalar_ctrl_array\tNEVER_MATCH\n')
    with pytest.raises(ValueError, match='no candidate'):
        build_test_suites.build_core_suite(
            None, tmp_path / 'core.txt', matrix_path=matrix,
            coverage_data=({'sample': {('src/a.py', 1, 2)}}, set(), set(), 'HEAD'))


def test_branch_family_requires_source_or_sidecar():
    assert classify_sources('gap_branch_rebuild_plain', ['program p\nend\n']) == {
        'M5_scalar_ctrl_array'}


def test_core_rejects_unknown_pinned_stem(tmp_path, monkeypatch):
    import json
    import pytest

    tests_dir = tmp_path / 'tests'
    (tests_dir / 'e2e_single').mkdir(parents=True)
    (tests_dir / 'e2e_single' / 'sample.f90').write_text('program sample\nend\n')
    suites = tests_dir / 'suites'
    suites.mkdir()
    policy = suites / 'impact_policy.json'
    policy.write_text(json.dumps({'pinned_high_risk': ['sampl']}))
    monkeypatch.setattr(build_test_suites, 'ROOT', tmp_path)
    monkeypatch.setattr(build_test_suites.runner, 'TEST_DIR', tests_dir)
    monkeypatch.setattr(build_test_suites.runner, 'BLACKLIST_PATH', tests_dir / 'blacklist.json')
    monkeypatch.setattr(build_test_suites.runner, 'discover_tests', lambda: ['sample'])
    monkeypatch.setattr(build_test_suites.runner, 'classify_test', lambda _: 'e2e_single')
    coverage = ({'sample': {('src/a.py', 1, 2)}}, set(), set(), 'HEAD')
    with pytest.raises(ValueError, match='unknown pinned_high_risk stems: sampl'):
        build_test_suites.build_core_suite(None, suites / 'core.txt', coverage_data=coverage)
    policy.write_text(json.dumps({'pinned_high_risk': ['sample']}))
    report = build_test_suites.build_core_suite(None, suites / 'core.txt', coverage_data=coverage)
    assert report['high_risk_stems'] == 1
