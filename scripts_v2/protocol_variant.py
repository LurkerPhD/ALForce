"""Derive the pure-C++ protocol from the pure-Fortran one.

**Where this sits.**  The onboard skill reads a corpus's own build and
reports what that build does: its units, their commands, its link products.
That answer is a pure-Fortran protocol, and it is a *fact about the corpus*
— which is why a skill that generalizes over corpora can produce it and
nothing else.

The C++ half is not a fact about the corpus.  It is the same build with a
different driver, and it exists because the EDD loop flips individual stems
between their two forms and then rebuilds: the intermediate state is
neither pure Fortran nor pure C++, and a build for it needs both commands
for every stem it might have flipped.  So the flow derives the C++ side,
deterministically, from the Fortran one.

    纯 Fortran 协议 + 部署事实  --(映射表)-->  纯 C++ 协议
    纯 Fortran 协议 + 纯 C++ 协议 + 状态表  --(扁平 CMake)-->  一份构建

**Why the mapping is a TABLE.**  A driver's option grammar is fixed and
documented, so it is enumerable — and enumerable is exactly why it belongs
in `scripts_v2/data/driver_map/<from>-<to>.json` rather than in an if-chain.
Several mappings are legitimate at once (`gfortran->g++`,
`gfortran->clang++`, eventually `ifort->g++`), so the PAIR is the key and a
second pair is a second FILE.  Hard-coded, one pair would be one compiler's
habit wearing a general name, and every other pair would be silently
mis-parsed.

**The two kinds of fact, kept apart.**  Conflating them is what makes a
mapping right in one corpus and wrong in another:

* **Grammar** — which of the corpus's flags the target driver accepts, and
  what the generated code needs (`-std=c++17`, the `F2C_*` macros, the
  runtime include).  This is the table's, because it depends only on the
  driver pair.
* **Deployment** — which tree, where converted sources live, which runtime
  to include, what strategy flags the corpus sets.  This is
  :class:`Deployment`'s, because the protocol cannot carry it and no table
  can invent it.

**The object path is the build system's, not ours.**  The corpora name
objects more than one way, so the naming is a declared rule the table names
(`object_rule`) and this module APPLIES — never a computed convention
dressed up as a fact.
"""

from __future__ import annotations

import json
import os
import shlex
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path, PurePosixPath

from alcorpora.private_protocol import (TREE, CompileEntry, Protocol,
                                  ProtocolError, canonical_stem, expand_tree)

__all__ = ['OBJECT_RULES', 'Deployment', 'Mapping', 'available_maps',
           'to_cpp', 'merge_variants', 'object_path_for', 'converted_source_for',
           'cpp_driver']


#: The declared object-naming rules.  Not a alforce convention: the corpora
#: genuinely differ, and this names the shapes actually in use rather than
#: inventing one.
OBJECT_RULES = {
    # CMake's rule, and the one a mixed build has: the object keeps the
    # source's own filename, so the two forms do not collide
    # (`isamax.f.o` vs `isamax.cpp.o`) and flipping a stem neither deletes
    # nor clobbers the other side's object.
    'source_name': '{source_name}.o',
    # A hand-written make's rule: one extensionless object per stem
    # (`isamax.o`); safe only where a stem is compiled by one language per
    # build.
    'stem': '{stem}.o',
}

_MAP_DIR = Path(__file__).resolve().parent / 'data' / 'driver_map'
_DRIVER_DIR = _MAP_DIR / 'drivers'
_PAIR_DIR = _MAP_DIR / 'pairs'

_CACHE: dict[str, dict] = {}


def _drivers() -> dict[str, dict]:
    """Every declared driver, by name AND by alias."""
    if 'drivers' not in _CACHE:
        out: dict[str, dict] = {}
        for path in sorted(_DRIVER_DIR.glob('*.json')):
            d = json.loads(path.read_text(encoding='utf-8'))
            if not d.get('name'):
                raise ProtocolError(f'{path.name}: driver table has no name')
            for key in (d['name'], *d.get('aliases', ())):
                out[key] = d
        if not out:
            raise ProtocolError(f'no driver tables under {_DRIVER_DIR}')
        _CACHE['drivers'] = out
    return _CACHE['drivers']


def driver_family(driver: str) -> dict:
    """The declared table for *driver*, by name or by alias.

    By basename, so ``/usr/bin/gfortran-13`` and ``gfortran`` reach the same
    table.  An unknown driver REFUSES rather than falling back: a driver
    nobody has described is one whose flag vocabulary nobody knows, and
    guessing one silently mis-classifies every flag it carries.
    """
    name = Path(driver).name
    table = _drivers().get(name)
    if table is not None:
        return table
    # A versioned or prefixed spelling (`gfortran-13`, `icpc-2021`): longest
    # declared name that the basename starts with wins.
    hits = [(n, t) for n, t in _drivers().items() if name.startswith(n)]
    if hits:
        return max(hits, key=lambda kv: len(kv[0]))[1]
    raise ProtocolError(
        f'no driver table for {driver!r}; known: '
        f'{", ".join(sorted(set(_drivers())))}')


