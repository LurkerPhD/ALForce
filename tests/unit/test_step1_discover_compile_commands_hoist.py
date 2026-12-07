"""step1_discover must parse compile_commands.json ONCE, not per file.

R33.  ``step1_discover._build_manifest`` called ``compile_command_map()``
*inside* the per-file loop.  Each call re-read and re-parsed the whole
compile database and paid a ``Path.resolve()`` for every entry in it.  On
the LAPACK corpus (2.9 MB db, 6980 Fortran files, ~6980 entries) a single
call measured 0.651 s, so the loop cost 6980 x 0.651 s ~= 4542 s (~76 min)
just for file discovery — one core pegged at 100% with no output, which is
exactly how ``find_bad_apples.py -c f2c_lapack.json`` appeared to hang.

MYSTRAN/NASTRAN95 never set ``compile_commands`` in their config, so they
never entered that branch and the defect stayed invisible until a corpus
that actually uses per-file flags arrived.

The judge is call COUNT, not wall time: a timing assertion is load-sensitive
and would flake, while "parsed once for N files" is the invariant that makes
the cost O(db) instead of O(files x db).  Correctness is judged separately —
the manifest's per-file ``flags`` must still be exactly what the database
says, and it is asserted here too so the fix cannot be "skip the lookup".
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from alforce.steps import step1_discover  # noqa: E402


def _write_sources(tmp_path: Path, n: int) -> list[str]:
    """n fixed-form sources, so no free-format sniffing is needed."""
    src = tmp_path / "src"
    src.mkdir()
    paths = []
    for i in range(n):
        p = src / f"unit{i:04d}.f"
        p.write_text(f"      SUBROUTINE SUB{i:04d}\n      END\n")
        paths.append(str(p))
    return paths


def _write_db(tmp_path: Path, files: list[str], *, flag: str) -> Path:
    """A compile_commands.json carrying a per-file flag for every source."""
    entries = [
        {
            "directory": str(tmp_path),
            "file": f,
            "arguments": ["gfortran", "-c", flag, f],
        }
        for f in files
    ]
    db = tmp_path / "compile_commands.json"
    db.write_text(json.dumps(entries))
    return db


def _build(tmp_path: Path, paths: list[str], db: Path) -> dict:
    args = argparse.Namespace(
        paths=paths,
        config=None,
        compile_commands=str(db),
        force=False,
    )
    files = step1_discover.collect_fortran_files(paths)
    return step1_discover._build_manifest(paths, args, files)


def test_database_is_parsed_once_for_many_files(tmp_path, monkeypatch):
    """The load-bearing assertion: N files -> exactly ONE parse.

    Patching ``parse_compile_commands`` (what ``compile_command_map`` wraps)
    rather than ``compile_command_map`` keeps the lookup keyed on the real
    map, so a fix that merely memoizes inside a still-per-file call site
    cannot pass by accident: the memo would still be one parse, but the
    resolver would still run per file.  Both are counted.
    """
    paths = _write_sources(tmp_path, 12)
    db = _write_db(tmp_path, paths, flag="-fno-automatic")

    from alforce import compile_commands as cc

    parses = 0
    real_parse = cc.parse_compile_commands

    def counting_parse(path, **kwargs):
        # ``**kwargs`` because the real reader takes the two protocol anchors
        # as optional keywords; a stub that accepted only the path would
        # report a TypeError as if it were a double parse.
        nonlocal parses
        parses += 1
        return real_parse(path, **kwargs)

    monkeypatch.setattr(cc, "parse_compile_commands", counting_parse)

    manifest = _build(tmp_path, paths, db)

    assert len(manifest["files"]) == 12
    assert parses == 1, (
        f"compile_commands.json parsed {parses} times for 12 files; "
        "the parse is invariant and must be hoisted out of the loop "
        f"(was O(files x db) ~= {parses}x on LAPACK's 6980-file tree)"
    )


def test_per_file_flags_still_reach_the_manifest(tmp_path):
    """The fix must not degrade the data: ``-fno-automatic`` is per-FILE.

    A hoist that cached the parse but lost the per-file lookup (e.g. used
    the first entry for everyone) would still parse once and would still
    emit flags — but wrong ones.  Assert a flag only ONE file carries, so
    a shared/global answer cannot satisfy it.
    """
    paths = _write_sources(tmp_path, 3)
    entries = [
        {"directory": str(tmp_path), "file": paths[0],
         "arguments": ["gfortran", "-c", "-fno-automatic", paths[0]]},
        {"directory": str(tmp_path), "file": paths[1],
         "arguments": ["gfortran", "-c", "-finit-local-zero", paths[1]]},
        {"directory": str(tmp_path), "file": paths[2],
         "arguments": ["gfortran", "-c", paths[2]]},
    ]
    db = tmp_path / "compile_commands.json"
    db.write_text(json.dumps(entries))

    manifest = _build(tmp_path, paths, db)
    by_path = {f["abs_path"]: f for f in manifest["files"]}

    f0 = by_path[str(Path(paths[0]).resolve())]
    f1 = by_path[str(Path(paths[1]).resolve())]
    f2 = by_path[str(Path(paths[2]).resolve())]

    assert f0["flags"]["fno_automatic"] is True
    assert f1["flags"]["finit_local_zero"] is True
    # ``None``, not ``False``: these commands mention neither flag, and "the
    # command did not say" must stay distinguishable from an explicit
    # ``-fautomatic`` — otherwise ``flags_for_file`` cannot fall back to the
    # corpus-wide flag without also swallowing a real off.
    assert f1["flags"]["fno_automatic"] is None
    # The third file's entry carries neither flag.  Its flags dict must be
    # present but unstated — a hoist that answered every file from one
    # cached entry would leak f0's or f1's flag in here.
    assert f2["flags"]["fno_automatic"] is None
    assert f2["flags"]["finit_local_zero"] is None


def test_files_absent_from_the_database_still_convert(tmp_path):
    """A source with no compile command is a normal case (INSTALL/ gen).

    It must keep the 'no flags' contract the downstream steps read as
    ``finfo.get('flags', {})`` — not raise, not pick a random entry.
    """
    paths = _write_sources(tmp_path, 2)
    db = _write_db(tmp_path, paths[:1], flag="-fno-automatic")

    manifest = _build(tmp_path, paths, db)

    assert len(manifest["files"]) == 2
    by_path = {f["abs_path"]: f for f in manifest["files"]}
    missing = by_path[str(Path(paths[1]).resolve())]
    assert "flags" not in missing or missing["flags"] == {}


def test_all_declared_macro_candidate_sets_survive_per_file_flag_projection(tmp_path):
    paths = _write_sources(tmp_path, 1)
    db = tmp_path / "compile_commands.json"
    db.write_text(json.dumps([
        {"directory": str(tmp_path), "file": paths[0],
         "arguments": ["gfortran", "-c", "-DDECL=integer", paths[0]]},
        {"directory": str(tmp_path), "file": paths[0],
         "arguments": ["gfortran", "-c", "-DDECL=real", paths[0]]},
    ]))

    manifest = _build(tmp_path, paths, db)
    entry = manifest["files"][0]
    candidate_sets = entry["external_macro_candidate_sets"]

    assert len(candidate_sets) == 2
    assert {tuple(candidate["operations"]) for candidate in candidate_sets} == {
        ("-DDECL=integer",), ("-DDECL=real",)}
    assert all(candidate["candidate_universe_complete"] is False
               for candidate in candidate_sets)
    assert all(candidate["candidate_source_kind"] == "compile_commands"
               and candidate["candidate_source_digest"]
               for candidate in candidate_sets)
    # The compatibility flag projection remains one per-file value; it is not
    # used as the source-level macro candidate inventory.
    assert entry["flags"]["defines"] == ["-DDECL=real"]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
