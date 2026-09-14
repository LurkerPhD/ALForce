"""The conversion must run with the same code-generation flags the
reference build used.

R28-9.  -finit-local-zero changes whether a local array declaration
initializes storage, so a corpus built with it must be CONVERTED with it
-- exactly as -fno-automatic already is.  A project declares its
reference flags once (``build_script`` → ``_get_flags``); the harness that
drives the conversion must derive the pipeline's flags from that same
authority instead of hard-coding its own list.  Hard-coded lists already
drifted: only NASTRAN's reference build passes -finit-local-zero, yet
naively adding it everywhere would make the other two corpora (whose
reference gfortran zeroes nothing) diverge from their references.

Pinned:
  1. -finit-local-zero is a per-project property read from the project's
     own reference flags;
  2. conversion derives it from that authority, not from a local list;
  3. a project whose reference flags omit the option does not get it.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

PROJECT_CONFIGS = sorted(ROOT.glob("f2c_*.json"))


def _load_build_module(json_path: Path):
    """Import the module a project config names as its reference builder."""
    import json
    cfg = json.loads(json_path.read_text())
    rel = cfg["build_script"]
    path = ROOT / rel
    assert path.exists(), f"{json_path.name}: build_script {rel} not found"
    spec = importlib.util.spec_from_file_location(
        f"_projcfg_{path.stem}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("cfg", PROJECT_CONFIGS, ids=lambda p: p.stem)
def test_project_declares_its_codegen_conversion_flags(cfg: Path):
    """Every project exposes the codegen flags of its reference build."""
    mod = _load_build_module(cfg)
    assert hasattr(mod, "codegen_conversion_flags"), (
        f"{cfg.name}: {mod.__name__} does not derive the conversion's "
        "code-generation flags from its own reference flags — a second "
        "hand-written list is exactly how the two drift apart")
    flags = mod.codegen_conversion_flags()
    assert isinstance(flags, list) and all(isinstance(f, str) for f in flags)


def test_nastran_reference_needs_finit_local_zero():
    """The one project that builds its reference with the flag must
    convert with it; -fno-automatic is the precedent for the mapping."""
    mod = _load_build_module(ROOT / "f2c_nastran95.json")
    flags = mod.codegen_conversion_flags()
    assert "--finit-local-zero" in flags and "--fno-automatic" in flags


def test_projects_without_the_flag_do_not_get_it():
    """MYSTRAN and LAPACK references do not pass -finit-local-zero, so
    their conversion must not either — their locals are uninitialized in
    the reference and zeroing them would diverge from it."""
    for name in ("f2c_mystran.json", "f2c_lapack.json"):
        mod = _load_build_module(ROOT / name)
        flags = mod.codegen_conversion_flags()
        assert "--finit-local-zero" not in flags, (
            f"{name}: conversion would zero-init locals, but this corpus's "
            "reference gfortran build does not")
        assert "--fno-automatic" in flags


# ── every loader that feeds the pipeline must apply them ────────────
#
# A derived flag is only worth anything if the loader that actually drives
# the conversion applies it.  There are two — the skills' convert_project
# and the edd gate's scripts_v2/edd/config — and they are separate code, so
# the authority being right says nothing about either.  Derived here from
# the loader list itself, not from a hand-written expectation per loader.

LOADERS = [
    ("convert_project", "load_project_config"),
    ("edd.config", "load_config"),
]


def _load_loader(name: str):
    """Import a project-config loader the way its own harness does.

    ``edd.config`` is a package module whose relative imports only resolve
    under its package name, so the two loaders are imported by module name
    rather than by file path.  ``scripts_v2/edd/__init__.py`` puts the
    skills' convert scripts on sys.path, which is what makes the first
    one importable here at all.
    """
    sys.path.insert(0, str(ROOT / "scripts_v2"))
    sys.path.insert(0, str(ROOT / ".github" / "skills" / "convert" / "scripts"))
    sys.path.insert(0, str(ROOT))
    import importlib as _il
    return _il.import_module(name)


@pytest.mark.parametrize("name,fn", LOADERS, ids=[e[0] for e in LOADERS])
def test_loader_applies_the_projects_codegen_flags(name, fn):
    """The flags the pipeline receives must carry the project's codegen
    flags — checked by loading the config the way the harness does."""
    mod = _load_loader(name)
    cfg_path = ROOT / "f2c_nastran95.json"
    cfg = getattr(mod, fn)(cfg_path)
    if isinstance(cfg, tuple):
        cfg = cfg[0]
    args = cfg.get("pipeline_args", [])
    assert "--fno-automatic" in args, (
        f"{name}.{fn}: dropped -fno-automatic from pipeline_args")
    assert "--finit-local-zero" in args, (
        f"{name}.{fn} does not apply the NASTRAN reference build's "
        "-finit-local-zero to the conversion; the reference zeroes its "
        "locals and the generated C++ would not:\n" + repr(args))


# ── every harness that compiles a reference AND converts must pair them ──
#
# The two loaders above are not the only consumers: a harness may invoke
# run_pipeline.py itself while compiling its own reference Fortran.  That
# is a second, structurally identical way for the pair to drift, and it is
# not covered by anything above — TEST 2 (test_perf.py) compiled its
# reference with -finit-local-zero and converted without it.

HARNESSES = [
    ("scripts_v2/test_perf.py", "FFLAGS", "CONVERT_FLAGS"),
    ("scripts_v2/util/verify_gap.sh", "FFLAGS", "CONVERT_FLAGS"),
]

_CODEGEN = {
    "-fno-automatic": "--fno-automatic",
    "-finit-local-zero": "--finit-local-zero",
}


@pytest.mark.parametrize("rel,fort_var,conv_var", HARNESSES,
                         ids=[h[0] for h in HARNESSES])
def test_harness_derives_conversion_flags_from_its_reference(
        rel, fort_var, conv_var):
    """The conversion flags must be DERIVED from the reference flags.

    Checked behaviourally for the Python harness (import it and read both
    lists) and textually for the shell one, where the derivation is a
    ``case`` over FFLAGS.  A literal check inside the invocation would miss
    the point: a derived list is the correct shape, and re-introducing a
    hand-written one is exactly how the pair drifts.
    """
    text = (ROOT / rel).read_text()
    assert "run_pipeline.py" in text, (
        f"{rel} no longer invokes the pipeline — update this list")

    if rel.endswith(".py"):
        import importlib.util as _ilu
        spec = _ilu.spec_from_file_location(f"_h_{Path(rel).stem}", ROOT / rel)
        mod = _ilu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        reference = " ".join(getattr(mod, fort_var))
        assert hasattr(mod, conv_var), (
            f"{rel} does not expose {conv_var}; the conversion flags must be "
            "derived from the reference flags rather than hand-listed")
        conversion = " ".join(getattr(mod, conv_var))
    else:
        # The reference flags are one assignment; the conversion flags are
        # assembled across several lines, so take every line naming them.
        reference = _shell_assignment(text, fort_var) or ""
        lines = [ln for ln in text.splitlines() if conv_var in ln]
        assert lines, (
            f"{rel} does not expose a {conv_var} list — the conversion "
            "flags must come from one place")
        conversion = "\n".join(lines)
        assert fort_var in conversion, (
            f"{rel}: {conv_var} never consults {fort_var}; restating the "
            "flags instead of deriving them is how the two drift apart")

    for fortran, pipeline in _CODEGEN.items():
        if fortran in reference:
            assert pipeline in conversion, (
                f"{rel} builds its reference with {fortran} but does not "
                f"apply {pipeline} to the conversion; the two builds "
                "diverge (R28-9)")


def _shell_assignment(text: str, name: str):
    """The RHS of a shell assignment ``name=...`` (None when absent)."""
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith(f"{name}="):
            return s[len(name) + 1:]
    return None
