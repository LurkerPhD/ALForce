"""A corpus must supply what its own CMake generates at configure time.

MYSTRAN ships third-party submodules (METIS, SuperLU, LAPACK) and its
CMakeLists configures them, which writes headers that are neither corpus
sources nor ordinary build products:

* ``submodules/superlu/SRC/superlu_config.h`` from ``.in`` via
  ``configure_file`` (18 sources include it);
* ``Binaries/METIS/include/metis.h`` — the METIS public header with the two
  width macros prepended, which ``submodules/metis_patches/CMakeLists.txt``
  writes (2 sources include it).

alforce's flat build compiles the same sources with the same include paths
but runs NONE of that configuration, so those paths point at directories
nothing creates.  Measured from a wiped tree: ``fatal error: metis.h``, then
``fatal error: superlu_config.h`` once metis.h was placed.

Two guards made the fix unreachable before it was written:

* ``setup_nastran95.setup()`` and ``setup_mystran.setup()`` returned early
  when the corpus tree was present, so a patch added later never reached a
  checkout that had been prepared once;
* ``run_setup_if_needed`` did the same one level up, so the setup SCRIPT was
  not even invoked once the corpus root existed — which is every run after
  the first.

These check the mechanism against a scratch tree; no corpus checkout needed.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_SETUP = _ROOT / "scripts_v2" / "util" / "corpus_setup" / "setup_mystran.py"


def _load(tmp_root: Path):
    spec = importlib.util.spec_from_file_location("_setup_mystran", _SETUP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.MYSTRAN_DIR = tmp_root
    return mod


_SUPERLU_IN = """\
#ifndef SUPERLU_CONFIG_H
#define SUPERLU_CONFIG_H

/* Enable metis */
#cmakedefine HAVE_METIS @HAVE_METIS@

/* Enable colamd */
#cmakedefine HAVE_COLAMD @HAVE_COLAMD@

/* enable 64bit index mode */
#cmakedefine XSDK_INDEX_SIZE @XSDK_INDEX_SIZE@

#endif /* SUPERLU_CONFIG_H */
"""

#: The shipped METIS header has its width macros COMMENTED OUT, which is why
#: a header without them prepended fails its own `#if IDXTYPEWIDTH == 32`.
_METIS_SRC = """\
#ifndef METIS_H
#define METIS_H
//#define IDXTYPEWIDTH 32
//#define REALTYPEWIDTH 32
#if IDXTYPEWIDTH == 32
  #define IDXTYPE int
#elif IDXTYPEWIDTH == 64
  #define IDXTYPE long
#else
  #error "Incorrect user-supplied value of IDXTYPEWIDTH"
#endif
#endif
"""


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / "MYSTRAN"
    (root / "submodules" / "superlu" / "SRC").mkdir(parents=True)
    (root / "submodules" / "metis" / "include").mkdir(parents=True)
    (root / "submodules" / "superlu" / "SRC" / "superlu_config.h.in"
     ).write_text(_SUPERLU_IN)
    (root / "submodules" / "metis" / "include" / "metis.h"
     ).write_text(_METIS_SRC)
    # Every submodule `setup()` knows about must already be present, or it
    # tries to DOWNLOAD it — a test that reaches the network from the gate is
    # not self-contained (measured: 130s and a tar warning before this).
    for name in ("GKlib", "lapack"):
        d = root / "submodules" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "CMakeLists.txt").write_text("# present\n")
    # Same for the validation tree, which is otherwise fetched.
    val = tmp_path / "MYSTRAN_Validation"
    val.mkdir(parents=True, exist_ok=True)
    (val / "cases").mkdir(exist_ok=True)
    return root


def test_the_configure_generated_headers_are_written(tmp_path):
    mod = _load(_tree(tmp_path))
    root = mod.MYSTRAN_DIR

    mod._materialize_generated_headers()

    cfg = (root / "submodules" / "superlu" / "SRC"
           / "superlu_config.h").read_text()
    assert "#define HAVE_METIS TRUE" in cfg, cfg
    assert "/* #undef HAVE_COLAMD */" in cfg, cfg
    assert "/* #undef XSDK_INDEX_SIZE */" in cfg, cfg
    assert "#cmakedefine" not in cfg, "the template was copied, not expanded"

    metis = (root / "Binaries" / "METIS" / "include" / "metis.h").read_text()
    assert metis.startswith("#define IDXTYPEWIDTH 32\n#define REALTYPEWIDTH 64\n"), (
        "the width macros must be PREPENDED — the shipped header has them "
        "commented out and #errors without them")
    assert "//#define IDXTYPEWIDTH 32" in metis, "the source body is missing"


def test_a_generated_header_is_never_overwritten(tmp_path):
    """A build may have written its own; that one wins."""
    mod = _load(_tree(tmp_path))
    metis = mod.MYSTRAN_DIR / "Binaries" / "METIS" / "include" / "metis.h"
    metis.parent.mkdir(parents=True, exist_ok=True)
    metis.write_text("// written by a build\n")

    mod._materialize_generated_headers()

    assert metis.read_text() == "// written by a build\n"


def test_setup_generates_them_on_an_already_present_tree(tmp_path):
    """`setup()` must not skip them just because the sources are there."""
    mod = _load(_tree(tmp_path))
    root = mod.MYSTRAN_DIR

    assert mod.setup() is True

    assert (root / "submodules" / "superlu" / "SRC"
            / "superlu_config.h").is_file(), (
        'setup() reported success on an existing tree but generated nothing')
    assert (root / "Binaries" / "METIS" / "include" / "metis.h").is_file()


def test_the_setup_script_runs_even_when_the_corpus_is_present(tmp_path,
                                                              monkeypatch):
    """`run_setup_if_needed` must not skip on an existing corpus root.

    The script is what keeps a corpus usable (patches, timing constants,
    generated headers), and a tree can be present and incomplete at once.
    Skipping it made every such fix unreachable after the first download.
    """
    import sys

    sys.path.insert(0, str(_ROOT / "scripts_v2"))
    from edd import config as cfg_mod

    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "a.f").write_text("      END\n")
    script = tmp_path / "setup_x.py"
    script.write_text("print('ran')\n")

    called = []

    class _R:
        returncode = 0
        stdout = ""
        stderr = ""

    monkeypatch.setattr(cfg_mod, "resolve_script", lambda s, c: script)
    monkeypatch.setattr(cfg_mod.subprocess, "run",
                        lambda *a, **k: called.append(k.get("cwd")) or _R())

    cfg_mod.run_setup_if_needed({"setup_script": str(script),
                                 "corpus_root": str(corpus)})

    assert called, (
        'the setup script was not run although the corpus root exists — '
        'that is the guard that made the patches unreachable')


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
