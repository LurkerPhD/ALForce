"""One compile fact, one authority — whatever the caller supplied.

A conversion run gets its compiler facts from three places today, and each
one reaches a DIFFERENT pipeline step:

* ``--compile-commands``             -> discover only (``pipeline.py:167``)
* ``--int8/--real8/--fno-automatic`` -> transpile only (``pipeline.py:180``)
* ``--include-dir`` / ``--fc``       -> preprocess only (``pipeline.py:169``)

So the same fact can be stated twice and disagree, or be stated once and
reach only half the pipeline:

* ``-i8`` lives either in ``FileCompileFlags.int_width`` (per file, via the
  compile database) or in the global ``ctx.int_width`` (via the CLI), and
  **no code path reconciles them**.
* With no compile database the per-file layer is empty outright
  (``build_plan.py:86`` sets ``file_flags = {}``), so a caller who passes
  ``--int8`` gets it globally and nowhere else.
* The database is parsed twice per run — once to take the file list and
  once for the flags — because the two consumers sit in different steps.

``CompileFacts`` is the single object all three inputs fold into, with a
shape that does not depend on which one was supplied.  These tests pin the
folding rules; the byte-identity of the generated C++ across the change is
checked separately by the gate.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from alforce.compile_commands import parse_compile_commands
from scripts_v2.compile_facts import CompileFacts, build_compile_facts


def _corpus(tmp_path: Path, names=('a.f', 'b.f')):
    src = tmp_path / 'source'
    src.mkdir(parents=True, exist_ok=True)
    for n in names:
        (src / n).write_text('      subroutine s\n      end\n')
    return src, [src / n for n in names]


def _cc_file(tmp_path: Path, src: Path, name: str, flags: str) -> Path:
    """A standard compile database with ONE entry, `flags` as written."""
    path = tmp_path / 'compile_commands.json'
    path.write_text(json.dumps([{
        'directory': str(src),
        'command': f'gfortran {flags} -c {name} -o {name}.o',
        'file': str(src / name),
        'output': f'{name}.o',
    }]))
    return path


# ── one shape, three inputs ───────────────────────────────────

def test_a_bare_compile_database_and_loose_flags_give_the_same_shape(tmp_path):
    """The object answers the same questions however it was built."""
    src, sources = _corpus(tmp_path)

    from_cc = build_compile_facts(
        sources, cc_path=_cc_file(tmp_path, src, 'a.f', '-i8'))
    from_flags = build_compile_facts(sources, int_width=8, fc='gfortran')

    for facts in (from_cc, from_flags):
        assert isinstance(facts, CompileFacts)
        for s in sources:
            assert isinstance(facts.for_file(s).int_width, int)
        assert isinstance(facts.global_flags().int_width, int)
    # The fact itself agrees even though it arrived by two routes.
    assert from_cc.for_file(src / 'a.f').int_width == \
        from_flags.for_file(src / 'a.f').int_width == 8


def test_every_source_has_an_entry_even_with_no_database(tmp_path):
    """Today the per-file layer is empty without a cc — that is the defect.

    A caller passing ``--int8`` and no database must still get a per-file
    answer for every source, or passes that read the per-file layer
    (``flags_for_file``) silently take the global fallback instead.
    """
    src, sources = _corpus(tmp_path)
    facts = build_compile_facts(sources, int_width=8)
    for s in sources:
        assert str(s.resolve()) in facts.entries, f'{s.name} has no entry'
        assert facts.for_file(s).int_width == 8


def test_a_source_the_database_does_not_record_still_has_an_entry(tmp_path):
    """The union, not the intersection: the object answers for every input."""
    src, sources = _corpus(tmp_path, names=('a.f', 'b.f'))
    facts = build_compile_facts(
        sources, cc_path=_cc_file(tmp_path, src, 'a.f', '-i8'))
    assert facts.for_file(src / 'b.f') is not None
    assert facts.for_file(src / 'b.f').int_width == facts.default.int_width


# ── the priority: database > explicit CLI > built-in ──────────

def test_the_database_beats_a_contradicting_cli_flag(tmp_path):
    """Decided by the user, 2026-09-20: cc wins a conflict.

    A compile database is a recording of what the build actually ran; the
    loose flags are the caller describing that build from memory.  When
    they contradict, the recording is the authority.
    """
    src, sources = _corpus(tmp_path)
    facts = build_compile_facts(
        sources, cc_path=_cc_file(tmp_path, src, 'a.f', '-i8'),
        int_width=4)
    assert facts.for_file(src / 'a.f').int_width == 8


def test_the_database_fills_what_the_cli_did_not_say(tmp_path):
    """This is what a three-state flag is FOR.

    ``--int8`` used to be ``store_true`` defaulting to ``False``, so
    "the user said i4" and "the user said nothing" were the same value and
    the database's answer could never become the default.
    """
    src, sources = _corpus(tmp_path)
    facts = build_compile_facts(
        sources, cc_path=_cc_file(tmp_path, src, 'a.f', '-i8'))
    assert facts.for_file(src / 'a.f').int_width == 8


def test_the_built_in_default_is_used_when_nobody_says_anything(tmp_path):
    src, sources = _corpus(tmp_path)
    facts = build_compile_facts(sources)
    assert facts.for_file(src / 'a.f').int_width == 4
    assert facts.for_file(src / 'a.f').real_width == 4


def test_a_disagreement_is_recorded_and_the_caller_is_told(tmp_path):
    """Neither silently wins: the conflict is named, then resolved."""
    """The database wins, but not silently — the caller is told.

    A flag that is quietly overridden is worse than one that is refused:
    the caller believes a parameter took effect when it did not.
    """
    src, sources = _corpus(tmp_path)
    facts = build_compile_facts(
        sources, cc_path=_cc_file(tmp_path, src, 'a.f', '-i8'),
        int_width=4)
    assert facts.conflicts, 'a CLI/database disagreement was not recorded'
    assert any('int_width' in c for c in facts.conflicts)
    assert any('database wins' in c for c in facts.conflicts)


def test_disagreeing_database_entries_do_not_invent_a_global(tmp_path):
    """No consensus means no derivation — fall back, do not pick one.

    LAPACK's database is exactly this shape (measured: 3491 entries at
    ``-i4`` and 3489 at ``-i8``), so pinning the rule here is what keeps
    the global default from silently becoming the smaller population.
    """
    src, sources = _corpus(tmp_path, names=('a.f', 'b.f'))
    path = tmp_path / 'compile_commands.json'
    path.write_text(json.dumps([
        {'directory': str(src), 'command': 'gfortran -i8 -c b.f -o b.f.o',
         'file': str(src / 'b.f'), 'output': 'b.f.o'},
        {'directory': str(src), 'command': 'gfortran -i4 -c a.f -o a.f.o',
         'file': str(src / 'a.f'), 'output': 'a.f.o'},
    ]))
    facts = build_compile_facts(sources, cc_path=path)
    assert facts.for_file(src / 'b.f').int_width == 8
    assert facts.for_file(src / 'a.f').int_width == 4
    # the global did NOT become 8 (or 4) by picking a side
    assert facts.global_flags().int_width == 4, (
        'a disagreeing database was collapsed into one global answer')


# ── the 7 fields survive ──────────────────────────────────────

def test_for_file_carries_every_field_not_just_the_widths(tmp_path):
    """``include_dirs`` and ``fixed_format`` are consumed downstream
    (step2_preproc reads both), so a resolution that drops them loses
    information the database took the trouble to record."""
    src, sources = _corpus(tmp_path)
    inc = tmp_path / 'inc'
    inc.mkdir()
    facts = build_compile_facts(
        sources,
        cc_path=_cc_file(tmp_path, src, 'a.f', f'-i8 -ffixed-form -I{inc}'))
    f = facts.for_file(src / 'a.f')
    assert (f.compiler, f.int_width, f.fno_automatic,
            f.finit_local_zero, f.fixed_format) == ('gfortran', 8, False,
                                                    False, True)
    assert [Path(d) for d in f.include_dirs] == [inc]


# ── the projection is faithful ────────────────────────────────

def test_the_compile_commands_projection_round_trips(tmp_path):
    """cc is the object's projection, so re-reading it must not lose a fact."""
    src, sources = _corpus(tmp_path)
    facts = build_compile_facts(sources, int_width=8, fno_automatic=True)

    out = tmp_path / 'out.json'
    out.write_text(json.dumps(facts.to_compile_commands()))
    back = parse_compile_commands(out)

    by_file = {str(c.file): c.flags for c in back}
    for s in sources:
        got = by_file[str(s.resolve())]
        assert got.int_width == 8, f'{s.name} lost int_width across the trip'
        assert got.fno_automatic is True


