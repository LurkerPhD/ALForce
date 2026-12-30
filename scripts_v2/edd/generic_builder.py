"""The seven ``BUILDER_CONTRACT`` members, for ANY corpus.

A corpus is onboarded once — the skill reads its own build and writes a
private protocol — and from then on it is described entirely by DATA: that
protocol plus the deployment facts the protocol cannot carry (which driver
pair to flip through, where converted sources live, which runtime to
include).  Nothing is imported from the corpus's directory.

That replaces three per-corpus modules that implemented one idea three
times.  The idea: a state table says which form each unit takes; the two
protocols say what those forms ARE (the C++ one DERIVED, not read); and the
pair produces one flat ``CMakeLists.txt`` (:mod:`alcorpora.flat_cmake`).  This
module is the adapter that puts that idea behind the interface the flow
already calls.

Why the C++ protocol is derived: it is not a fact about the corpus.  It is
the same build with a different driver, so it is a pure function of the
Fortran protocol plus the declared driver pair — see
:mod:`scripts_v2.protocol_variant`, where the mapping is a table.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Optional, Tuple

# This module is BOTH the flow's builder and a standalone build CLI
# (`rebuild_from_archive.py` calls it as a subprocess).  Run standalone its
# ``sys.path[0]`` is ``scripts_v2/edd``, so neither ``scripts_v2.*`` nor the
# PDD submodule's ``alcorpora`` would import; the repo root is added here so
# the CLI works however it is launched, rather than only through the front
# end.  ``scripts_v2/__init__`` puts the ``ALCorpora`` submodule on the path
# in turn — importing the package is what performs that bootstrap, so it runs
# before the ``alcorpora`` import below.
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import scripts_v2  # noqa: E402,F401  (bootstraps the ALCorpora submodule path)

from alcorpora.flat_cmake import flat_cmake  # noqa: E402
from scripts_v2.edd import flip  # noqa: E402
from scripts_v2.protocol_variant import merge_variants  # noqa: E402
from alcorpora.private_protocol import Protocol, ProtocolError, TREE, expand_tree  # noqa: E402

__all__ = ['CorpusLayout', 'GenericBuilder', 'BuildResult',
           'DEFAULT_MODE_FLAGS']

_OPT_FLAG_RE = re.compile(r'(?<![\w-])-O(?:[0-3sgz]|fast)\b')


def _extract_opt_flag(flags: str) -> str:
    """Return the last ``-O*`` token in *flags*, or ``''`` if none."""
    found = _OPT_FLAG_RE.findall(flags or '')
    return found[-1] if found else ''

#: The flags a corpus gets when it declares none.  These are the values the
#: three shipped corpora use, stated once here rather than three times
#: inside three modules.
DEFAULT_MODE_FLAGS = {
    'debug': ('-O0 -g', '-O0 -g -std=c++17'),
    'release': ('-O2 -fno-automatic', '-O2'),
    'relwithdebinfo': ('-O2 -g -fno-automatic', '-O2 -g'),
}


@dataclass(frozen=True)
class BuildResult:
    """What a build attempt says: whether it worked, and everything it said.

    *output* is the WHOLE output, not the tail: a compile error and the line
    that caused it can be hundreds of lines apart, and a caller that shows
    the last N lines is showing the linker's summary of a problem the
    compiler described.
    """

    ok: bool
    output: str = ''


@dataclass
class CorpusLayout:
    """Everything the generic builder needs, all of it data."""

    target_dir: Path
    #: The protocol the skill produced.  Relative names resolve against
    #: *target_dir*.
    protocol_fortran: str = 'protocol_fortran.json'
    #: An optional HAND-WRITTEN C++ protocol.  ``None`` — the normal case —
    #: means "derive it", which is the only path any flow uses.
    protocol_cpp: str | None = None
    #: The conversion output root, ``${TREE}``-anchored or absolute.
    cpp_root: str = f'{TREE}/cpp_candidates'
    #: The directory CONTAINING ``runtime/`` — the alforce source root.
    runtime_include: str = ''
    #: The tree the PROTOCOL's ``${TREE}`` means — the tree its paths were
    #: RECORDED in, which is not the tree a build is made in.  MYSTRAN is
    #: the case that separates them: the protocol was captured from
    #: ``origin_release``, where its sources sit under
    #: ``origin_release/src_overlay/...``, and a build happens in ``curr``.
    #:
    #: It is a DECLARATION because the derivation is silent when wrong: a
    #: mapping that resolves the protocol's paths in the build tree measures
    #: them against roots they are not under, and the placement rule falls
    #: back to the source's last directory component — placing every unit
    #: too high while looking entirely well-formed.
    #:
    #: ``None`` means the config declared no capture instance, and the build
    #: tree is the only tree there is.
    capture_tree: Path | None = None
    #: The corpus's own source root, when its sources live outside the build
    #: tree.  A run spans two trees whenever the build generates sources
    #: (LAPACK's ``_64`` mirrors); each file keeps its path below ITS OWN.
    corpus_root: str = ''
    #: Which driver mapping the flip goes through — a KEY into
    #: ``scripts_v2/data/driver_map/pairs/``, so a third compiler is a third table
    #: rather than a third branch.
    driver_pair: str = 'gfortran->g++'
    #: Declared per-mode ``(fflags, cxxflags)``.  Corpus policy.
    mode_flags: dict = field(default_factory=dict)
    #: Extra include dirs beyond the mandatory ones.
    extra_includes: tuple[str, ...] = ()
    #: Flags every converted unit gets, beyond the mandatory set.
    policy_flags: tuple[str, ...] = ()
    #: Source optimization levels that must NOT carry to the converted C++,
    #: mapped to the level the corpus builds at instead (``{"-O2": "-O3"}``).
    #: Corpus-level, not pair-level: only the corpus whose converted level is
    #: actually wrong should move.
    optimize: dict = field(default_factory=dict)
    #: The DECLARED object-naming rule; the build system owns that namespace.
    object_rule: str = 'source_name'
    fc: str = 'gfortran'
    #: Declared when the products do not name one — a corpus whose run target
    #: is a whole test tree (LAPACK has 62 binaries) still needs "the exe".
    binary_name: str = ''
    #: Extra flags appended for the origin (pure-Fortran) build.
    extra_fflags: str = ''
    #: Trees to COPY into a fresh build tree, as ``(from, to)`` pairs, both
    #: relative to the config dir and to the build tree respectively.
    #:
    #: This is a deployment fact and not a protocol one.  MYSTRAN's build
    #: compiles sources it first copied into ``<tree>/src_overlay`` — the
    #: copy carries the headers GKlib includes by name — and a replay that
    #: makes only what the protocol names finds neither the headers nor the
    #: directories.  The protocol cannot carry it: copying a tree is not a
    #: command that produces a source, and a protocol that tried would be
    #: describing a build system's step rather than the build.
    overlay: tuple[tuple[str, str], ...] = ()
    cmake_generator: str = 'Ninja'
    #: Does this corpus need OpenMP turned ON?  True when a unit the protocol
    #: COMPILES contains an OpenMP sentinelled directive (see
    #: ``builder_seam.openmp_sources``, the one place that answers it).  Both
    #: sides then carry the flag — the Fortran the reference build compiles
    #: and the converted C++ — because comparing a parallel build against a
    #: serial one is not a comparison.
    openmp: bool = False

    #: Where a RELATIVE protocol name resolves from.  The corpus config's own
    #: directory — the same base every other relative path in that file uses
    #: (`compile_commands` is spelled the same way) — and NOT `target_dir`:
    #: a corpus declares `build_lapack/protocol_fortran.json` while its
    #: `target_dir` is already `build_lapack`, so resolving against the
    #: latter asks for `build_lapack/build_lapack/...`.
    config_dir: Path = field(default_factory=Path)

    def protocol_path(self, name: str) -> Path:
        p = Path(name)
        if p.is_absolute():
            return p
        base = Path(self.config_dir) if str(self.config_dir) else Path.cwd()
        return base / p

    def load_fortran(self) -> Protocol:
        """The Fortran protocol.  REQUIRED, so a missing file is an error
        naming the path and the key — not a bare FileNotFoundError from
        three frames down."""
        path = self.protocol_path(self.protocol_fortran)
        if not path.is_file():
            raise ProtocolError(
                f'the Fortran protocol is missing: {path} (declared by the '
                f'config\'s `protocol` key). A build cannot be described '
                f'without it; onboard the corpus first, or correct the '
                f'declaration.')
        return Protocol.load(path)

    def load_cpp(self) -> Protocol:
        """The hand-written C++ protocol, if one was declared.

        Empty is the normal case and not an error: the C++ side is DERIVED
        from the Fortran one, and a corpus that has not been converted
        anywhere has nothing else to say.
        """
        if self.protocol_cpp is None:
            return Protocol()
        path = self.protocol_path(self.protocol_cpp)
        if not path.is_file():
            return Protocol()
        return Protocol.load(path)

    def deployment(self, tree: Path):
        """The facts the protocol cannot carry, as :class:`Deployment`."""
        from scripts_v2.protocol_variant import Deployment
        return Deployment(
            tree=Path(tree), cpp_root=self.cpp_root,
            runtime_include=self.runtime_include,
            corpus_root=self.corpus_root,
            object_rule=self.object_rule,
            policy_flags=self.policy_flags,
            optimize=dict(self.optimize or {}),
            extra_includes=self.extra_includes,
            # Where the PROTOCOL's own paths live, and the protocol itself:
            # placement is measured from both, because the converter
            # measures its write path from both.  They travel as DATA rather
            # than as a resolved root list — a config restating the roots is
            # the bug class this exists to close, and the protocol is the
            # only authority on which trees there are.
            capture_tree=str(self.capture_tree or ''),
            protocol_path=str(self.protocol_path(self.protocol_fortran)),
            openmp=bool(self.openmp))


def _tail_key(text: str) -> str:
    """The comparison form of a stem or a state key.

    Strip the extension, then the leading path: what both spellings of one
    unit are guaranteed to share is the tail, because only the WIDTH of the
    root they were measured from differs.  Lower-cased because the two
    producers do not agree on case (a plan yields ``.F90`` where the source
    is ``.f90``).
    """
    from alcorpora.private_protocol import canonical_stem
    return canonical_stem(text).rsplit('/', 1)[-1].lower()



def _warn_on_unmatched_state(state_map: dict, layout: CorpusLayout) -> None:
    """Say so when the state table cannot be matched to the protocol.

    A table whose keys match nothing is a table with no effect, and the build
    it produces — everything in Fortran — looks like a success.  That is how
    a whole-tree all-C++ check came to pass while compiling no C++.
    """
    if not state_map:
        return
    try:
        fortran = layout.load_fortran()
    except ProtocolError:
        return
    if flip._state_for_stems(state_map, flip.variants_of(fortran)):
        return
    stems = sorted(e.stem for e in fortran.compilation)[:2]
    print(f'WARNING: none of the {len(state_map)} state-table keys match any '
          f'of the {len(fortran.compilation)} protocol stems, so the state '
          f'has NO effect on this build — every stem will build as Fortran. '
          f'state key sample: {sorted(state_map)[:2]}; stem sample: {stems}',
          file=sys.stderr)


def _stem_object_names(stem: str) -> tuple[str, ...]:
    """The object files a CONVERTED *stem* could have produced.

    Both object rules, because which one applies is the corpus's declaration
    and the guard's job is to answer "did this build as C++", not to insist
    on a spelling.  A make build emits ``<stem>.o`` for both variants, so the
    bare name has to be considered.
    """
    from alcorpora.private_protocol import canonical_stem
    base = canonical_stem(Path(stem).name)
    return (f'{base}.cpp.o', f'{base}.o')


def _fortran_objects(stem: str) -> tuple[str, ...]:
    """The objects a FORTRAN compile of *stem* could have produced.

    Symmetric with :func:`_stem_object_names`: a stem that just left the
    converted set strands its ``.cpp.o``, and one that just entered it
    strands the Fortran object — which makes the conversions-on-disk check
    answer on a file nothing will rebuild.
    """
    from alcorpora.private_protocol import canonical_stem
    base = canonical_stem(Path(stem).name)
    return (f'{base}.f.o', f'{base}.f90.o', f'{base}.F.o', f'{base}.F90.o',
            f'{base}.for.o', f'{base}.f77.o')


class GenericBuilder:
    """The seven ``BUILDER_CONTRACT`` members, for any corpus."""

    #: ONE signature for all corpora.  The per-corpus modules disagreed on
    #: `clean`'s default and on which parameter sat third in
    #: `_regenerate_makefiles`; a caller could not tell which it was talking
    #: to, and the disagreement was invisible only because the bodies were
    #: duck-typed.
    SIGNATURE = ('build_dir', 'f2c_state', 'jobs', 'fflags', 'cxxflags',
                 'clean', 'incremental', 'cpp_candidates_dir',
                 'prev_converted')

    def __init__(self, layout: CorpusLayout):
        self.layout = layout
        if not layout.runtime_include:
            raise ProtocolError(
                'runtime_include is required: generated C++ includes '
                '"runtime/common.h", which resolves against the directory '
                'containing runtime/')

    # ── identity ──────────────────────────────────────────────
    @property
    def BINARY_NAME(self) -> str:
        """The single executable a caller looks for, when the corpus has one.

        Declared when the products do not name it; otherwise the first
        executable product's file name.  A corpus whose run target is a whole
        test tree declares one, because its products are many binaries and
        the harness's "the exe" is a convention it still needs.
        """
        if self.layout.binary_name:
            return self.layout.binary_name
        for p in self.layout.load_fortran().products:
            if p.kind == 'exe':
                return Path(expand_tree(p.output,
                                        self.layout.target_dir)).name
        return ''

    # ── flags ─────────────────────────────────────────────────
    def _get_flags(self, mode: str) -> tuple[str, str]:
        """``(fflags, cxxflags)`` — declared policy, or the baseline."""
        declared = self.layout.mode_flags.get(mode)
        if declared:
            return (declared[0], declared[1])
        return DEFAULT_MODE_FLAGS.get(mode, DEFAULT_MODE_FLAGS['release'])

    # ── the tree ──────────────────────────────────────────────
    def _setup_build_dir(self, build_dir: Path,
                         cpp_candidates_dir: Path | None = None) -> None:
        """Create the build tree and make the candidate sources reachable.

        The candidates live outside it, and the generated CMake refers to
        them through ``cpp_root``.  A LINK rather than a copy: the conversion
        writes there continuously, and a copy would go stale mid-run.
        """
        build_dir = Path(build_dir)
        build_dir.mkdir(parents=True, exist_ok=True)
        self._deploy_overlay(build_dir)
        cand = (Path(cpp_candidates_dir) if cpp_candidates_dir is not None
                else Path(self.layout.target_dir) / 'cpp_candidates')
        link = build_dir / 'cpp_candidates'
        if not cand.is_dir():
            return
        if link.is_symlink():
            if link.resolve() == cand.resolve():
                return
            link.unlink()
        elif link.exists():
            shutil.rmtree(link)
        try:
            link.symlink_to(cand.resolve(), target_is_directory=True)
        except OSError:
            # A filesystem without symlinks still builds; it just does not
            # track later conversions.  Not silent: reported.
            print(f'[generic_builder] could not link {link} -> {cand}; the '
                  f'candidate tree will not track the conversion',
                  file=sys.stderr)

    def _deploy_overlay(self, build_dir: Path) -> None:
        """Copy the declared overlay trees into a FRESH build tree.

        Only when they are not already there: the copies are large, and a
        rebuild that re-copied them would discard whatever the conversion
        has since written into the tree.
        """
        import shutil as _sh
        for src_rel, dst_rel in self.layout.overlay:
            src = Path(self.layout.config_dir) / src_rel
            dst = Path(build_dir) / dst_rel
            if dst.exists() or not src.exists():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                _sh.copytree(
                    src, dst,
                    ignore=_sh.ignore_patterns('.git', '*.git', '.git*'))
            else:
                _sh.copy2(src, dst)

    # ── state ─────────────────────────────────────────────────
    @staticmethod
    def _state_map(f2c_state) -> dict:
        """The state table, UNWRAPPED.

        ``build.py`` passes ``{'stem_status': {...}}``; ``select`` wants the
        inner mapping.  Doing this in one place is what keeps the wrapped and
        unwrapped spellings from becoming two readers of one table.
        """
        if not f2c_state:
            return {}
        if isinstance(f2c_state, dict) and 'stem_status' in f2c_state:
            return dict(f2c_state.get('stem_status') or {})
        return dict(f2c_state)

    # ── generation (the ONE expression of the selection) ──────
    def _generate(self, build_dir: Path, state_map: dict,
                  *, default: str = 'fortran',
                  default_fortran_opt: str = '',
                  default_cpp_opt: str = '') -> tuple[Path, object]:
        """Write the flat CMakeLists for *state_map*; return its path + sel.

        No build.  ``_regenerate_makefiles`` and both build paths call this,
        so the selection is expressed in exactly one place.
        """
        build_dir = Path(build_dir).resolve()
        # The WRITER creates its own directory: `_regenerate_makefiles` is
        # called directly (by reconcile) without going through
        # `_setup_build_dir`, and a writer that assumes its destination
        # exists fails exactly on the path that expresses a selection without
        # building one.
        build_dir.mkdir(parents=True, exist_ok=True)
        raw_fortran = self.layout.load_fortran()
        fortran = (self._with_default_opt_policy(raw_fortran, default_fortran_opt)
                   if default_fortran_opt else raw_fortran)
        # The C++ protocol is DERIVED unless one was declared by hand.
        # Derive from the un-stamped Fortran protocol so an asymmetric
        # `default_fortran_opt` (e.g. NASTRAN's `-O0` Fortran / `-O2` C++)
        # does not pre-stamp `-O0` onto derived C++ commands and turn
        # `_with_default_opt_policy(cpp, default_cpp_opt)` into a no-op.
        cpp = self.layout.load_cpp()
        object_map: dict[str, str] = {}
        derived_cpp = not cpp.compilation
        if derived_cpp:
            mapping = self._derive_cpp_mapping(build_dir, raw_fortran)
            cpp = mapping.protocol
            object_map = mapping.object_map
        if default_cpp_opt:
            cpp = self._with_default_opt_policy(cpp, default_cpp_opt)
            if derived_cpp and default_cpp_opt != '-O0':
                unflagged_stems = {
                    e.stem for e in raw_fortran.compilation
                    if not _extract_opt_flag(e.command_line())
                }
                leaked = [
                    e.stem for e in cpp.compilation
                    if (e.language or '') == 'cpp'
                    and e.stem in unflagged_stems
                    and _extract_opt_flag(e.command_line()) in ('', '-O0')
                ]
                if leaked:
                    raise ProtocolError(
                        f'derived C++ units leaked unoptimized/-O0 flags '
                        f'despite default_cpp_opt={default_cpp_opt!r}: '
                        f'{", ".join(leaked[:5])}')
        # OpenMP is a fact about the SOURCES, so it is expressed once on each
        # whole protocol — before they are merged — rather than per language:
        # a flip's build must carry the flag whichever form a stem is in.
        fortran = self._with_openmp(fortran)
        cpp = self._with_openmp(cpp)
        fortran = self._with_align_policy(fortran)
        cpp = self._with_align_policy(cpp)
        merged = merge_variants(fortran, cpp)
        # The MERGED protocol is what the flat generator replays, and nothing
        # upstream validates it: `fortran.problems()` and `cpp.problems()`
        # are each clean while their union is not, because a unit both sides
        # spell is fine on each side alone and a duplicate object in the
        # merge.  That is how 243 duplicated `.c.o` blocks (a unit already
        # `language 'cpp'` that `to_cpp` carries through) reached the
        # generated build and failed the LINK with `multiple definition`.
        # The protocol states the rule; the flow must obey it, so refuse here
        # rather than generate a build that cannot exist.
        if merged.problems():
            raise ProtocolError(
                'the merged Fortran+C++ protocol is one this build cannot '
                'replay:\n  ' + '\n  '.join(merged.problems()[:10]))
        # The layering is part of the flow's contract with the loop, and the
        # loop is not here to apply it: reconcile the state so a provider
        # whose consumers stay Fortran goes back to TODO, and say which.
        rec = flip.reconcile_state(
            merged, flip._state_for_stems(state_map, flip.variants_of(fortran)),
            default=default)
        for message in rec.messages:
            print(f'WARNING: {message}', file=sys.stderr)
        selection = flip.select(merged, rec.state, default=default)
        # The C++ driver a converted unit's product must link with.  The
        # protocol's recorded link lines name the SOURCE driver — correct for a
        # pure replay, whose members are still Fortran — and a converted
        # member puts the C++ runtime on the line, which only the target
        # driver resolves.  Only the pair table knows that name.
        from dataclasses import replace as _dc_replace
        from scripts_v2.protocol_variant import cpp_driver
        import shlex as _shlex
        proto_out = selection.as_protocol(merged, object_map=object_map)
        known_outputs = {p.output for p in proto_out.products}
        patched_products = []
        changed_products = False
        for p in proto_out.products:
            if not p.command:
                patched_products.append(p)
                continue
            try:
                toks = _shlex.split(p.command)
            except ValueError:
                toks = p.command.split()
            existing_libs = list(p.libs) if p.libs else []
            extra = [
                t for t in toks
                if t in known_outputs and t != p.output and t not in existing_libs
            ]
            if extra:
                patched_products.append(_dc_replace(p, libs=tuple(existing_libs + extra)))
                changed_products = True
            else:
                patched_products.append(p)
        if changed_products:
            proto_out = _dc_replace(proto_out, products=tuple(patched_products))
        flat_cmake(proto_out, tree=build_dir,
                   corpus=(self.layout.corpus_root or None),
                   extra_includes=[self.layout.runtime_include],
                   cxx_driver=cpp_driver(self.layout.driver_pair))
        # Use ``-iquote`` for cpp_candidates so generated module headers whose
        # basename collides with a C/POSIX standard header (e.g. NJOY2016's
        # ``locale.h`` vs ``<locale.h>`` included by ``<clocale>``) only match
        # quoted ``#include "locale.h"`` and never shadow system ``<...>``.
        cmake_path = build_dir / 'CMakeLists.txt'
        if cmake_path.is_file():
            cpp_inc_dir = str((build_dir / 'cpp_candidates').resolve())
            cpp_inc_link = str(build_dir / 'cpp_candidates')
            txt = cmake_path.read_text(encoding='utf-8')
            new_txt = txt
            for d in (cpp_inc_link, cpp_inc_dir):
                new_txt = re.sub(
                    rf'"-I({re.escape(d)}(?:/_abi_i\d+_r\d+)?)"',
                    r'"-iquote" "\1"',
                    new_txt,
                )
            if new_txt != txt:
                cmake_path.write_text(new_txt, encoding='utf-8')
        return cmake_path, selection

    def _regenerate_makefiles(self, build_dir: Path, converted,
                              fflags: str = '', cxxflags: str = '') -> None:
        """Express the selection, WITHOUT building.

        ``reconcile`` calls this when it needs the build tree to reflect a
        new selection but is not ready to compile.  It is the same generation
        the build paths use, minus the build.
        """
        state = (converted if isinstance(converted, dict)
                 else {stem: 'PASS' for stem in (converted or ())})
        self._generate(build_dir, state,
                       default_fortran_opt=_extract_opt_flag(fflags),
                       default_cpp_opt=_extract_opt_flag(cxxflags))

    # ── building ──────────────────────────────────────────────
    def _discard_build_dir(self, build_dir: Path) -> None:
        """Remove the CMake build directory before re-GENERATING into it.

        Called BEFORE ``_generate``, never inside the build: ``_generate``
        makes the generated CMakeLists AND the response files flat_cmake
        writes into ``<tree>/build/CMakeFiles/`` — files the recorded link
        commands read (``ar qc lib.a @.../lapack.rsp``).  Cleaning the build
        directory AFTER generating deletes those response files, and the
        archive then fails with ``ar: @.../lapack.rsp: No such file or
        directory``.  Measured on Reference-LAPACK, whose ``liblapack.a`` is
        the one product large enough to archive through a response file.
        """
        bdir = Path(build_dir).resolve() / 'build'
        if bdir.exists():
            shutil.rmtree(bdir)

    def _cmake_build(self, build_dir: Path, jobs: int) -> BuildResult:
        build_dir = Path(build_dir).resolve()
        bdir = build_dir / 'build'
        argv = ['cmake', '-S', str(build_dir), '-B', str(bdir),
                '-G', self.layout.cmake_generator]
        cfg = subprocess.run(argv, capture_output=True, text=True,
                             timeout=1800)
        if cfg.returncode != 0:
            return BuildResult(False, f'CONFIGURE_FAIL:\n{cfg.stdout}\n'
                                      f'{cfg.stderr}')
        n = max(1, int(jobs or 1))
        built = subprocess.run(['cmake', '--build', str(bdir), '--parallel',
                                str(n)], capture_output=True, text=True,
                               timeout=7200)
        out = f'{built.stdout}\n{built.stderr}'
        if built.returncode != 0:
            return BuildResult(False, f'BUILD_FAIL:\n{out}')
        return BuildResult(True, out)

    def _build_fort(self, build_dir: Path, jobs: int, fflags: str,
                    clean: bool = False, extra_fflags: str = '') -> tuple:
        """The pure-Fortran state: every stem compiled from its source."""
        self._setup_build_dir(build_dir)
        if clean:
            self._discard_build_dir(build_dir)
        f_opt = _extract_opt_flag(f'{fflags} {extra_fflags}')
        self._generate(build_dir, {}, default='fortran',
                       default_fortran_opt=f_opt)
        r = self._cmake_build(build_dir, jobs)
        return r.ok, r.output

    def _build_mixed(self, build_dir: Path, f2c_state, jobs: int,
                     fflags: str, cxxflags: str, clean: bool = False,
                     incremental: bool = False,
                     cpp_candidates_dir: Path | None = None,
                     prev_converted=None) -> tuple:
        """The state's own state: each stem from whichever form it says.

        *incremental* keeps the existing build directory so unchanged objects
        are reused — the difference between a one-file experiment and a full
        rebuild.  *clean* overrides it.
        """
        build_dir = Path(build_dir)
        self._setup_build_dir(build_dir, cpp_candidates_dir)
        if clean and not incremental:
            self._discard_build_dir(build_dir)
        state_map = self._state_map(f2c_state)
        self._generate(build_dir, state_map,
                       default_fortran_opt=_extract_opt_flag(fflags),
                       default_cpp_opt=_extract_opt_flag(cxxflags))
        _warn_on_unmatched_state(state_map, self.layout)
        r = self._cmake_build(build_dir, jobs)
        if r.ok and prev_converted is not None and not clean:
            self._clear_stranded_objects(build_dir, state_map,
                                         prev_converted)
        return r.ok, r.output

    # ── stranded objects ──────────────────────────────────────
    def _protocol_object_index(
        self,
        build_dir: Path,
    ) -> tuple[dict[str, list[Path]], dict[str, list[Path]], dict] | None:
        """Return ``(f_objs_by_stem, c_objs_by_stem, by_stem)`` from protocol, or None."""
        try:
            fortran = self.layout.load_fortran()
        except ProtocolError:
            return None
        cpp = self._derive_cpp(build_dir, fortran)
        by_stem = flip.variants_of(fortran)

        def _index_entries(entries) -> dict[str, list[Path]]:
            by: dict[str, list[Path]] = {}
            for entry in entries:
                out = Path(expand_tree(entry.output, build_dir))
                if not out.is_absolute():
                    out = Path(expand_tree(entry.directory, build_dir)) / out
                by.setdefault(entry.stem, []).append(out)
            return by

        return _index_entries(fortran.compilation), _index_entries(cpp.compilation), by_stem

    def _protocol_objects_for_stem(
        self,
        build_dir: Path,
        stem: str,
        *,
        converted: bool,
        index: tuple[dict[str, list[Path]], dict[str, list[Path]], dict] | None = None,
    ) -> tuple[list[Path] | None, bool]:
        """Resolve exact object path(s) for *stem* and whether basename rglob is safe."""
        idx = index if index is not None else self._protocol_object_index(build_dir)
        if idx is None:
            return None, True
        f_by_stem, c_by_stem, by_stem = idx
        base = flip._comps(Path(stem).name)[-1].lower()
        same_base_count = sum(1 for k in by_stem if flip._comps(k)[-1].lower() == base)
        allow_rglob = same_base_count <= 1
        matched = flip._state_for_stems({stem: flip.CONVERTED_STATES[0]}, by_stem)
        if not matched:
            return None, allow_rglob
        src_map = c_by_stem if converted else f_by_stem
        paths: list[Path] = []
        seen: set[Path] = set()
        for m_stem in matched:
            for obj in src_map.get(m_stem, ()):
                if obj not in seen:
                    seen.add(obj)
                    paths.append(obj)
        return (paths or None), allow_rglob

    def _clear_stranded_objects(self, build_dir: Path, state_map: dict,
                                prev_converted) -> None:
        """Remove the objects of stems that changed which side they build on.

        Both directions strand something: a stem leaving the converted set
        strands its ``.cpp.o``, and one entering it strands its Fortran
        object.  Only stems that CHANGED are touched, so an unchanged tree
        costs nothing and keeps its incremental reuse.
        """
        build_dir = Path(build_dir)
        prev = (prev_converted
                if isinstance(prev_converted, (set, frozenset))
                else set(prev_converted or ()))
        now = {s for s, v in (state_map or {}).items()
               if v in flip.CONVERTED_STATES}
        proto_idx = self._protocol_object_index(build_dir)
        for stem in sorted(prev ^ now):
            exact_objs, allow_rglob = self._protocol_objects_for_stem(
                build_dir, stem, converted=(stem in prev), index=proto_idx,
            )
            if exact_objs is not None:
                targets = exact_objs
            elif allow_rglob:
                stale = (_stem_object_names(stem) if stem in prev
                         else _fortran_objects(stem))
                targets = [obj for name in stale for obj in build_dir.rglob(name)]
            else:
                targets = []
            for obj in targets:
                try:
                    obj.unlink()
                except OSError:
                    pass

    def _forget_build(self, build_dir: Path) -> None:
        """Discard what this build DERIVED, keeping what the corpus ships.

        The origin tree is an AUTHORITY and a build directory at once: it
        holds the corpus's own resources (nothing can regenerate them) and
        the objects, the CMake build dir and the products a build made (which
        it can).  Rebuilding must remove the second and must not touch the
        first — and "which is which" is a property of this layout, so it is
        answered here rather than guessed by a caller.

        The CMake build directory is named by the layout: `_build/` for
        MYSTRAN, `<tree>/build` for an out-of-source CMake corpus.  Both are
        found by looking, not assumed, so a corpus that names it something
        else is served by the same rule as long as it passes `-B`.
        """
        build_dir = Path(build_dir)
        for name in ('_build', 'build', 'CMakeFiles', 'bin'):
            victim = build_dir / name
            if victim.is_dir() or victim.is_symlink():
                if victim.is_symlink():
                    victim.unlink()
                else:
                    shutil.rmtree(victim, ignore_errors=True)
        # A make corpus puts its objects BESIDE its sources, so the objects
        # are removed by pattern rather than by directory.
        for obj in build_dir.rglob('*.o'):
            try:
                obj.unlink()
            except OSError:
                pass

    # ── the guard's question ──────────────────────────────────
    def _stem_compiled_as_cpp(self, build_dir: Path, stem: str,
                              cpp_candidates=None) -> bool:
        """Did THIS tree build *stem* from its ``.cpp``?

        Answered by LOOKING, not by reasoning about what should have
        happened: a build system's object naming is its own, and a derivation
        that disagrees with it would answer "verified" for a stem that never
        compiled.  Both object spellings in use are accepted, so the answer
        does not depend on which rule a corpus declared.

        FRESHNESS is part of the question, and leaving it out is not a
        simplification but a false clean: an object from an earlier batch
        sits in the tree with the right name and was built from the previous
        `.cpp`, so "an object exists" answers yes for a stem this build never
        compiled.  When *cpp_candidates* is given, the object must be at
        least as new as the candidate it should have come from.
        """
        build_dir = Path(build_dir)
        if not build_dir.is_dir():
            return False
        proto_objs, allow_rglob = self._protocol_objects_for_stem(
            build_dir, stem, converted=True,
        )
        objs = [p for p in proto_objs if p.is_file()] if proto_objs is not None else []
        if not objs and allow_rglob:
            objs = [p for name in _stem_object_names(stem)
                    for p in build_dir.rglob(name)]
        if not objs:
            return False
        if cpp_candidates is None:
            return True
        src = Path(cpp_candidates) / Path(stem).parent / f'{Path(stem).stem}.cpp'
        if not src.is_file():
            return True
        return max(o.stat().st_mtime for o in objs) >= src.stat().st_mtime

    def _derive_cpp_mapping(self, build_dir: Path, fortran: Protocol):
        """Derive the C++ protocol mapping (including Fortran->C++ object_map)."""
        from scripts_v2.protocol_variant import to_cpp
        return to_cpp(fortran, self.layout.driver_pair,
                      self.layout.deployment(build_dir))

    def _derive_cpp(self, build_dir: Path, fortran: Protocol) -> Protocol:
        """The C++ protocol of the same build, through the declared pair."""
        return self._derive_cpp_mapping(build_dir, fortran).protocol

    # ── OpenMP: a source fact turns the flag on, on BOTH sides ──
    def _with_openmp(self, protocol: Protocol) -> Protocol:
        """*protocol* with the OpenMP switch on every command it runs.

        Applied to a WHOLE protocol — compiles AND link lines, both sides —
        rather than to the converted commands alone, because the flag is not
        a property of a language but of the build:

        * a COMPILE command only sees the pragmas if it carries the flag,
          and a LINK command only resolves them if it does — OpenMP's runtime
          is ``libgomp``, which the switch is what puts on the link line
          (``undefined reference to omp_get_thread_num_`` otherwise);
        * the reference (pure-Fortran) build must carry it too, or the golden
          is captured from a serial program and every parallel run differs
          from it by thread scheduling alone.

        Only a command whose driver is a COMPILER or LINKER is touched: an
        archive line is driven by ``ar``, which has no such option, and the
        spelling comes from the driver table rather than from a literal here.
        A flag already present is not added twice — a corpus that carried
        ``-fopenmp`` itself asked for the same thing once.
        """
        if not self.layout.openmp:
            return protocol
        from scripts_v2.protocol_variant import (cpp_driver, driver_family,
                                                 openmp_flags_for)
        src_flag, tgt_flag = openmp_flags_for(self.layout.driver_pair)
        #: Which switch a command gets is decided by the driver that runs it:
        #: the recorded Fortran commands keep the SOURCE compiler's, and the
        #: derived C++ commands (and every link a converted unit takes part
        #: in) get the TARGET's.  A pair whose two sides spell it differently
        #: (``gfortran->icpc``) reaches the right one each.
        cpp_cmd_driver = cpp_driver(self.layout.driver_pair)

        def family(name: str) -> str:
            """The driver TABLE a recorded command's token belongs to.

            The recorded spelling is a full path with a target triple
            (``x86_64-linux-gnu-gfortran-15``), which no table is keyed on.
            Tried first as written — a versioned or prefixed spelling the
            table already handles — then as each ``-``-separated component,
            which is what finds the family inside a triple.  Empty means no
            table recognises it, and such a token is not a driver.
            """
            base = Path(name).name
            try:
                return driver_family(base)['name']
            except ProtocolError:
                pass
            for part in base.split('-'):
                try:
                    return driver_family(part)['name']
                except ProtocolError:
                    continue
            return ''

        #: The families that take an OpenMP switch.  `ar`, `ranlib`, `cmake`
        #: and the shell's `:` are deliberately absent: an archive line is
        #: not compiled, and `-fopenmp` there is an argument it cannot take.
        _TOOLCHAINS = ('gfortran', 'ifort', 'g++', 'clang++', 'icpc', 'gcc',
                       'c++')

        def driver_token(command: str) -> Optional[Tuple[int, str]]:
            """``(index, token)`` of the command's COMPILER/LINKER operand.

            Not argv[0]: a recorded link line is a SHELL line — CMake writes
            it as ``: && /path/gfortran -Wl,... -o out @objs`` and a make
            build writes ``cd dir && gfortran ...`` — so the driver sits
            after the line's own bookkeeping.  The FIRST token belonging to a
            known toolchain is the one that runs, and the one whose spelling
            the flag must follow.
            """
            try:
                argv = shlex.split(command)
            except ValueError:
                return None
            for i, tok in enumerate(argv):
                if family(tok) in _TOOLCHAINS:
                    return i, tok
            return None

        def add(command: str, flag: str) -> str:
            """*command* with *flag* spliced in beside its driver.

            SPLICED TEXTUALLY, never re-joined from the token list: the line
            may contain shell operators (``&&``, ``;``) and quoted operands,
            and ``shlex.join`` would re-quote ``&&`` into a literal argument,
            silently turning a shell line into one that runs nothing.  The
            insertion point is the driver token's own text, so every other
            byte of the command survives as recorded.
            """
            if not command:
                return command
            if re.search(rf'(^|\s){re.escape(flag)}(\s|$)', command):
                return command          # already asked for; once is enough
            found = driver_token(command)
            if found is None:
                return command
            _, token = found
            match = re.search(rf'(?<![\'"]){re.escape(token)}(?![\'"])',
                              command)
            if match is None:
                return command
            return f'{command[:match.end()]} {flag}{command[match.end():]}'

        def add_to_arguments(args: Tuple[str, ...],
                             flag: str) -> Tuple[str, ...]:
            """The same splice for a unit that spells its line as a VECTOR."""
            if not args or flag in args:
                return args
            for i, tok in enumerate(args):
                if family(tok) in _TOOLCHAINS:
                    return (*args[:i + 1], flag, *args[i + 1:])
            return args

        compilation = []
        for entry in protocol.compilation:
            found = driver_token(entry.command_line())
            if found is None:
                compilation.append(entry)
                continue
            flag = (tgt_flag if family(found[1]) == cpp_cmd_driver
                    else src_flag)
            if entry.command:
                compilation.append(replace(entry,
                                           command=add(entry.command, flag)))
            else:
                compilation.append(replace(
                    entry, arguments=add_to_arguments(entry.arguments, flag)))

        products = []
        for prod in protocol.products:
            if driver_token(prod.command) is None:
                products.append(prod)
                continue
            # A converted member means the link needs the C++ driver's
            # runtime, so that is the switch its line gets; a pure-Fortran
            # product keeps the source compiler's.
            uses_cpp = any(self._stem_is_cpp(protocol, m)
                           for m in (prod.stems or ()))
            products.append(replace(prod,
                                    command=add(prod.command,
                                                tgt_flag if uses_cpp
                                                else src_flag)))

        return replace(protocol, compilation=compilation, products=products)

    def _with_align_policy(self, protocol: Protocol) -> Protocol:
        """Apply ``-falign-functions=...`` policy flags to pure-Fortran compiles too.

        Only alignment flags are mirrored onto the reference build; C++-only
        flags such as ``-DF2C_NO_BLAS`` remain scoped to converted C++ units.
        """
        align_flags = [
            f for f in (self.layout.policy_flags or ())
            if str(f).startswith('-falign-functions=')
        ]
        if not align_flags:
            return protocol
        from scripts_v2.protocol_variant import driver_family

        _TOOLCHAINS = ('gfortran', 'ifort', 'g++', 'clang++', 'icpc', 'gcc',
                       'c++')

        def family(name: str) -> str:
            base = Path(name).name
            try:
                return driver_family(base)['name']
            except ProtocolError:
                pass
            for part in base.split('-'):
                try:
                    return driver_family(part)['name']
                except ProtocolError:
                    continue
            return ''

        def driver_token(command: str) -> Optional[Tuple[int, str]]:
            try:
                argv = shlex.split(command)
            except ValueError:
                return None
            for i, tok in enumerate(argv):
                if family(tok) in _TOOLCHAINS:
                    return i, tok
            return None

        def add(command: str, flag: str) -> str:
            if not command or re.search(rf'(^|\s){re.escape(flag)}(\s|$)', command):
                return command
            found = driver_token(command)
            if found is None:
                return command
            _, token = found
            match = re.search(rf'(?<![\'"]){re.escape(token)}(?![\'"])', command)
            if match is None:
                return command
            return f'{command[:match.end()]} {flag}{command[match.end():]}'

        def add_to_arguments(args: Tuple[str, ...], flag: str) -> Tuple[str, ...]:
            if not args or flag in args:
                return args
            for i, tok in enumerate(args):
                if family(tok) in _TOOLCHAINS:
                    return (*args[:i + 1], flag, *args[i + 1:])
            return args

        compilation = []
        for entry in protocol.compilation:
            cur_cmd = entry.command
            cur_args = entry.arguments
            if driver_token(entry.command_line()) is not None:
                for flag in align_flags:
                    if cur_cmd:
                        cur_cmd = add(cur_cmd, flag)
                    else:
                        cur_args = add_to_arguments(cur_args, flag)
            compilation.append(replace(entry, command=cur_cmd, arguments=cur_args))
        return replace(protocol, compilation=compilation)

    def _with_default_opt_policy(self, protocol: Protocol, opt_flag: str) -> Protocol:
        """Inject *opt_flag* (e.g. ``-O2``) only on compile units that omit ``-O*``.

        Respects any unit whose recorded command already specifies an explicit
        ``-O0``/``-O1``/``-O2``/``-O3``/``-Os``/``-Og``/``-Ofast`` level.  Prevents
        protocols captured without an optimization flag (e.g. ``gfortran -g -w``)
        from silently building unoptimized ``-O0`` release binaries.
        """
        if not opt_flag:
            return protocol
        from scripts_v2.protocol_variant import driver_family

        _TOOLCHAINS = ('gfortran', 'ifort', 'g++', 'clang++', 'icpc', 'gcc',
                       'c++')

        def family(name: str) -> str:
            base = Path(name).name
            try:
                return driver_family(base)['name']
            except ProtocolError:
                pass
            for part in base.split('-'):
                try:
                    return driver_family(part)['name']
                except ProtocolError:
                    continue
            return ''

        def driver_token(command: str) -> Optional[Tuple[int, str]]:
            try:
                argv = shlex.split(command)
            except ValueError:
                return None
            for i, tok in enumerate(argv):
                if family(tok) in _TOOLCHAINS:
                    return i, tok
            return None

        def add_opt(command: str, flag: str) -> str:
            if not command or _OPT_FLAG_RE.search(command):
                return command
            found = driver_token(command)
            if found is None:
                return command
            _, token = found
            match = re.search(rf'(?<![\'"]){re.escape(token)}(?![\'"])', command)
            if match is None:
                return command
            return f'{command[:match.end()]} {flag}{command[match.end():]}'

        def add_opt_args(args: Tuple[str, ...], flag: str) -> Tuple[str, ...]:
            if not args or any(_OPT_FLAG_RE.fullmatch(a) for a in args):
                return args
            for i, tok in enumerate(args):
                if family(tok) in _TOOLCHAINS:
                    return (*args[:i + 1], flag, *args[i + 1:])
            return args

        compilation = []
        for entry in protocol.compilation:
            cur_cmd = entry.command
            cur_args = entry.arguments
            if driver_token(entry.command_line()) is not None:
                if cur_cmd:
                    cur_cmd = add_opt(cur_cmd, opt_flag)
                else:
                    cur_args = add_opt_args(cur_args, opt_flag)
            compilation.append(replace(entry, command=cur_cmd, arguments=cur_args))
        return replace(protocol, compilation=compilation)

    @staticmethod
    def _stem_is_cpp(protocol: Protocol, stem: str) -> bool:
        """Does this product's member *stem* build as C++ in this protocol?"""
        return any(e.stem == stem and (e.language or '') == 'cpp'
                   for e in protocol.compilation)

    # ── diagnostics ───────────────────────────────────────────
    def describe(self) -> dict:
        """What this builder will do, as data — for logs and for guards."""
        fortran = self.layout.load_fortran()
        cpp = self.layout.load_cpp()
        # The protocol a BUILD is generated from is the MERGE of the two
        # sides, so its problems are the ones that matter and the ones
        # neither side reports: a unit both sides spell is clean on each
        # alone and a duplicate object in the union.  Derived exactly as
        # `_generate` derives it, so this cannot describe a different
        # protocol from the one a build would replay.
        merged = merge_variants(
            fortran, cpp if cpp.compilation
            else self._derive_cpp(self.layout.target_dir, fortran))
        return {
            'target_dir': str(self.layout.target_dir),
            'binary_name': self.BINARY_NAME,
            'driver_pair': self.layout.driver_pair,
            'fortran_stems': sum(
                1 for e in fortran.compilation
                if (e.language or 'fortran') == 'fortran'),
            'cpp_stems': sum(1 for e in cpp.compilation
                             if e.language == 'cpp'),
            'products': len(fortran.products),
            'object_rule': self.layout.object_rule,
            'protocol_problems': (fortran.problems() + cpp.problems()
                                  + merged.problems()),
        }


