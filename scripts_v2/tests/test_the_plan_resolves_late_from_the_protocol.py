"""The corpus's protocol is the plan's one source, and it is resolved LATE.

A corpus is described by its private protocol (``scripts_v2.build_plan`` reads that
and nothing else).  The protocol is captured from a reference build, so on a
tree where it has not been committed it is not there yet — and that must not
kill the flow at startup, before any step has run:

    edd_loop.py -> edd/config.py -> src/build_plan.py
    -> ValueError: corpus declares no 'protocol'

The ordering that fixes it is the one the flow already has — reference build,
then conversion — with the plan resolved in between instead of at startup:

    edd_ensure_origin -> edd_resolve_plan -> edd_ensure_candidates -> ...

These tests pin both halves: resolving is DEFERRED (so startup tolerates an
absent protocol), and a missing one ABORTS as a flow step, naming the cause,
rather than surfacing as a stack trace.

The protocol used to be a compile database the flow PUBLISHED from the
reference build (``bench._publish_compile_commands``), and those tests are
gone with it: a protocol is an INPUT — the onboard skill writes it beside the
corpus it captured — so there is nothing to publish.  What replaces them is
the assertion that a missing protocol fails where it has a cause to name.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import config  # noqa: E402
from edd.mod import ABORT, NEXT  # noqa: E402
from edd.modules import edd_mods  # noqa: E402


def _write_protocol(path: Path, src: Path, compiler: str = 'gfortran') -> None:
    """A minimal but VALID protocol: one unit naming one real file.

    The first four fields are the standard compile-database ones, which is
    what makes a protocol readable as a database; ``stem`` and ``variant``
    are the protocol's own additions and are required for a unit to be
    placeable.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        'protocol_version': 1,
        'comment': 'test fixture',
        'compilation': [{
            'directory': '${TREE}/src',
            'command': f'{compiler} -c {src} -o a.o',
            'file': str(src),
            'output': 'a.o',
            'stem': 'src/a',
            'variant': 'fortran',
        }],
        'products': [],
    }))


def _project(tmp_path: Path) -> tuple[Path, Path, Path]:
    """(config_path, declared_protocol_path, source_file).

    The protocol is declared somewhere that does NOT exist yet: the point of
    the deferred-resolution tests is a tree before its reference build.
    """
    src = tmp_path / 'src' / 'a.f'
    src.parent.mkdir(parents=True)
    src.write_text('      SUBROUTINE A\n      END\n')
    cfg_path = tmp_path / 'proj.json'
    target = tmp_path / 'build_x'
    cfg_path.write_text(json.dumps({
        'protocol': str(target / 'protocol.json'),
        'tree_root': str(target),
        'target_dir': str(target),
    }))
    return cfg_path, target / 'protocol.json', src


class TestLoadConfigDefersResolution:
    def test_default_still_resolves_and_raises_on_missing(self, tmp_path):
        """The DEFAULT behaviour is unchanged — find_bad_apples and the sweep
        drivers keep resolving at load, and a missing protocol is still an
        error there."""
        cfg_path, _proto, _src = _project(tmp_path)
        with pytest.raises(ValueError):
            config.load_config(cfg_path)

    def test_opt_out_tolerates_a_missing_protocol(self, tmp_path):
        """resolve_plan_now=False must NOT parse the protocol — that is what
        lets edd_loop start before its reference build has run."""
        cfg_path, _proto, _src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        assert 'sources' not in cfg, (
            'the plan must not be resolved when resolution is deferred')

    def test_resolved_plan_is_present_in_the_default_path(self, tmp_path):
        cfg_path, proto, src = _project(tmp_path)
        _write_protocol(proto, src)
        cfg = config.load_config(cfg_path)
        assert cfg['sources'] == [src], 'the default path still resolves'