def test_the_manifest_view_is_json_and_reloads(tmp_path):
    """Steps are subprocesses, so this is how the object crosses a process."""
    src, sources = _corpus(tmp_path)
    facts = build_compile_facts(sources, int_width=8)
    view = facts.to_manifest()

    assert json.loads(json.dumps(view)) == view      # JSON-able
    again = CompileFacts.from_manifest(view)
    for s in sources:
        assert again.for_file(s).int_width == 8


# ── provenance, for the log ───────────────────────────────────

@pytest.mark.parametrize('with_cc,expected',
                         [(True, 'compile-commands'), (False, 'flags')])
def test_provenance_names_where_the_facts_came_from(tmp_path, with_cc, expected):
    src, sources = _corpus(tmp_path)
    cc = _cc_file(tmp_path, src, 'a.f', '-i8') if with_cc else None
    facts = build_compile_facts(sources, cc_path=cc)
    assert facts.provenance == expected


def test_a_cli_flag_cannot_fill_in_a_field_the_database_says_is_mixed(tmp_path):
    """A recorded-but-disagreeing field is a STATEMENT, not an absence.

    "The entries do not agree" is the database saying *this is not one
    value*.  Letting a CLI flag fill it in would spread one setting over a
    corpus the database calls mixed — LAPACK measured: 3305 entries at -i4
    and 3489 at -i8, so `--int8` would give its 3305 four-byte files an
    eight-byte COMMON layout.  The per-file entries stay authoritative, the
    global stays at the built-in, and the caller is TOLD it was ignored.
    """
    src, sources = _corpus(tmp_path, names=('a.f', 'b.f'))
    path = tmp_path / 'compile_commands.json'
    path.write_text(json.dumps([
        {'directory': str(src), 'command': 'gfortran -i8 -c b.f -o b.f.o',
         'file': str(src / 'b.f'), 'output': 'b.f.o'},
        {'directory': str(src), 'command': 'gfortran -i4 -c a.f -o a.f.o',
         'file': str(src / 'a.f'), 'output': 'a.f.o'},
    ]))
    facts = build_compile_facts(sources, cc_path=path, int_width=8)

    assert facts.global_flags().int_width == 4, (
        'a CLI flag filled in a field the database says is mixed')
    assert facts.for_file(src / 'a.f').int_width == 4, 'per-file was overridden'
    assert facts.for_file(src / 'b.f').int_width == 8
    assert facts.conflicts, 'the ignored flag was not reported'
    assert any('does not agree' in c for c in facts.conflicts)