def available_maps() -> list[str]:
    """Every driver pair there is a table for, as ``'<from>-><to>'``.

    Read from the directory rather than listed here: a pair a table exists
    for is a pair that works, and a pair listed here with no table behind it
    would be a name that fails at the one moment it is reached.  With N
    source drivers and M targets that is N*M FILES, not N*M branches — which
    is why ``ifort->icpc`` costs nothing but one more list.
    """
    out = []
    for path in sorted(_PAIR_DIR.glob('*.json')):
        d = json.loads(path.read_text(encoding='utf-8'))
        out.append(f"{d['from']}->{d['to']}")
    return out


def cpp_driver(pair: str) -> str:
    """The TARGET driver's name for *pair* — what a converted unit runs.

    Public because it is the one part of the pair table a CONSUMER outside
    this module needs by itself: the flat generator links a converted product
    with the target driver (the recorded link line names the SOURCE one, and
    the C++ runtime it must resolve against is on the target's line).  Reading
    it here keeps the pair files the single source of the name.
    """
    return _pair(pair)['driver']


def _pair(pair: str) -> dict:
    """The combined table for *pair*.

    The two halves come from DIFFERENT places, and that is the design:

    * ``keep`` is the TARGET driver's — whether a flag survives the flip
      depends on whether the compiler receiving it understands it, whatever
      the source was;
    * ``drop`` is the SOURCE driver's — which flags belong to the Fortran
      side is a property of that Fortran compiler.

    Reading both off the pair would make N*M mappings N*M hand-written
    lists; splitting them makes a new pair one small file.
    """
    if pair in _CACHE:
        return _CACHE[pair]
    src_name, _, tgt_name = pair.partition('->')
    if not src_name or not tgt_name:
        raise ProtocolError(
            f'a driver pair is spelled "<from>-><to>", not {pair!r}; '
            f'known: {", ".join(available_maps())}')
    pfile = _PAIR_DIR / f'{src_name}-{tgt_name}.json'
    if not pfile.is_file():
        raise ProtocolError(
            f'no driver mapping for {pair!r}; known: '
            f'{", ".join(available_maps())}')
    pdoc = json.loads(pfile.read_text(encoding='utf-8'))
    src = driver_family(src_name)
    tgt = driver_family(tgt_name)
    table = {
        'from': src_name, 'to': tgt_name,
        'keep': list(tgt['keep']),
        'drop': list(src['drop']),
        'structural_pair': list(src.get('structural_pair') or ()),
        'structural_single': list(src.get('structural_single') or ()),
        'value_flags': list(src.get('value_flags') or ()),
        'module_dir': list(src.get('module_dir') or ()),
        'defines': list(src['defines']),
        'cpp_std': tgt['cpp_std'],
        'runtime_flags': list(tgt['runtime_flags']),
        # The TARGET driver's name is what the rewritten command runs.
        'driver': tgt['name'],
        #: The switch each side spells for OpenMP.  Read from BOTH tables
        #: because the two drivers may disagree (gfortran/g++ say
        #: ``-fopenmp``, ifort/icpc say ``-qopenmp``), and a command must
        #: carry the spelling of the driver that will run it.
        'openmp_src': src['openmp_flag'],
        'openmp_tgt': tgt['openmp_flag'],
    }
    # The pair file may override a shared field (a target whose mandatory
    # set differs for one source); it may not invent one.
    for key in ('cpp_std', 'runtime_flags', 'defines'):
        if key in pdoc:
            table[key] = pdoc[key]
    _CACHE[pair] = table
    return table