class TestEnsurePlan:
    def test_resolves_once_the_protocol_exists(self, tmp_path):
        cfg_path, proto, src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        _write_protocol(proto, src)

        ctx = _ctx(tmp_path, cfg)
        config.ensure_plan(ctx)
        assert ctx.cfg['sources'] == [src]
        assert ctx.cfg['tree_roots'], 'tree_roots is what places each file'

    def test_is_idempotent(self, tmp_path):
        """A second call must not re-parse (the front end resolves ONCE)."""
        cfg_path, proto, src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        _write_protocol(proto, src)
        ctx = _ctx(tmp_path, cfg)

        config.ensure_plan(ctx)
        first = ctx.cfg['sources']
        config.ensure_plan(ctx)
        assert ctx.cfg['sources'] is first or ctx.cfg['sources'] == first

    def test_still_raises_when_the_protocol_is_absent(self, tmp_path):
        cfg_path, _proto, _src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        ctx = _ctx(tmp_path, cfg)
        with pytest.raises(ValueError):
            config.ensure_plan(ctx)


class TestResolvePlanStep:
    def test_aborts_clearly_when_the_protocol_is_missing(self, tmp_path):
        """A flow step, not a stack trace: the operator gets an ABORT naming
        the cause (no protocol has been captured for this corpus)."""
        cfg_path, _proto, _src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        ctx = _ctx(tmp_path, cfg)
        assert edd_mods.edd_resolve_plan(ctx) == ABORT

    def test_proceeds_once_the_protocol_exists(self, tmp_path):
        cfg_path, proto, src = _project(tmp_path)
        cfg = config.load_config(cfg_path, resolve_plan_now=False)
        _write_protocol(proto, src)
        ctx = _ctx(tmp_path, cfg)
        assert edd_mods.edd_resolve_plan(ctx) == NEXT
        assert ctx.cfg['sources'] == [src]


class TestFlowOrder:
    def test_origin_precedes_plan_resolution(self):
        """The ordering IS the fix: resolve after the build whose description
        the protocol is, before the conversion that consumes it."""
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


class TestCompilerComesFromTheProtocol:
    """`fc` is the PROTOCOL's answer, not a config field or a default.

    A corpus described by its protocol must not have to restate which
    compiler it uses: every entry records it.  The config used to carry `fc`,
    and with that field removed the value fell back to
    ``setdefault('fc', 'gfortran')`` — which is correct for LAPACK only
    because LAPACK happens to BE gfortran.  An ifort corpus would have been
    silently converted as gfortran.
    """

    def test_fc_is_read_from_the_protocol(self, tmp_path):
        cfg_path, proto, src = _project(tmp_path)
        cfg = json.loads(cfg_path.read_text())
        cfg.pop('fc', None)                      # the shape after the slimming
        cfg_path.write_text(json.dumps(cfg))
        _write_protocol(proto, src, compiler='/opt/intel/bin/ifort')

        got = config.load_config(cfg_path)
        assert got['fc'] == 'ifort', (
            f"the protocol says ifort; a default would have said gfortran "
            f"(got {got['fc']!r})")

    def test_an_explicit_fc_still_wins(self, tmp_path):
        """A corpus that declares `fc` is not second-guessed by the protocol."""
        cfg_path, proto, src = _project(tmp_path)
        cfg = json.loads(cfg_path.read_text())
        cfg['fc'] = 'ifort'
        cfg_path.write_text(json.dumps(cfg))
        _write_protocol(proto, src)              # gfortran entries

        assert config.load_config(cfg_path)['fc'] == 'ifort'

    def test_a_corpus_with_no_compiler_in_its_protocol_keeps_the_default(
            self, tmp_path):
        cfg_path, proto, src = _project(tmp_path)
        _write_protocol(proto, src)
        # An entry whose command names no compiler the table knows.
        proto.write_text(json.dumps({
            'protocol_version': 1,
            'compilation': [{
                'directory': '${TREE}/src',
                'command': f'cc -c {src} -o a.o',
                'file': str(src),
                'output': 'a.o',
                'stem': 'src/a',
                'variant': 'fortran',
            }],
            'products': [],
        }))
        assert config.load_config(cfg_path)['fc'] == 'gfortran'
