"""Tests for git change categorization (edd/gitguard.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import gitguard  # noqa: E402


def test_categorize_paths_all_buckets():
    paths = [
        'src/passes/a.py', 'src/alforce/runtime/common.h', 'tests/e2e_single/x.f',
        'tests/e2e_multi/gap_abc/main.f', 'benchmarks/NASTRAN-95/source/m.f',
        'build_nastran/f2c_state.json', 'scripts/foo.py', 'README.md',
    ]
    cat = gitguard.categorize_paths(
        paths, source_prefix='benchmarks/NASTRAN-95/',
        build_prefix='build_nastran/')
    assert cat['src']['runtime'] == ['src/alforce/runtime/common.h']
    assert cat['src']['non_runtime'] == ['src/passes/a.py']
    assert cat['tests']['all'] == ['tests/e2e_single/x.f',
                                   'tests/e2e_multi/gap_abc/main.f']
    # by_stem keys are the first path segment under tests/ (dir name)
    assert cat['tests']['by_stem']['e2e_single'] == ['tests/e2e_single/x.f']
    assert cat['tests']['by_stem']['e2e_multi'] == \
        ['tests/e2e_multi/gap_abc/main.f']
    # The corpus's own source and build trees are ONE bucket, keyed by the
    # prefixes the caller derived from the ACTIVE corpus's config.
    assert cat['corpus'] == ['benchmarks/NASTRAN-95/source/m.f',
                             'build_nastran/f2c_state.json']
    assert cat['other'] == ['scripts/foo.py', 'README.md']


def test_verify_ok_and_fail(tmp_path, capsys):
    import re
    assert gitguard.verify(True, 'fine', tmp_path)
    assert not gitguard.verify(False, 'broken', tmp_path)
    out = capsys.readouterr().out
    plain = re.sub(r'\x1b\[[0-9;]*m', '', out)
    assert '[OK] fine' in plain and '[FAIL] broken' in plain


def test_verify_ok_msg_overrides_on_success(tmp_path, capsys):
    """A positive ok_msg must be printed on success, the negative fail_msg
    on failure — the guard's message must match the actual outcome, not
    echo the failure wording with an [OK] prefix."""
    import re
    assert gitguard.verify(True, 'does not FAIL — invalid test case',
                           tmp_path, ok_msg='FAILs (expected) — valid')
    assert not gitguard.verify(False, 'Fortran binary not found for x',
                               tmp_path, ok_msg='Fortran binary found for x')
    out = capsys.readouterr().out
    plain = re.sub(r'\x1b\[[0-9;]*m', '', out)
    assert '[OK] FAILs (expected) — valid' in plain
    assert '[FAIL] Fortran binary not found for x' in plain
    # the negative wording must not appear on the success line
    assert 'does not FAIL' not in plain.split('[OK]')[1]


def test_check_critical_clean_detects_src(tmp_project):
    (tmp_project / 'src').mkdir()
    (tmp_project / 'src' / 'a.py').write_text('x')
    dirty = gitguard.check_critical_clean(tmp_project)
    assert dirty  # uncommitted src/ change


def test_git_status_all_categories(tmp_project):
    (tmp_project / 'src').mkdir()
    (tmp_project / 'src' / 'a.py').write_text('x')
    gs = gitguard.git_status_all(tmp_project)
    assert gs['by_type']['untracked']['src']['all'] == ['src/a.py']


def test_remove_untracked_only_drops_untracked_under_prefix(tmp_project):
    import subprocess
    root = tmp_project
    (root / 'src').mkdir()
    (root / 'src' / 'tracked.py').write_text('keep\n')
    (root / 'tests').mkdir()
    (root / 'tests' / 'new_case.f').write_text('untracked test\n')
    subprocess.run(['git', '-C', str(root), 'add', 'src/tracked.py'], check=True)
    subprocess.run(['git', '-C', str(root), 'commit', '-q', '-m', 'seed'], check=True)

    (root / 'src' / 'stray.h').write_text('debris\n')
    (root / 'src' / 'pkg').mkdir()
    (root / 'src' / 'pkg' / 'x.h').write_text('debris\n')
    (root / 'src' / 'link').symlink_to(root / 'tests')   # must not follow it

    removed = gitguard.remove_untracked(
        root, ['src/stray.h', 'src/pkg/x.h', 'src/link', 'tests/new_case.f'], 'src')

    assert sorted(removed) == ['src/link', 'src/pkg/x.h', 'src/stray.h']
    assert (root / 'src' / 'tracked.py').read_text() == 'keep\n'
    assert not (root / 'src' / 'stray.h').exists()
    assert not (root / 'src' / 'link').is_symlink()
    # the symlink's TARGET and a path outside src/ survive
    assert (root / 'tests' / 'new_case.f').exists()