@dataclass(frozen=True)
class Deployment:
    """The facts the protocol cannot carry, so a caller must state them.

    All paths are absolute or ``${TREE}``-anchored; which tree the
    placeholder means is the caller's, decided by expanding it.
    """

    #: The BUILD tree: products land in it, generated sources are made in it.
    tree: Path
    #: Where converted ``.cpp``/``.h`` live.  Anchored, because it becomes
    #: an ``-I`` path: a bare relative name would be an include directory in
    #: whatever directory the command happened to run in.
    cpp_root: str
    #: The directory CONTAINING ``runtime/`` — the generated
    #: ``#include "runtime/common.h"`` resolves against it.
    runtime_include: str
    #: The corpus's source root, when its sources live outside *tree*.  A
    #: run spans two trees whenever the build generates sources, and each
    #: file must keep its path below ITS OWN root — that is the pipeline's
    #: placement rule, and collapsing the two roots onto one puts files
    #: where nobody looks.
    corpus_root: str = ''
    #: The declared object-naming rule; see :data:`OBJECT_RULES`.
    object_rule: str = 'source_name'
    obj_dir: str = f'{TREE}/obj'
    #: Corpus policy, passed through verbatim.  Never invented here.
    policy_flags: tuple[str, ...] = ()
    #: Source optimization levels whose value does NOT carry to the converted
    #: C++, mapped to the level the corpus is built at instead — same shape as
    #: ``{"-O2": "-O3"}``.  Empty (the default) leaves every level exactly as
    #: the source command spelled it, which is the right answer for a corpus
    #: whose C++ level already matches its old build.  Enumerated rather than
    #: prefix-matched: ``-O0``/``-Os`` are a corpus asking for no optimization
    #: or for size, and promoting those would override a stated intent.
    optimize: dict = field(default_factory=dict)
    #: Extra include dirs the corpus needs (an overlay tree, a build include/).
    extra_includes: tuple[str, ...] = ()
    #: The tree the PROTOCOL's own ``${TREE}`` means — the tree its paths
    #: were RECORDED in, which is not the tree being built into.  MYSTRAN
    #: is the case that separates the two: its protocol was captured from
    #: ``origin_release`` and its sources live under
    #: ``origin_release/src_overlay/...``, while a build happens in
    #: ``curr``.  Empty means "the same as *tree*", the single-tree case.
    capture_tree: str = ''
    #: The protocol the placement roots are derived from.  Empty means the
    #: caller did not say, and placement falls back to *tree*/*corpus_root*
    #: — the pre-capture-tree behaviour, for a fixture with one flat root.
    protocol_path: str = ''
    #: Does this corpus need OpenMP turned ON?
    #:
    #: A SOURCE fact, not a preference: it is True exactly when a unit the
    #: build COMPILES contains an OpenMP sentinelled directive, so the
    #: directive the source stated is actually in force.  Both sides get the
    #: flag — the converted C++ AND the Fortran the reference build compiles —
    #: because enabling it on one side only would compare a parallel build
    #: against a serial one.
    openmp: bool = False

    def __post_init__(self) -> None:
        if self.object_rule not in OBJECT_RULES:
            raise ProtocolError(
                f'unknown object_rule {self.object_rule!r}; known: '
                f'{", ".join(sorted(OBJECT_RULES))}')
        if not self.cpp_root:
            raise ProtocolError('cpp_root is required — a converted source '
                                'has to have somewhere to live')
        if not self.cpp_root.startswith(('/', TREE, '$$')):
            raise ProtocolError(
                f'cpp_root {self.cpp_root!r} must be absolute or '
                f'{TREE}-anchored: it becomes an include directory, and a '
                f'bare relative one means different things to different '
                f'commands')
        if not self.runtime_include:
            raise ProtocolError(
                'runtime_include is required — generated code includes '
                '"runtime/common.h", which resolves against the directory '
                'containing runtime/')

    def placement_roots(self) -> list[str]:
        """The tree roots a converted source is placed below.

        Derived from the PROTOCOL — the authority on which trees exist and
        where they begin — so this mapping measures from the same roots the
        converter wrote the file under.  A caller that declared no protocol
        falls back to *tree*/*corpus_root*, which is the single-root case a
        hand-built fixture is in.

        These are CAPTURE-space roots, deliberately: a path relative to its
        own root is the same relative path in either tree, so the relative
        answer — the only thing used — is unaffected by which tree the roots
        are spelled under, while the sources are only under the roots when
        the two are measured in the SAME space.
        """
        if self.protocol_path and self.capture_tree:
            return list(_protocol_roots(self.protocol_path,
                                        self.capture_tree,
                                        self.corpus_root or None))
        roots = [str(self.tree)]
        if self.corpus_root:
            roots.append(expand_tree(self.corpus_root, self.tree)
                         if self.corpus_root.startswith(TREE)
                         else self.corpus_root)
        return roots


@dataclass
class Mapping:
    """A converted protocol, plus what the flip had to leave behind.

    *dropped* is reported rather than swallowed: a flag silently discarded
    is a build that is subtly not the one the corpus asked for, and the
    caller is the only one who can say whether that matters.
    """

    protocol: Protocol
    dropped: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    object_map: dict[str, str] = field(default_factory=dict)


# ── the mandatory flag set ────────────────────────────────────

def openmp_flags_for(pair: str) -> tuple[str, str]:
    """``(source_side, target_side)`` OpenMP switches for *pair*.

    Both spellings come from the driver tables, so a pair whose two sides
    disagree (``gfortran->icpc``) gets each side's own spelling rather than
    one compiler's habit applied to another compiler's command line.
    """
    table = _pair(pair)
    return table['openmp_src'], table['openmp_tgt']


def cpp_flags_for(fortran_command: str, cfg: Deployment, table: dict,
                  *, cpp_root_override: str = '') -> list[str]:
    """The flags EVERY converted translation unit of this corpus needs.

    Split out from the command rewrite so it can be asserted directly: this
    list is corpus-independent apart from what *cfg* declares.

    ORDER IS LOAD-BEARING — last wins on a compiler command line.  The
    corpus's policy comes first and the mandatory set last, so a corpus
    cannot override what the generated code requires: a stray `-std=c++11`
    in a corpus's flags would otherwise select a standard the runtime does
    not compile under, and the error would land in `common.h`, a file the
    corpus never wrote.
    """
    flags: list[str] = list(cfg.policy_flags)
    flags += [table['cpp_std'], *table['runtime_flags'], *table['defines'],
              # Ours before the corpus's, so `runtime/common.h` and a
              # callee's `<dir>/<stem>.h` resolve against the directories
              # this mapping just named.
              f'-I{cfg.runtime_include}', f'-I{cpp_root_override or cfg.cpp_root}']
    if cfg.openmp:
        # DERIVED, not chosen: a unit the build compiles contains an OpenMP
        # sentinel, so the directive has to be in force for the converted
        # code too.  Appended to the mandatory set (and not to policy) for
        # the same reason `-std=` is: it is what the generated code requires,
        # which a corpus cannot decline.
        flags.append(table['openmp_tgt'])
    # The TARGET's optimization level, in place of whatever level the source
    # command carried (see `_split_flags`, which drops the source's).  Looked
    # up from the level the unit ACTUALLY had, so a unit that declared none
    # gets none, and the result is emitted ONCE however many times the source
    # spelled it (`gfortran -O2 ... -O2` is one level, not two).
    for tok in shlex.split(fortran_command or ''):
        mapped = (cfg.optimize or {}).get(tok)
        if mapped:
            flags.append(mapped)
            break
    flags += [f'-I{d}' for d in cfg.extra_includes]
    return flags


