"""The reference build produces the compile database the config declares.

LAPACK's plan comes from ``compile_commands.json``, which is a BUILD ARTIFACT:
CMake writes it when it configures the reference build
(``-DCMAKE_EXPORT_COMPILE_COMMANDS=ON``), into that build's directory.  It is
git-ignored and, until this change, nothing in the EDD flow produced it at the
path the config names — so a clean ``build_lapack/`` made ``edd_loop.py`` die
at startup with a raw FileNotFoundError, before any flow step ran:

    edd_loop.py:84 -> edd/config.py:94 -> src/build_plan.py:78
    -> compile_commands.py:74 -> FileNotFoundError

The ordering that fixes it is the one the flow already has — reference build,
then conversion — with the plan resolved in between instead of at startup:

    edd_ensure_origin -> edd_resolve_plan -> edd_ensure_candidates -> ...

These tests pin the two halves: resolving is DEFERRED (so startup tolerates a
missing database), and the reference build PUBLISHES it where the config
points.  Both are judged at the root, not through a downstream symptom.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import bench  # noqa: E402
from edd import config  # noqa: E402
from edd import state as st  # noqa: E402
from edd.mod import ABORT, NEXT  # noqa: E402
from edd.modules import edd_mods  # noqa: E402

# A minimal but VALID compile database: one entry naming one real file.
def _write_cc(path: Path, src: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([{
        'directory': str(src.parent),
        'command': f'gfortran -c {src}',
        'file': str(src),
    }]))


def _project(tmp_path: Path) -> tuple[Path, Path, Path]:
    """(config_path, target_dir, source_file) for a one-file corpus."""
    src = tmp_path / 'src' / 'a.f'
    src.parent.mkdir(parents=True)
    src.write_text('      SUBROUTINE A\n      END\n')
    cfg_path = tmp_path / 'proj.json'
    cfg_path.write_text(json.dumps({
        'source_dirs': [str(src.parent)],
        'target_dir': str(tmp_path / 'build_x'),
        'compile_commands': str(tmp_path / 'build_x' / 'compile_commands.json'),
    }))
    return cfg_path, tmp_path / 'build_x', src


class TestLoadConfigDefersResolution:
    def test_default_still_resolves_and_raises_on_missing(self, tmp_path):
        """The DEFAULT behaviour is unchanged — find_bad_apples and the sweep
        drivers keep resolving at load, and a missing database is still an
        error there."""
        cfg_path, _target, _src = _project(tmp_path)
        with pytest.raises(FileNotFoundError):
            config.load_config(cfg_path)

    def test_opt_out_tolerates_a_missing_database(self, tmp_path):
        """resolve_plan_now=False must NOT parse the database — that is what
        lets edd_loop start before its reference build has run."""
        cfg_path, _target, _src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        assert 'sources' not in cfg, (
            'the plan must not be resolved when resolution is deferred')

    def test_resolved_plan_is_present_in_the_default_path(self, tmp_path):
        cfg_path, target, src = _project(tmp_path)
        _write_cc(target / 'compile_commands.json', src)
        cfg = config.load_config(cfg_path)
        assert cfg['sources'] == [src], 'the default path still resolves'


class TestEnsurePlan:
    def test_resolves_once_the_database_exists(self, tmp_path):
        cfg_path, target, src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        _write_cc(target / 'compile_commands.json', src)

        ctx = _ctx(tmp_path, cfg)
        config.ensure_plan(ctx)
        assert ctx.cfg['sources'] == [src]
        assert ctx.cfg['tree_roots'], 'tree_roots is what places each file'

    def test_is_idempotent(self, tmp_path):
        """A second call must not re-parse (the front end resolves ONCE)."""
        cfg_path, target, src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        _write_cc(target / 'compile_commands.json', src)
        ctx = _ctx(tmp_path, cfg)

        config.ensure_plan(ctx)
        first = ctx.cfg['sources']
        config.ensure_plan(ctx)
        assert ctx.cfg['sources'] is first or ctx.cfg['sources'] == first

    def test_still_raises_when_the_database_is_absent(self, tmp_path):
        cfg_path, _target, _src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        ctx = _ctx(tmp_path, cfg)
        with pytest.raises(FileNotFoundError):
            config.ensure_plan(ctx)


class TestResolvePlanStep:
    def test_aborts_clearly_when_the_database_is_missing(self, tmp_path):
        """A flow step, not a stack trace: the operator gets an ABORT naming
        the cause (the reference build did not produce it)."""
        cfg_path, _target, _src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        ctx = _ctx(tmp_path, cfg)
        assert edd_mods.edd_resolve_plan(ctx) == ABORT

    def test_proceeds_once_the_database_exists(self, tmp_path):
        cfg_path, target, src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        _write_cc(target / 'compile_commands.json', src)
        ctx = _ctx(tmp_path, cfg)
        assert edd_mods.edd_resolve_plan(ctx) == NEXT
        assert ctx.cfg['sources'] == [src]


class TestPublishFromTheOriginBuild:
    def test_copies_the_database_to_the_declared_path(self, tmp_path):
        """The reference build's database lands where the config points."""
        cfg_path, target, src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        scratch = target / '_origin_debug_tmp'
        _write_cc(scratch / 'compile_commands.json', src)

        bench._publish_compile_commands(cfg, scratch)

        declared = Path(cfg['compile_commands'])
        assert declared.exists(), 'the config-declared path must be populated'
        assert json.loads(declared.read_text()) == \
            json.loads((scratch / 'compile_commands.json').read_text())

    def test_does_not_re_copy_an_existing_database(self, tmp_path):
        """Reuse must not rewrite it — a rewrite changes mtime and can force
        downstream reconciliation for no reason."""
        cfg_path, target, src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        scratch = target / '_origin_debug_tmp'
        _write_cc(scratch / 'compile_commands.json', src)
        declared = Path(cfg['compile_commands'])
        declared.parent.mkdir(parents=True, exist_ok=True)
        declared.write_text('[]')
        before = declared.stat().st_mtime_ns

        bench._publish_compile_commands(cfg, scratch)

        assert declared.read_text() == '[]', 'the existing file was replaced'
        assert declared.stat().st_mtime_ns == before

    def test_is_a_noop_when_the_build_produced_nothing(self, tmp_path):
        """A build dir with no database (a corpus that does not export one)
        must not raise — publishing is best-effort, resolving reports the
        real failure."""
        cfg_path, target, _src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        scratch = target / '_origin_debug_tmp'
        scratch.mkdir(parents=True)
        bench._publish_compile_commands(cfg, scratch)  # must not raise

    def test_is_a_noop_without_a_declared_path(self, tmp_path):
        """A corpus that declares no compile_commands is untouched."""
        cfg_path, target, _src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        cfg.pop('compile_commands')
        scratch = target / '_origin_debug_tmp'
        scratch.mkdir(parents=True)
        bench._publish_compile_commands(cfg, scratch)  # must not raise


