"""A tree corpus's registrations can be under `curr/` OR under `build/`.

A tree corpus is judged where the build system put its CTest registrations.
The EDD mixed tree keeps them under `curr/`, but CMake's own default
out-of-source build — which is what a corpus measured in its single tree (the
pure-Fortran reference onboarding verifies against) is — writes them under
`build/`.  The search knew only the first layout, so a `build/`-layout tree
resolved to a directory with no registrations, the suite ran ZERO cases, and
the run reported TOTAL 0: a verdict with nothing behind it.
"""

from __future__ import annotations

from pathlib import Path

from scripts_v2.edd import bench_cli
from scripts_v2.verification_plan import VerificationPlan

_TREE_PLAN = VerificationPlan.from_json({
    'plan_version': 1,
    'target': {'kind': 'tree'},
    'cases': {'kind': 'build_system_tests', 'tests': 'protocol.tests'},
    'inputs': {}, 'staging': [],
    'run': {'kind': 'suite', 'argv': ['ctest', '-V', '--timeout', '60'],
            'cwd': '{target}', 'exit_accept': [0], 'case_timeout_s': 60},
    'produced': [],
    'golden': {'source': 'none', 'root': '{origin}', 'path': '',
               'stamp': 'self_verifying.origin'},
    'assertions': [{'kind': 'self_report', 'in': 'suite_stdout',
                    'reader': {'pattern': r'(?P<total>\d+) tests'},
                    'require_min': {'total': 1}}],
    'report': {'repeats': 1},
    'summary': {'require_min': {'pass': 1}},
})


def test_a_build_dir_layout_tree_is_found(tmp_path):
    """CMake's out-of-source layout: registrations under `<tree>/build`."""
    tree = tmp_path / 'origin_release'
    (tree / 'build').mkdir(parents=True)
    (tree / 'build' / 'CTestTestfile.cmake').write_text('# tests\n')

    got = bench_cli._target(_TREE_PLAN, tree, None)

    assert got == tree / 'build', got
    assert (got / 'CTestTestfile.cmake').is_file()


def test_a_curr_layout_tree_is_still_found(tmp_path):
    """The EDD mixed tree: registrations under `<tree>/curr/build`."""
    tree = tmp_path / 'build_corpus'
    (tree / 'curr' / 'build').mkdir(parents=True)
    (tree / 'curr' / 'build' / 'CTestTestfile.cmake').write_text('# tests\n')

    got = bench_cli._target(_TREE_PLAN, tree, None)

    assert got == tree / 'curr' / 'build', got