# ── the object rule ───────────────────────────────────────────

def object_path_for(cpp_source: str, cfg: Deployment) -> str:
    """Apply the DECLARED object rule to a converted source path.

    Kept as a function over a declared rule rather than a computed
    convention: the build system owns this namespace, and pretending
    otherwise is how a generator ends up reporting an object that does not
    exist.

    The object MIRRORS the source's path below ``cpp_root``.  Without it the
    rule keeps only the source's own FILENAME, and two units whose sources
    share a basename but live in different directories name ONE object —
    LAPACK ships ``aladhd_64.f`` in ten ``TESTING/LIN/xlintst*_64_sources``
    trees, so ten custom commands produced ``obj/aladhd_64.cpp.o`` and CMake
    refused the tree ("attempt to add a custom rule to output ... which
    already has a custom rule": 96 colliding objects, measured).  The
    path below ``cpp_root`` is exactly the source's identity — the converter
    already keys the ``.cpp`` on it — so mirroring it makes the object
    injective over units, which is what a build system's own naming (CMake
    names an object after its source's path) gives for free.
    """
    name = PurePosixPath(cpp_source).name
    stem = canonical_stem(name)
    pattern = OBJECT_RULES[cfg.object_rule]
    sub = _below(cpp_source, cfg.cpp_root)
    rel_name = f'{sub}/{name}' if sub else name
    rel_stem = f'{sub}/{stem}' if sub else stem
    return (f'{cfg.obj_dir.rstrip("/")}/'
            f'{pattern.format(source_name=rel_name, stem=rel_stem)}')


def _below(path: str, root: str) -> str:
    """*path*'s part below *root*, or ``''`` when it is not under it.

    Both are the same spelling (``${TREE}``-space, or both absolute), because
    the caller maps them in one space; a path that does not sit below the
    root contributes nothing, so an out-of-tree source keeps the flat name
    it had before.
    """
    p = PurePosixPath(path)
    r = PurePosixPath(root.rstrip('/'))
    if p == r or r in p.parents:
        return str(p.relative_to(r).parent)
    return ''


# ── source placement ──────────────────────────────────────────

def _abs_source(source: str, directory: str, cfg: Deployment,
                tree: str | Path | None = None) -> str:
    """*source* as an absolute path, following the database's own rules.

    ``file`` may be relative, in which case it is relative to ``directory``
    — the working directory the command must run in.  A protocol that
    spells the file ``${TREE}``-anchored and one that spells it absolutely
    must reach the SAME path, or one corpus onboarded two ways would place
    its converted sources differently.

    *tree* is what ``${TREE}`` means for THIS lookup.  It defaults to the
    build tree, and :func:`converted_source_for` passes the CAPTURE tree
    instead: the protocol's spellings have to resolve where they were
    recorded, or a source and the roots it is measured against end up in
    two different trees and nothing owns it.
    """
    t = str(cfg.tree) if tree is None else str(tree)
    corpus = cfg.corpus_root or None
    src = (expand_tree(source, t, corpus=corpus)
           if ('$' in source) else source)
    if src.startswith('/'):
        return src
    base = (expand_tree(directory, t, corpus=corpus)
            if ('$' in directory) else directory)
    return str(PurePosixPath(base) / src)


@lru_cache(maxsize=None)
def _protocol_roots(protocol_path: str,
                    capture_tree: str,
                    corpus_root: str | None = None) -> tuple[str, ...]:
    """The trees *protocol_path* implies, in capture space — the converter's.

    Derived exactly as the converter derives them (``src/build_plan.py``
    passes ``protocol_tree(cfg)`` to ``roots_from_compile_commands``), so
    the two sides cannot disagree about which root owns a source.

    MEMOIZED because a protocol is a large document and placement is asked
    once per unit: re-deriving per unit would re-parse it thousands of times
    for one answer that cannot change within a run.  A tuple, not a list,
    so a caller cannot mutate the cached value.
    """
    from alforce.output_layout import roots_from_compile_commands

    return tuple(str(r) for r in roots_from_compile_commands(
        Path(protocol_path), tree_root=capture_tree, corpus_root=corpus_root))


