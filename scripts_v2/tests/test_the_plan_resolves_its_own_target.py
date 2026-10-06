"""The plan resolves its OWN target; the flow must not override it with the
``<tree>/bin/<name>`` convention.

Where a corpus's product sits is the PLAN's declaration, and the two shapes
name it differently: a ``product`` corpus lists the directories its product
may be in (``<tree>/source/mds``, ``<tree>/Binaries`` — spellings the
``bin/`` convention does not know), and a ``tree`` corpus is judged where the
build system put its registrations.  ``edd.build.build_and_bench`` used to
compute ``<tree>/bin/<binary_name>`` and pass it as the target slot, which
overrides the plan's own answer.

Measured on Reference-LAPACK: the plan says ``target.kind: tree`` and
resolves to ``<tree>/build`` (where ``CTestTestfile.cmake`` lives), while the
harness ran ``ctest`` in ``<tree>/bin/lapack`` and died on

    FileNotFoundError: [Errno 2] No such file or directory: '.../bin/lapack'

The path is still used for the build IDENTITY (the ``build hash:`` line) —
it names where a one-product corpus's binary is, and that is all it is good
for.  It is not the plan's target.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import build  # noqa: E402


class _Builder:
    BINARY_NAME = 'lapack'

    def _build_mixed(self, *a, **k):
        return True, 'ok'


class _Args:
    jobs = 1


class _Ctx:
    def __init__(self, tmp_path):
        self.stem_status = {}
        self.builder = _Builder()
        self.deps = None
        self.module_dirs = []
        self.build_curr = tmp_path
        self.target_dir = tmp_path
        self.cpp_candidates = tmp_path / 'cpp_candidates'
        self.args = _Args()
        self.fflags = []
        self.cxxflags = []
        self.cfg = {}
        self.origin_dir = tmp_path / 'origin'

    def pass_wip_set(self):
        return set()


def test_the_flow_does_not_override_the_plans_target(tmp_path, monkeypatch):
    """``run_benchmark_suite`` is handed ``None`` for the target, so the plan
    resolves it.  This is what makes a ``tree`` corpus run where its
    registrations are and a ``product`` corpus where its product is."""
    seen = {}

    def fake_bench(exe_path, **kwargs):
        seen['exe_path'] = exe_path
        return 'PASS: 1', True

    monkeypatch.setattr(build.reconcile, 'ensure_current', lambda ctx: False)
    monkeypatch.setattr(build.bench, 'run_benchmark_suite', fake_bench)

    ok, _out, _details, _elapsed = build.build_and_bench(
        _Ctx(tmp_path), clean=False, prev_converted=None,
        incremental_override=False)

    assert ok
    assert seen['exe_path'] is None, (
        'the flow passed a target to the plan; the plan declares its own')
