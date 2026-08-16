"""Tests for stale Fortran module-file purging before mixed builds."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import build  # noqa: E402
from edd import dependency  # noqa: E402


def test_purge_stale_module_files(tmp_path):
    mod_dir = tmp_path / 'mod'
    mod_dir.mkdir()
    stale = mod_dir / 'pentium_ii_kind.mod'
    keep = mod_dir / 'other.mod'
    stale.write_text('stale')
    keep.write_text('keep')

    deps = dependency.ModuleDependencies(
        module_defs={'Modules/PENTIUM_II_KIND.f90': {'pentium_ii_kind'}},
        order=['Modules/PENTIUM_II_KIND.f90'],
    )

    class Ctx:
        pass

    ctx = Ctx()
    ctx.build_curr = tmp_path
    ctx.module_dirs = [Path('mod')]
    ctx.deps = deps
    ctx.pass_wip_set = lambda: {'Modules/PENTIUM_II_KIND.f90'}

    build._purge_stale_module_files(ctx)
    assert not stale.exists()
    assert keep.exists()