def converted_source_for(fortran_source: str, cfg: Deployment,
                         directory: str = TREE,
                         *, abi_subdir: str = '') -> str:
    """Where the converted ``.cpp`` of *fortran_source* lives.

    The rule is the conversion pipeline's own — the source's path relative
    to the root of the tree it belongs to, placed under the conversion
    output root — and it is DELEGATED rather than restated, so a corpus
    cannot be placed one way by the converter and another by this mapping.

    Both halves have to be delegated, and the second is the subtle one.
    The converter measures its own write path with the source resolved in
    the CAPTURE tree (``src/build_plan.py:167-200`` hands
    ``protocol_tree(cfg)`` to both the reader and the roots derivation), so
    resolving the source in the BUILD tree here — and measuring it against
    the build tree's roots — leaves every source under no root at all, and
    the rule quietly falls back to the source's last directory component.
    Measured on MYSTRAN: 3106 of 3106 converted units were placed one to
    three levels too high, and the build could not find a single one.
    """
    # `assign_dirs`, not `final_dirs`: the two differ for a source at its
    # tree's ROOT (`<out>/u.cpp` vs `<out>/<rootname>/u.cpp`), and this must
    # agree with the one the EMITTER uses (src/steps/step6_transpile.py
    # writes through `assign_dirs`).  Disagreeing would place the converted
    # source where the build does not look for it.
    from alforce.output_layout import assign_dirs

    # The tree the PROTOCOL's paths live in, not the tree being built into.
    # `sub` is relative to a root, so it is the same relative path in either
    # tree — which is why only the roots and the source have to agree.
    capture = cfg.capture_tree or str(cfg.tree)
    src = _abs_source(fortran_source, directory, cfg, tree=capture)
    roots = cfg.placement_roots()
    sub = assign_dirs([Path(src)], roots)[Path(src)]
    stem = canonical_stem(PurePosixPath(src).name)
    base = PurePosixPath(expand_tree(cfg.cpp_root, cfg.tree))
    if abi_subdir:
        base = base / abi_subdir
    path = base / sub / f'{stem}.cpp' if sub else base / f'{stem}.cpp'
    return in_tree_space(str(path), cfg)


def in_tree_space(text: str, cfg: Deployment) -> str:
    """*text* re-spelled under the ``${TREE}`` placeholder.

    The whole mapping is computed in ``${TREE}`` space and never escaped
    back: the protocol's convention is that the placeholder names the tree,
    so a value that already uses it is already correct.  Escaping a second
    time is what turns ``${TREE}`` into ``$${TREE}`` — a literal dollar
    followed by the text "TREE", which validates and is completely wrong.
    """
    if text.startswith(TREE):
        return text
    root = str(cfg.tree).rstrip('/')
    if root and text == root:
        return TREE
    if root and text.startswith(root + '/'):
        return f'{TREE}/{text[len(root) + 1:]}'
    return text          # outside the tree (a runtime include, a system lib)


# ── the command rewrite ───────────────────────────────────────

def _split_flags(argv: list[str], table: dict,
                 optimize: dict | None = None) -> tuple[list[str], list[str]]:
    """``(kept, dropped)`` — the corpus's policy vs the Fortran-only flags.

    The decision is the TABLE's: `drop` is checked first, then `keep`, and a
    flag in neither is dropped and reported.  A whitelist rather than a
    blacklist for the kept set, because a flag nobody has seen before is one
    whose meaning on the target driver nobody knows — and silently
    forwarding it is how a build acquires an option it never wanted.
    """
    drop = tuple(table['drop'])
    keep = tuple(table['keep'])
    module_dir = tuple(table.get('module_dir') or ())
    value_flags = tuple(table.get('value_flags') or ())
    struct_pair = tuple(table.get('structural_pair') or ())
    struct_single = tuple(table.get('structural_single') or ())
    optimized = tuple(optimize or ())

    kept: list[str] = []
    dropped: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        # The module directory goes with its operand.  Checked before
        # `keep`, because in the target command these are removed TOGETHER:
        # a converted unit emits no `.mod`, so a directory to write them in
        # is a directory the C++ build would write files it never reads —
        # and the OPERAND left behind is a bare path the driver reads as
        # another input file.
        if tok in module_dir:
            dropped.append(tok)
            i += 2
            continue
        if any(tok.startswith(m) and len(tok) > len(m) for m in module_dir):
            dropped.append(tok)
            i += 1
            continue
        # A flag whose value is a SEPARATE element.  Without this the
        # operand is skipped as a non-flag and `-I /dir` silently loses its
        # path — an include directory that vanishes is a compile error far
        # from here, or worse, a build that finds a different header.
        if tok in value_flags and i + 1 < len(argv):
            kept += [tok, argv[i + 1]]
            i += 2
            continue
        if tok in struct_pair:
            i += 2          # re-emitted by the rewrite, both halves
            continue
        if tok in struct_single or not tok.startswith('-'):
            i += 1          # re-emitted, or an operand already consumed
            continue
        # A level the pair REMAPS: the source's does not carry, and the
        # target's is emitted in its place (once, by `cpp_flags_for`).  Ahead
        # of `keep` because `keep` would forward it — the target does
        # understand `-O2`, and that is how a level describing the SOURCE's
        # build came to decide the target's.  Matched EXACTLY: `-O0`/`-Os` are
        # a corpus asking for no optimization or for size, and are not in the
        # table, so they pass through untouched.
        if tok in optimized:
            dropped.append(tok)
            i += 1
            continue
        if tok.startswith(drop):
            dropped.append(tok)
        elif tok.startswith(keep):
            kept.append(tok)
        else:
            dropped.append(tok)
        i += 1
    return kept, dropped


