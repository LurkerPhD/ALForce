"""MODULE/USE dependency ordering for EDD stem scheduling.

Fortran ``USE`` consumers can only be compiled against a module's native
``.mod`` file, which is produced by the Fortran module source itself.  In a
mixed Fortran/C++ build this imposes a hard ordering constraint on the EDD
replacement schedule:

    * every consumer stem must be converted (PASS) before its producer module
      can be considered for conversion;
    * if a consumer never converts, the modules it USEs must stay Fortran.

The dependency graph is read from the pipeline's authoritative
``cpp_candidates/.f2c_work/parse.json`` — not from project-specific build
scripts.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class ModuleDependencies:
    """MODULE/USE dependency index keyed by EDD stem keys."""

    module_defs: dict[str, set[str]] = field(default_factory=dict)
    module_uses: dict[str, set[str]] = field(default_factory=dict)
    module_to_stem: dict[str, str] = field(default_factory=dict)
    module_consumers: dict[str, set[str]] = field(default_factory=dict)
    producer_consumers: dict[str, set[str]] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)

    @property
    def has_dependencies(self) -> bool:
        return bool(self.module_defs)

    def is_producer(self, stem: str) -> bool:
        return stem in self.module_defs

    def consumers(self, stem: str) -> set[str]:
        if self.producer_consumers:
            return set(self.producer_consumers.get(stem, ()))
        out: set[str] = set()
        for module_name in self.module_defs.get(stem, ()):
            out.update(self.module_consumers.get(module_name, ()))
        return out

    def producer_ready(self, stem: str, statuses: dict[str, str]) -> bool:
        """Return True when *stem* may be selected for conversion.

        Non-producer stems are always selectable.  A producer stem is
        selectable only after every project-internal consumer of every module
        it defines has reached PASS.  ``WIP``/``TODO``/failure states are all
        still Fortran consumers and therefore keep the producer blocked.
        """
        if not self.is_producer(stem):
            return True
        from . import state as st

        for consumer in self.consumers(stem):
            if consumer == stem:
                continue
            if statuses.get(consumer) != st.STATE_PASS:
                return False
        return True

    def conversion_layers(self) -> tuple[dict[str, int], list[list[str]]]:
        """Partition stems into consumer-before-producer dependency layers.

        Layer 0 contains stems with no producer dependency.  A producer is
        placed one layer after the deepest layer of any of its project-internal
        consumers.  Stems in the same layer never have a producer/consumer edge
        between them, so each layer can be bisected independently.

        Returns ``(layer_of, groups)`` where *groups* is ordered by layer.
        """
        layer_of: dict[str, int] = {}
        for stem in self.order:
            if stem not in self.module_defs:
                layer_of[stem] = 0
                continue

            consumer_layers = []
            for consumer in self.consumers(stem):
                if consumer == stem:
                    continue
                if consumer in layer_of:
                    consumer_layers.append(layer_of[consumer])
            layer_of[stem] = (max(consumer_layers) + 1) if consumer_layers else 0

        by_layer: dict[int, list[str]] = {}
        for stem, layer in layer_of.items():
            by_layer.setdefault(layer, []).append(stem)
        groups = [by_layer[layer] for layer in sorted(by_layer)]
        return layer_of, groups


def build_line_counts(all_sources, stem_to_subdir) -> dict[str, int]:
    """Map each stem key to its Fortran source line count.

    The size proxy both scheduling flows order by inside a dependency layer:
    smallest-first converts the cheap stems (and, for the bisect, isolates the
    cheapest bad apples) early.

    Shared by ``find_bad_apples`` (which sorts each layer's batch queue by it)
    and ``edd_loop`` (which orders its one-at-a-time conversion by it), so the
    two schedules agree on stem order.
    """
    counts: dict[str, int] = {}
    for src in all_sources:
        key = f"{stem_to_subdir[src]}/{src.name}"
        try:
            with src.open('r', errors='replace') as fh:
                counts[key] = sum(1 for _ in fh)
        except OSError:
            counts[key] = 0
    return counts


def layered_groups(deps: 'ModuleDependencies',
                   stems: Optional[set] = None,
                   counts: Optional[dict] = None) -> list[tuple[int, list[str]]]:
    """``(layer, keys)`` pairs, layers ascending, keys by line count ascending.

    The scheduling order both flows share: dependency layers first (a
    producer's layer is always deeper than every one of its consumers', so a
    consumer is offered before the module it uses), then smallest-first inside
    a layer.  It is the single authority for "what order do we work in" —
    ``find_bad_apples`` consumes it as its batch queue, ``edd_loop`` flattens
    it into the one-stem-at-a-time scan.

    *stems*: optional membership filter.  ``None`` means "every stem" (not an
    empty filter) — the caller that wants all of them passes nothing.  A layer
    left empty by the filter is omitted entirely, so layer numbers stay the
    real dependency depths and gaps are meaningful.

    *counts*: ``stem key -> line count`` (see :func:`build_line_counts`).  A
    stem with no count sorts as 0, i.e. first — the same fallback the bisect
    has always used.
    """
    _, groups = deps.conversion_layers()
    counts = counts or {}
    queue: list[tuple[int, list[str]]] = []
    for layer_idx, keys in enumerate(groups):
        layer_keys = [k for k in keys if stems is None or k in stems]
        if layer_keys:
            # Stable sort: equal counts keep the layer's topological order.
            layer_keys.sort(key=lambda k: counts.get(k, 0))
            queue.append((layer_idx, layer_keys))
    return queue


def _source_to_stem_key(source_path: str, all_sources, stem_to_subdir,
                        roots_hint=None) -> str | None:
    """Map parse.json's source path to the f2c_state stem key."""
    norm_source = os.path.normpath(source_path)
    for src in all_sources:
        if os.path.normpath(str(src)) == norm_source:
            return f"{stem_to_subdir[src]}/{src.name}"

    # Fallback for source paths that were not in the current scan snapshot:
    # the key is the file's path below the root that contains it, which for a
    # one-component layout is the immediate parent — the same answer as
    # before, and the right one for a nested tree.
    try:
        p = Path(source_path)
        roots = [Path(r) for r in (roots_hint or [])]
        for r in sorted(roots, key=lambda x: -len(x.parts)):
            if p.parent == r or r in p.parents:
                rel = p.parent.relative_to(r).as_posix()
                return f"{rel}/{p.name}" if rel not in ('', '.') else p.name
        return f"{p.parent.name}/{p.name}"
    except (OSError, ValueError):
        return None


def _collect_use_stmts(obj, uses: set[str]) -> None:
    """Recursively collect ``UseStmt.module_name`` values.

    Also folds the ``InterfaceBlock.uses`` set (USE statements recovered
    from abstract-interface procedure bodies by the parser) so the EDD
    dependency graph sees those consumer → producer edges.
    """
    if isinstance(obj, dict):
        if obj.get("__type__") == "UseStmt":
            module_name = obj.get("module_name")
            if module_name:
                uses.add(str(module_name).lower())
        if obj.get("__type__") == "InterfaceBlock":
            block_uses = obj.get("uses") or set()
            for m in block_uses:
                uses.add(str(m).lower())
        for value in obj.values():
            _collect_use_stmts(value, uses)
    elif isinstance(obj, list):
        for value in obj:
            _collect_use_stmts(value, uses)


# Fortran USE statement: ``USE module_name`` optionally followed by
# ``, ONLY : a, b``.  Matches across line continuations (a trailing ``&``
# or a bare continuation where the statement ends in ``,&``), and skips
# comment lines.  Fixed- and free-form both spell the keyword ``USE``.
_USE_RE = re.compile(
    r"^\s*USE\s+([a-zA-Z_][a-zA-Z0-9_]*)",
    re.IGNORECASE | re.MULTILINE,
)


def _collect_use_from_source(source_path: Path) -> set[str]:
    """Extract ``USE module`` names directly from a Fortran source file.

    The pipeline's parse.json drops USE statements from ``*_Interface.f90``
    files (their AST body holds only the InterfaceBlock), which silently
    erased those consumers' dependencies from the EDD dependency graph —
    a producer (e.g. ``BANDIT_MODULE``) could be promoted to PASS before
    its still-Fortran Interface consumer, and the mixed build then fails
    with ``Cannot open module file 'bandit_module.mod'``.  This source-level
    scan recovers those edges for every stem; it runs only when the AST
    produced no USE for the file, so normal files keep the exact AST edges.
    """
    uses: set[str] = set()
    try:
        text = source_path.read_text(errors="replace")
    except OSError:
        return uses

    # Strip comment lines and normalize line continuations: Fortran
    # continues a statement when the previous line ends with ``&`` (free
    # form) or when the continuation is implied.  Fold ``&``-continued lines
    # so a ``USE`` spread over two lines is seen as one.
    logical_lines: list[str] = []
    pending = ""
    for raw in text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("!") or stripped.startswith("c") or \
                stripped.startswith("C") or stripped.startswith("*"):
            continue
        pending += " " + stripped
        if line.rstrip().endswith("&"):
            pending = pending[:-1]  # drop the continuation marker
            continue
        logical_lines.append(pending)
        pending = ""
    if pending:
        logical_lines.append(pending)

    for line in logical_lines:
        m = _USE_RE.match(line)
        if m:
            uses.add(m.group(1).lower())
    return uses


def _extract_flag_dirs(flags: dict | None) -> tuple[str, set[str]]:
    """Return normalized ``(module_dir, search_dirs)`` from parse.json flags."""
    if not isinstance(flags, dict):
        return '', set()
    mod_raw = flags.get('module_dir')
    mod_dir = os.path.normpath(str(mod_raw)) if mod_raw else ''
    search: set[str] = set()
    if mod_dir:
        search.add(mod_dir)
    for inc in flags.get('include_dirs') or ():
        if inc:
            search.add(os.path.normpath(str(inc)))
    return mod_dir, search


def _resolve_consumer_producer(
    consumer: str,
    module_name: str,
    stems: list[str],
    module_dirs: dict[str, str],
    search_dirs: dict[str, set[str]],
) -> str | None:
    """Resolve the single visible producer stem for *consumer* USEing *module_name*.

    When multiple targets define the same module name in disjoint compiler
    ``module_dir``s (such as independent test executables), pick the unique
    producer whose ``module_dir`` lies in *consumer*'s search paths (``-J`` /
    ``-I``).  Raises :class:`ValueError` on genuine ambiguous clashes.
    """
    if not stems:
        return None
    if len(stems) == 1:
        return stems[0] if stems[0] != consumer else None

    c_dirs = search_dirs.get(consumer)
    if c_dirs and all(module_dirs.get(p) for p in stems):
        matches = [p for p in stems if module_dirs[p] in c_dirs]
        if len(matches) == 1:
            return matches[0] if matches[0] != consumer else None
        if not matches:
            return None
        raise ValueError(
            f"module {module_name!r} is defined by both "
            f"{matches[0]!r} and {matches[1]!r} and used externally by "
            f"{consumer!r}"
        )

    if consumer not in set(stems):
        raise ValueError(
            f"module {module_name!r} is defined by both "
            f"{stems[0]!r} and {stems[1]!r} and used externally by "
            f"{consumer!r}"
        )
    return None


def _topological_order(
    stem_keys: list[str],
    module_defs: dict[str, set[str]],
    module_consumers: dict[str, set[str]],
    producer_consumers: dict[str, set[str]] | None = None,
) -> list[str]:
    """Return a consumer-before-producer stem order.

    Edges are producer -> consumer.  Kahn's algorithm outputs producers
    first, so the result is reversed to put consumers ahead of their
    producers.  A module dependency cycle is invalid Fortran and raises
    :class:`ValueError`.
    """
    order: list[str] = []
    indegree = {key: 0 for key in stem_keys}
    adjacency: dict[str, set[str]] = {key: set() for key in stem_keys}

    if producer_consumers is not None:
        for producer, consumers in producer_consumers.items():
            if producer not in adjacency:
                continue
            for consumer in consumers:
                if consumer == producer or consumer not in adjacency:
                    continue
                if consumer not in adjacency[producer]:
                    adjacency[producer].add(consumer)
                    indegree[consumer] += 1
    else:
        for producer, defined_modules in module_defs.items():
            if producer not in adjacency:
                continue
            for module_name in defined_modules:
                for consumer in module_consumers.get(module_name, ()):
                    if consumer == producer or consumer not in adjacency:
                        continue
                    if consumer not in adjacency[producer]:
                        adjacency[producer].add(consumer)
                        indegree[consumer] += 1

    ready = [key for key in stem_keys if indegree[key] == 0]
    while ready:
        key = ready.pop(0)
        order.append(key)
        for consumer in adjacency[key]:
            indegree[consumer] -= 1
            if indegree[consumer] == 0:
                ready.append(consumer)

    if len(order) != len(stem_keys):
        cycle_nodes = sorted(k for k, v in indegree.items() if v)
        raise ValueError(
            "MODULE/USE dependency cycle detected: " + ", ".join(cycle_nodes)
        )
    return list(reversed(order))


def build_index(
    cpp_candidates: Path,
    stem_status: dict[str, str],
    all_sources,
    stem_to_subdir: dict[str, str],
    tree_roots=None,
) -> ModuleDependencies:
    """Build a dependency index from the pipeline parse output."""
    empty = ModuleDependencies(order=list(stem_status.keys()))
    parse_json = cpp_candidates / ".f2c_work" / "parse.json"
    if not parse_json.exists():
        return empty

    try:
        parse_result = json.loads(parse_json.read_text())
    except (OSError, json.JSONDecodeError):
        return empty

    module_defs: dict[str, set[str]] = {}
    module_uses: dict[str, set[str]] = {}
    module_dirs: dict[str, str] = {}
    search_dirs: dict[str, set[str]] = {}
    for file_info in parse_result.get("files", []):
        source_path = file_info.get("source_path", "")
        if not source_path:
            continue
        key = _source_to_stem_key(source_path, all_sources, stem_to_subdir,
                                  tree_roots)
        if key is None or key not in stem_status:
            continue

        mod_dir, s_dirs = _extract_flag_dirs(file_info.get("flags"))
        if mod_dir:
            module_dirs[key] = mod_dir
        if s_dirs:
            search_dirs[key] = s_dirs

        defines: set[str] = set()
        uses: set[str] = set()
        for unit in file_info.get("units", []):
            if unit.get("__type__") == "Module":
                module_name = unit.get("name", "")
                if module_name:
                    defines.add(module_name.lower())
            _collect_use_stmts(unit, uses)

        # parse.json drops USE statements from *_Interface.f90 files (their
        # AST body holds only the InterfaceBlock).  Recover those edges from
        # the Fortran source so a still-Fortran Interface consumer correctly
        # blocks its producer module from being promoted to C++ (the
        # BANDIT_MODULE / LINK0_Interface build-break root cause).
        if not uses and defines:
            src_uses = _collect_use_from_source(Path(source_path))
            uses |= src_uses

        if defines:
            module_defs[key] = defines
        if uses:
            module_uses[key] = uses

    producers_by_module: dict[str, list[str]] = {}
    for stem, defined_modules in module_defs.items():
        for module_name in defined_modules:
            producers_by_module.setdefault(module_name, []).append(stem)

    module_to_stem: dict[str, str] = {
        module_name: stems[0]
        for module_name, stems in producers_by_module.items()
        if len(stems) == 1
    }

    module_consumers: dict[str, set[str]] = {}
    producer_consumers: dict[str, set[str]] = {}
    for consumer, used_modules in module_uses.items():
        for module_name in used_modules:
            stems = producers_by_module.get(module_name, [])
            producer = _resolve_consumer_producer(
                consumer, module_name, stems, module_dirs, search_dirs,
            )
            if producer is not None:
                producer_consumers.setdefault(producer, set()).add(consumer)
                if len(stems) == 1:
                    module_consumers.setdefault(module_name, set()).add(consumer)

    order = _topological_order(
        list(stem_status.keys()),
        module_defs,
        module_consumers,
        producer_consumers=producer_consumers,
    )
    return ModuleDependencies(
        module_defs=module_defs,
        module_uses=module_uses,
        module_to_stem=module_to_stem,
        module_consumers=module_consumers,
        producer_consumers=producer_consumers,
        order=order,
    )