class TestFlowOrder:
    def test_origin_precedes_plan_resolution(self):
        """The ordering IS the fix: resolve after the build that produces
        the database, before the conversion that consumes it."""
        flow = edd_mods.edd_flow(None)
        order = [s for s in flow if isinstance(s, str)]
        assert order.index('edd_ensure_origin') < \
            order.index('edd_resolve_plan')
        assert order.index('edd_resolve_plan') < \
            order.index('edd_ensure_candidates')


def _ctx(tmp_path, cfg):
    """A minimal ctx carrying just the config (ensure_plan touches nothing
    else)."""
    from edd.context import EddContext

    class Args:
        mode = 'debug'
        all_cpp = False

    ctx = EddContext.__new__(EddContext)
    ctx.cfg = cfg
    ctx.args = Args()
    ctx.target_dir = Path(cfg['target_dir'])
    return ctx


class TestCompilerComesFromTheDatabase:
    """`fc` is the DATABASE's answer, not a config field or a default.

    A corpus described by its compile database must not have to restate which
    compiler it uses: every entry records it.  The config used to carry `fc`,
    and with that field removed the value fell back to
    ``setdefault('fc', 'gfortran')`` — which is correct for LAPACK only
    because LAPACK happens to BE gfortran.  An ifort corpus would have been
    silently converted as gfortran.
    """

    def _ifort_cc(self, path: Path, src: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps([{
            'directory': str(src.parent),
            'command': f'/opt/intel/bin/ifort -c {src}',
            'file': str(src),
        }]))

    def test_fc_is_read_from_the_database(self, tmp_path):
        cfg_path, target, src = _project(tmp_path)
        cfg = json.loads(cfg_path.read_text())
        cfg.pop('fc', None)                      # the shape after the slimming
        cfg_path.write_text(json.dumps(cfg))
        self._ifort_cc(target / 'compile_commands.json', src)

        got = config.load_config(cfg_path)
        assert got['fc'] == 'ifort', (
            f"the database says ifort; a default would have said gfortran "
            f"(got {got['fc']!r})")

    def test_an_explicit_fc_still_wins(self, tmp_path):
        """A corpus that declares `fc` is not second-guessed by the database."""
        cfg_path, target, src = _project(tmp_path)
        cfg = json.loads(cfg_path.read_text())
        cfg['fc'] = 'ifort'
        cfg_path.write_text(json.dumps(cfg))
        _write_cc(target / 'compile_commands.json', src)   # gfortran entries

        assert config.load_config(cfg_path)['fc'] == 'ifort'

    def test_a_corpus_without_a_database_keeps_the_default(self, tmp_path):
        src = tmp_path / 'src' / 'a.f'
        src.parent.mkdir(parents=True)
        src.write_text('      SUBROUTINE A\n      END\n')
        cfg_path = tmp_path / 'proj.json'
        cfg_path.write_text(json.dumps({
            'source_dirs': [str(src.parent)],
            'target_dir': str(tmp_path / 'build_x'),
        }))
        assert config.load_config(cfg_path)['fc'] == 'gfortran'