def _defines_of(command: str) -> list[str]:
    """The ``-D``/``-U`` tokens of *command*, in order, operands attached."""
    try:
        argv = shlex.split(command)
    except ValueError:
        return []
    out: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in ('-D', '-U') and i + 1 < len(argv):
            out += [tok, argv[i + 1]]
            i += 2
            continue
        if tok.startswith(('-D', '-U')) and len(tok) > 2:
            out.append(tok)
        i += 1
    return out


def _macro_name(spec: str) -> str:
    """The NAME a ``-D`` operand defines: ``NAME=value`` and ``NAME`` alike.

    Comparing whole operands would treat ``-DFEATURE=1`` and ``-DFEATURE=2``
    as unrelated, and the merge would then emit both — two definitions of
    one macro, where the corpus asked for one.
    """
    return spec.split('=', 1)[0]


def _macro_ops(tokens: list[str]) -> tuple[set[str], set[str]]:
    """``(defined, undefined)`` macro NAMES in *tokens*, both spellings.

    ``-D NAME`` and ``-DNAME`` both occur in real command lines, so a scan
    that understood only the attached form would see an empty set and let a
    merge re-define a macro the corpus had undefined.
    """
    defined: set[str] = set()
    undefined: set[str] = set()
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == '-D' and i + 1 < len(tokens):
            defined.add(_macro_name(tokens[i + 1]))
            i += 2
            continue
        if tok == '-U' and i + 1 < len(tokens):
            undefined.add(_macro_name(tokens[i + 1]))
            i += 2
            continue
        if tok.startswith('-D') and len(tok) > 2:
            defined.add(_macro_name(tok[2:]))
        elif tok.startswith('-U') and len(tok) > 2:
            undefined.add(_macro_name(tok[2:]))
        i += 1
    return defined, undefined


def _merge_defines(kept: list[str], extra: list[str]) -> list[str]:
    """*extra*'s defines folded into *kept*, with *kept* winning a clash.

    Merging is more than concatenation, because ``-U MACRO`` cancels a
    ``-D MACRO``: a macro the compile command undefines must not be
    re-defined by the preprocess step it was merged from, or the merge
    reverses the decision the corpus made.  Only genuine ``-D`` tokens are
    added — an *extra* carrying ``-U`` would be undefining a macro the
    compile step had already settled.
    """
    if not extra:
        return kept
    defined, undefined = _macro_ops(kept)
    add = [t for t in _defines_of(' '.join(extra))
           if t.startswith('-D')
           and (name := _macro_name(t[2:])) not in defined
           and name not in undefined]
    return [*kept, *add]


def _entry_abi(entry: CompileEntry) -> tuple[int, int]:
    """Return ``(int_width, real_width)`` implied by *entry*'s command line.

    Matches ``alforce.compile_commands`` semantics: later flags win.
    """
    int_width = 4
    real_width = 4
    try:
        tokens = shlex.split(entry.command_line())
    except ValueError:
        tokens = entry.command_line().split()
    for arg in tokens:
        if arg in ('-i8', '-fdefault-integer-8'):
            int_width = 8
        elif arg in ('-i4', '-fdefault-integer-4'):
            int_width = 4
        elif arg in ('-r8', '-fdefault-real-8'):
            real_width = 8
        elif arg in ('-r4', '-fdefault-real-4'):
            real_width = 4
    return int_width, real_width


def _rewrite_command(fortran_command: str, cpp_source: str, cpp_output: str,
                     cfg: Deployment, table: dict,
                     extra_defines: list[str] | None = None,
                     *, cpp_root_override: str = '',
                     ) -> tuple[str, list[str]]:
    """The C++ command for one converted unit.

    Rebuilt in a canonical order rather than edited in place: the Fortran
    command has a different driver, a different source, a different object
    and Fortran-only flags, so every position shifts.  Policy flags are
    re-emitted before the mandatory ones so a corpus cannot accidentally
    override what the generated code requires.
    """
    try:
        argv = shlex.split(fortran_command)
    except ValueError as exc:
        raise ProtocolError(f'unparsable Fortran command: {exc}') from exc

    kept, dropped = _split_flags(argv, table, cfg.optimize)
    # The `-o <path>` pair is structural; `_split_flags` already ignored
    # both halves (the flag by table, the path as a non-flag), so a stray
    # object path cannot survive into the rebuilt command.
    #
    # `-D`/`-U` carried by the PREPROCESS step, which for a Fortran build is
    # where they live: CMake's `DEFINES` property reaches only that step, so
    # the compile command's own `-D` set can be empty while the source is
    # conditionally compiled with several.  A converted unit has no Fortran
    # scan in front of it, so those defines have to be spelled into the C++
    # command or the generated code sees a different program.
    kept = _merge_defines(kept, extra_defines or [])
    parts = [table['to'], *kept,
             *cpp_flags_for(fortran_command, cfg, table,
                            cpp_root_override=cpp_root_override),
             '-c', cpp_source, '-o', cpp_output]
    return shlex.join(parts), dropped