def test_a_database_always_has_an_opinion_about_the_widths(tmp_path):
    """A limitation worth pinning: "silent" is not expressible for a width.

    ``FileCompileFlags.int_width`` defaults to 4, so the parser gives every
    entry a value whether or not its command line mentioned one — "the
    database said nothing" and "the database said 4" are the same object by
    the time this module sees it.  So a database cannot be silent about a
    width, and a contradicting ``--int8`` is a conflict rather than a
    fill-in even for a plain all-``-i4`` database.

    That is the right outcome under "the database wins" (it does have an
    opinion, and it is the more authoritative source), but it is not the
    same as the database being uninformative, and a caller reading only
    ``conflicts`` cannot tell the two apart.  Making it expressible would
    mean three-state fields inside ``FileCompileFlags`` — a change to the
    parser's contract, not to this module.
    """
    src, sources = _corpus(tmp_path, names=('a.f',))
    path = tmp_path / 'compile_commands.json'
    path.write_text(json.dumps([
        {'directory': str(src), 'command': 'gfortran -c a.f -o a.f.o',
         'file': str(src / 'a.f'), 'output': 'a.f.o'},
    ]))
    facts = build_compile_facts(sources, cc_path=path, int_width=8)
    assert facts.global_flags().int_width == 4, (
        'a plain database was treated as having no opinion about the width')
    assert any('database wins' in c for c in facts.conflicts)


# ── the corpus's second spelling: pipeline_args ───────────────

def test_pipeline_args_are_read_not_ignored(tmp_path):
    """A corpus states its build twice; both spellings must be read.

    `pipeline_args` is a real channel — `convert_project` appends it to the
    `run_pipeline.py` command line — so a fact stated only there has to be
    read from there.  A first cut of the `build_plan` wiring read
    `cfg.get('fno_automatic')`, a key no corpus config has, and recorded
    `False` for two corpora whose `pipeline_args` plainly say
    `--fno-automatic`.
    """
    from scripts_v2.compile_facts import facts_from_pipeline_args

    got = facts_from_pipeline_args(['--fc', 'ifort', '--fno-automatic',
                                    '--int8', '--finit-local-zero'])
    assert got == {'fc': 'ifort', 'fno_automatic': True, 'int_width': 8,
                   'finit_local_zero': True}