def _capture_tree(cfg: dict):
    """The tree this config's protocol paths were RECORDED in.

    Delegated to the front end's own derivation rather than recomputed here:
    two derivations of "which tree is this" would be two answers, which is
    the defect the capture tree exists to close.  Returns ``None`` when the
    config names no protocol or the derivation is unavailable, so the caller
    falls back to the single-tree behaviour.
    """
    try:
        from scripts_v2.build_plan import protocol_tree
        return protocol_tree(cfg)
    except Exception:
        return None


def main(argv: list[str] | None = None) -> int:
    """Build one state from the command line.

    A corpus is described by DATA now, so "build this corpus in this state"
    is not a script each corpus ships — it is this entry point plus that
    corpus's config.  Callers that used to exec a per-corpus build script
    (a reproducible-build tool, an attribution check) call this instead, with
    the same arguments.
    """
    ap = argparse.ArgumentParser(
        description='Build one state of a corpus from its private protocol.')
    ap.add_argument('-b', '--build-dir', type=Path, required=True,
                    help='the tree to build in (the state it WILL hold)')
    ap.add_argument('--config', type=Path, required=True,
                    help="the corpus's f2c_<name>.json")
    ap.add_argument('--mode', default='release')
    ap.add_argument('-j', '--jobs', type=int, default=0)
    ap.add_argument('--clean', action='store_true')
    ap.add_argument('--f2c-state', type=Path, default=None,
                    help='a state table; absent builds the pure-Fortran state')
    ap.add_argument('--project-root', type=Path, default=None,
                    help="the corpus's source root (overrides the config)")
    ap.add_argument('--cpp-candidates', type=Path, default=None)
    ap.add_argument('--extra-fflags', default='')
    ap.add_argument('--extra-cxx-flags', default='')
    args = ap.parse_args(argv)

    import json
    cfg = json.loads(args.config.read_text(encoding='utf-8'))
    cfg['_config_dir'] = str(args.config.resolve().parent)
    if args.project_root is not None:
        cfg['corpus_root'] = str(args.project_root)
    if args.cpp_candidates is not None:
        cfg['cpp_root'] = str(args.cpp_candidates)
    # Relative config paths resolve against the config's own dir (the repo
    # root) — this offline CLI bypasses `config.load_config`, so it resolves
    # them itself.  `runtime_include` defaults to the repo's src/, `tree_root`
    # to the build dir; both must be absolute before a build is generated.
    _cfg_dir = args.config.resolve().parent
    _ri = cfg.get('runtime_include') or 'src/alforce'
    if not Path(_ri).is_absolute():
        _ri = str(_cfg_dir / _ri)
    _tr = cfg.get('tree_root')
    if _tr and not Path(_tr).is_absolute():
        cfg['tree_root'] = str(_cfg_dir / _tr)
    # `corpus_root` resolves the same way and for the same reason: the
    # generated build writes a `${CORPUS}` path into a dependency, and a
    # relative spelling there resolves against the BUILD directory, not the
    # config's — the corpus's own sources would be looked for inside the
    # tree that only produces them.  Read through the front end's resolver so
    # there is one answer to what `${CORPUS}` means.
    from scripts_v2.build_plan import corpus_root as _corpus_root
    _cr = _corpus_root(cfg)
    if _cr is not None:
        cfg['corpus_root'] = str(_cr)

    layout = CorpusLayout(
        target_dir=args.build_dir,
        config_dir=_cfg_dir,
        protocol_fortran=cfg.get('protocol', 'protocol_fortran.json'),
        protocol_cpp=None,
        cpp_root=cfg.get('cpp_root', f'{TREE}/cpp_candidates'),
        runtime_include=_ri,
        corpus_root=cfg.get('corpus_root', ''),
        # The tree the PROTOCOL's paths were recorded in — read through the
        # same function the front end uses, so this offline entry point
        # places a source in the tree the converter wrote it in.  Omitting
        # it leaves the legacy `[tree] + [corpus_root]` behaviour, which
        # mis-places a corpus whose sources sit under an overlay
        # (`origin_release/src_overlay/...`, MYSTRAN) — the same defect
        # `convert_project` and the EDD flow no longer have.  This CLI is
        # reachable (`rebuild_from_archive.py`, `timebench_mystran.py`),
        # so the gap is live, not dead code.
        capture_tree=(_capture_tree(cfg) if cfg.get('protocol') else None),
        driver_pair=cfg.get('driver_pair', 'gfortran->g++'),
        mode_flags={args.mode: _split_pair(args, cfg, args.mode)},
        policy_flags=tuple(cfg.get('policy_flags', ())),
        extra_includes=tuple(cfg.get('extra_includes', ())),
        object_rule=cfg.get('object_rule', 'source_name'),
        binary_name=cfg.get('binary_name', ''),
        overlay=tuple(tuple(x) for x in cfg.get('overlay', ())),
    )
    builder = GenericBuilder(layout)
    jobs = args.jobs or (os.cpu_count() or 4)
    fflags, cxxflags = layout.mode_flags[args.mode]

    if args.f2c_state is None:
        ok, out = builder._build_fort(args.build_dir, jobs, fflags,
                                      clean=args.clean,
                                      extra_fflags=args.extra_fflags)
    else:
        state = json.loads(args.f2c_state.read_text(encoding='utf-8'))
        ok, out = builder._build_mixed(
            args.build_dir, state, jobs, fflags, cxxflags,
            clean=args.clean, incremental=False,
            cpp_candidates_dir=args.cpp_candidates)
    if out:
        print(out)
    if not ok:
        print('BUILD_FAILED', file=sys.stderr)
        return 1
    return 0


def _split_pair(args: 'argparse.Namespace', cfg: dict,
                mode: str) -> tuple[str, str]:
    """``(fflags, cxxflags)`` for *mode*, as this corpus spells them.

    Each is ONE string (``'-O2 -fno-automatic'``), which is how the per-corpus
    build scripts received them and how a shell already splits them: the
    builder hands them to CMake or to a wrapper that does.  Returning a tuple
    per flag was a mistake worth recording — the contract says ``str``, and a
    tuple reached the compiler as a sequence of characters.
    """
    declared = (cfg.get('mode_flags') or {}).get(mode)
    if declared:
        return str(declared[0]), str(declared[1])
    fallback = DEFAULT_MODE_FLAGS.get(mode, DEFAULT_MODE_FLAGS['release'])
    return (args.extra_fflags or fallback[0],
            args.extra_cxx_flags or fallback[1])


if __name__ == '__main__':  # pragma: no cover
    raise SystemExit(main())