def to_cpp(proto: Protocol, pair: str, cfg: Deployment) -> Mapping:
    """The pure-C++ protocol of the same build, through the table for *pair*.

    Same stems, same products, same generated inputs — the Fortran commands
    replaced by the commands that compile their transpiled C++ instead.  The
    stems are what pair the two protocols up, and that pairing is what makes
    a state table mean anything: `select()` chooses a FORM of a stem, so a
    protocol with one form per stem cannot be switched at all.

    ONE CONVERTED UNIT PER STEM, even when the Fortran side holds several.
    A build may compile one source more than once — PIC for a shared library
    and plain for a static one — and those units keep their own objects on
    the Fortran side; but the C++ side names an object after its SOURCE, so
    every unit of a stem converts to the same ``.cpp`` and the same object.
    Emitting one entry per Fortran unit would state two units for one object,
    which is a build system's duplicate-rule error and a protocol that
    refuses itself (`Protocol.problems`).

    WHICH build survives is read from the protocol, not guessed: the SHARED
    products' ``object_ids`` name the unit they link, and only the
    position-independent build of a source may go into a shared library
    (linking a plain object into one is ``relocation R_X86_64_PC32 ... can
    not be used when making a shared object``).  A unit a shared product
    links is therefore the one kept, and every other build of that stem is
    reported in ``notes`` — a dropped unit is a fact about the conversion,
    not something to discover later as a link error.
    """
    table = _pair(pair)
    compilation: list[CompileEntry] = []
    dropped: list[str] = []
    notes: list[str] = []
    #: The objects this protocol's SHARED products link, as their entries
    #: spell them.  A stem whose units all convert to one object keeps the
    #: build one of these names (see the note above).  Normalised, because a
    #: protocol's spelling of a path and an entry's reach the same file by
    #: different routes and must compare EQUAL.
    shared_objects = {os.path.normpath(ident) for p in proto.products
                      if p.shared for ident in (p.object_ids or ())}
    #: Converted object identity -> the index in `compilation` holding it.
    placed: dict[str, int] = {}
    object_map: dict[str, str] = {}
    capture = cfg.capture_tree or str(cfg.tree)
    abis_by_file: dict[str, set[tuple[int, int]]] = {}
    for entry in proto.compilation:
        if entry.language in ('', 'fortran'):
            abs_src = _abs_source(entry.file, entry.directory, cfg, tree=capture)
            abis_by_file.setdefault(os.path.normpath(abs_src), set()).add(
                _entry_abi(entry))
    has_dual_abi = any(len(abis) > 1 for abis in abis_by_file.values())

    for entry in proto.compilation:
        if entry.language not in ('', 'fortran'):
            # Already the C++ side; carrying it through would make the
            # result not a *pure* variant.
            notes.append(f'{entry.stem}: variant {entry.language!r} carried '
                         f'through unchanged')
            compilation.append(entry)
            continue

        abi_subdir = ''
        cpp_root_eff = ''
        if has_dual_abi:
            iw, rw = _entry_abi(entry)
            abi_subdir = f'_abi_i{iw}_r{rw}'
            cpp_root_eff = f'{cfg.cpp_root.rstrip("/")}/{abi_subdir}'
        cpp_source = converted_source_for(
            entry.file, cfg, entry.directory, abi_subdir=abi_subdir)
        cpp_output = object_path_for(cpp_source, cfg)
        command, dropped_here = _rewrite_command(
            entry.command_line(), cpp_source, cpp_output, cfg, table,
            extra_defines=_defines_of(entry.preprocess),
            cpp_root_override=cpp_root_eff)
        dropped.extend(dropped_here)

        converted = replace(
            entry,
            directory=in_tree_space(entry.directory, cfg),
            command=in_tree_space(command, cfg),
            file=in_tree_space(cpp_source, cfg),
            output=in_tree_space(cpp_output, cfg),
            # The converted unit emits no Fortran module and needs none: the
            # module interface belongs to the Fortran source.  Closure is
            # evaluated per STEM (see `closure_violations`), so dropping
            # these here cannot hide a violation.
            provides=(),
            uses=(),
            language='cpp',
            # A converted unit goes through the C++ compiler with no CMake
            # Fortran scan in front of it, so there is no separate
            # preprocess step to carry defines.  The mapping re-spells them
            # into the C++ command's flag set instead.
            preprocess='',
        )
        src_ident = os.path.normpath(entry.object_identity()) if entry.object_identity() else ''
        key = converted.object_identity()
        dst_ident = os.path.normpath(key) if key else ''
        at = placed.get(key) if key else None
        if at is None:
            if key:
                placed[key] = len(compilation)
            compilation.append(converted)
            if src_ident and dst_ident:
                object_map[src_ident] = dst_ident
            continue
        if (entry.object_identity() in shared_objects
                and compilation[at].object_identity() not in shared_objects):
            compilation[at] = converted
            if src_ident and dst_ident:
                object_map[src_ident] = dst_ident
            notes.append(f'{entry.stem}: the unit a shared product links '
                         f'replaces the build it was first converted from; '
                         f'the C++ side has one object per source')
        else:
            if src_ident and dst_ident:
                object_map[src_ident] = dst_ident
            notes.append(
                f'{entry.stem}: another build of this source converts to the '
                f'same object ({cpp_output}) and is dropped')

    products = [
        replace(p,
                output=in_tree_space(p.output, cfg),
                # Members are STEMS and do not change: that is the invariant
                # the whole flip rests on.  Only the driver differs.
                libs=tuple(in_tree_space(lib, cfg) for lib in p.libs),
                driver=table['to'] if p.kind == 'exe' else p.driver)
        for p in proto.products
    ]

    # Generated inputs survive the flip UNCHANGED in substance: they produce
    # Fortran sources, and a converted unit stops reading them.  They are
    # re-spelled into ${TREE} space like every other path, `depends` being a
    # list of paths and so needing the same treatment element-wise.
    def _respelled(value: object) -> object:
        if isinstance(value, str):
            return in_tree_space(value, cfg)
        if isinstance(value, (list, tuple)):
            return [_respelled(v) for v in value]
        return value

    generated = [{k: _respelled(v) for k, v in g.items()}
                 for g in proto.generated_inputs]

    return Mapping(
        protocol=Protocol(compilation=compilation, generated_inputs=generated,
                          products=products,
                          comment=f'pure C++ variant of: {proto.comment}'.strip()),
        dropped=sorted(set(dropped)),
        notes=notes,
        object_map=object_map,
    )