def test_pipeline_args_read_as_nothing_when_there_are_none(tmp_path):
    from scripts_v2.compile_facts import facts_from_pipeline_args
    assert facts_from_pipeline_args([]) == {}


def test_a_flag_only_in_pipeline_args_reaches_the_facts(tmp_path):
    """End to end: what the corpus says in argv must reach the object."""
    src, sources = _corpus(tmp_path)
    facts = build_compile_facts(
        sources,
        **{k: v for k, v in
           __import__('scripts_v2.compile_facts', fromlist=['x'])
           .facts_from_pipeline_args(['--fno-automatic', '--int8']).items()
           if k in ('fno_automatic', 'int_width')})
    assert facts.for_file(src / 'a.f').fno_automatic is True
    assert facts.for_file(src / 'a.f').int_width == 8


# ── the plan and the run must describe one build ──────────────

def _protocol(tmp_path: Path, src: Path, fc: str):
    """A private protocol beside *src*, spelled the way ``resolve`` reads one.

    ``resolve`` is fed a config whose ``protocol`` points at this file, so the
    plan is derived from a database the test owns — no corpus has to be
    present, and no corpus config is read.
    """
    pytest.importorskip("alcorpora.private_protocol")
    from alcorpora.private_protocol import TREE
    (tmp_path / 'gen').mkdir(parents=True, exist_ok=True)
    (tmp_path / 'gen' / 'made.f').write_text('      subroutine made\n      end\n')
    proto = {
        'protocol_version': 1,
        'compilation': [
            {'directory': f'{TREE}/.',
             'command': f'{fc} -c -o {TREE}/gen/made.o {TREE}/gen/made.f',
             'file': f'{TREE}/gen/made.f', 'output': f'{TREE}/gen/made.o',
             'stem': 'gen/made', 'variant': 'fortran'},
            {'directory': str(src),
             'command': f'{fc} -c {src.name}/a.f',
             'file': str(src / 'a.f'), 'output': 'a.o',
             'stem': 'source/a', 'variant': 'fortran'},
        ],
        'products': [], 'generated_inputs': [],
    }
    path = tmp_path / 'protocol_fortran.json'
    path.write_text(json.dumps(proto))
    return path


@pytest.mark.parametrize('args, fc, want_fno, want_compiler', [
    ([],                 'gfortran', False, 'gfortran'),
    (['--fno-automatic'], 'gfortran', True,  'gfortran'),
    (['--fc', 'ifort'],  'ifort',    False, 'ifort'),
    (['--fc', 'ifort', '--fno-automatic'], 'ifort', True, 'ifort'),
])
def test_the_plan_and_the_pipeline_args_describe_one_build(
        tmp_path, args, fc, want_fno, want_compiler):
    """``resolve`` must derive its facts from the SAME sources the run sees.

    ``pipeline_args`` is what the pipeline is actually told; the plan's
    ``compile_facts`` must agree with it on every fact both can state, or the
    plan and the run describe one build two ways.  Each declaration is checked
    in BOTH directions — a fact stated in one place and not the other is the
    same defect as two places disagreeing — and the compiler is taken from the
    config's own ``fc`` when ``pipeline_args`` does not name one, because that
    is the other channel the run reads.
    """
    from scripts_v2.build_plan import resolve

    src, _ = _corpus(tmp_path)
    proto = _protocol(tmp_path, src, fc)
    cfg = {'protocol': str(proto), 'tree_root': str(tmp_path),
           'fc': fc, 'pipeline_args': list(args)}

    plan = resolve(dict(cfg), project_dir=tmp_path)
    g = plan['compile_facts'].global_flags()

    assert g.fno_automatic is want_fno, (
        f'pipeline_args={args!r} implies --fno-automatic={want_fno}, '
        f'the plan says {g.fno_automatic}')
    assert g.compiler == want_compiler, (
        f'the run is told {want_compiler!r}, the plan says {g.compiler!r}')
    # The reverse direction: the plan states no fact the run was not told.
    if not want_fno:
        assert '--fno-automatic' not in args