def _unit_identity(entry: CompileEntry) -> tuple[str, str, str, str]:
    """The identity ``Protocol.problems`` groups units by.

    ``(stem, language, directory, output)`` — the stem and language name the
    unit, and the directory-relative object says WHICH build of it, so two
    sources of one stem into one object are one identity and a source
    compiled twice into two objects are two.  Read off ``problems`` rather
    than re-derived, so a merge and the validator cannot disagree about what
    "the same unit" means.
    """
    return (entry.stem, entry.language or '', entry.directory, entry.output)


def merge_variants(fortran: Protocol, cpp: Protocol) -> Protocol:
    """Both forms of every stem, as ONE protocol a flip can select from.

    This is the shape the flat generator consumes.  A pair of protocols is
    two complete descriptions of one build, and a state table chooses a form
    PER STEM — so the selection needs both forms in one place, keyed by
    stem, which is exactly what :meth:`Protocol.variants` expects to find.

    The compilation is a UNION, not a concatenation.  The C++ protocol is
    DERIVED from the Fortran one, and `to_cpp` carries a unit that is
    already C++ (a vendored `.c` the build compiles with the C driver)
    through UNCHANGED — so concatenating states that unit twice.  The result
    is a protocol that refuses itself (``Protocol.problems``) and a build
    that cannot exist: two ``add_custom_command(OUTPUT <same object>)``
    blocks are a duplicate rule, and the archive gets a duplicate member
    (measured on MYSTRAN: 243 duplicated ``.c.o`` blocks, the
    ``multiple definition of 'c_fortran_dgssv_'`` link failure).

    The union is keyed by the identity the validator already uses
    (:func:`_unit_identity`).  An entry both sides spell IDENTICALLY is the
    same unit and is kept once; two entries sharing that identity but
    DIFFERING are the genuine "two units, one object" conflict, and both are
    kept so ``problems`` reports it — a silent drop is the one outcome worse
    than a duplicate, because nothing downstream could see it.

    The products, generated inputs and tests come from *fortran*: they are
    identical in both (members are stems, a generated source is Fortran, a
    test registration names artifacts the build produces either way), and
    taking them from one side keeps this a pairing rather than a merge that
    could invent a third answer.

    Every field that carries a fact about the corpus travels through here.
    A field this drops is not "handled elsewhere" — it is GONE for every
    consumer of the merged protocol, which is the generator.  Measured:
    ``own_roots`` and ``tests`` were both left behind, so the scope was
    silently the whole corpus again and the generated build registered no
    tests, with neither failure naming this function.

    ``build`` is the third instance of the same lesson and was still being
    dropped: it carries the module and include DIRECTORIES the units'
    ``-J``/``-I`` flags name, and the generator creates the ones under its
    own tree because a module directory is where the compiler WRITES and
    nothing else makes it.  Without it a replayed build dies with
    ``Cannot open module file '.../x.mod0' for writing`` — a failure naming
    neither this function nor the flag.
    """
    compilation: list[CompileEntry] = []
    seen: dict[tuple[str, str, str, str], CompileEntry] = {}
    for entry in (*fortran.compilation, *cpp.compilation):
        prior = seen.get(_unit_identity(entry))
        if prior is None:
            seen[_unit_identity(entry)] = entry
            compilation.append(entry)
        elif prior != entry:
            compilation.append(entry)     # a conflict, surfaced not dropped
    return Protocol(
        compilation=compilation,
        products=list(fortran.products),
        generated_inputs=list(fortran.generated_inputs),
        own_roots=tuple(fortran.own_roots),
        tests=list(fortran.tests),
        support_files=list(fortran.support_files),
        build=dict(fortran.build),
        comment=fortran.comment,
    )
