"""
Pass dependency metadata guard tests.

Enforces the LLVM-style contract that every ctx field a pass reads is
declared in ``requires`` (or ``produces`` for self-produced fields), and
that the pipeline hard-fails on unmet dependencies instead of running with
silent warnings.
"""

import ast
import pathlib

from alforce.passes.infrastructure import (
    Pass, PassContext, PassPipeline, PassResult,
)


SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "alforce" / "passes"

# Config/flag fields that are intentionally not declared per-pass.
WHITELIST = {
    "int_width", "real_width", "fortran_compiler", "name_suffix",
    "fno_automatic", "source_map", "work_dir", "output_dir", "tree_roots",
    "generated_output_dirs", "file_flags", "mod_dirs", "mod_out_dir",
    "preloaded_f2cmod_paths", "session_has_program_override",
    "external_module_loader", "external_module_manifest",
    "allow_heuristic_module_scan", "module_scan_excluded_dirs",
}


def _literal_set(node) -> set:
    """Extract a frozenset of string literals from ``{...}``."""
    if isinstance(node, ast.Set):
        return {elt.value for elt in node.elts if isinstance(elt, ast.Constant)}
    return set()


def _pass_metadata(cls: ast.ClassDef):
    """Return (requires, produces) declared on a Pass subclass."""
    requires, produces = set(), set()
    for stmt in cls.body:
        if isinstance(stmt, (ast.AnnAssign, ast.Assign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            for t in targets:
                if isinstance(t, ast.Name) and t.id == "requires":
                    requires |= _literal_set(stmt.value)
                if isinstance(t, ast.Name) and t.id == "produces":
                    produces |= _literal_set(stmt.value)
    return requires, produces


def _ctx_reads(cls: ast.ClassDef) -> dict:
    """Count ``ctx.<attr>`` / ``ctx_pass.<attr>`` / ``self._ctx.<attr>`` reads.

    Passes that stash the context on ``self._ctx`` in ``run()`` (e.g.
    ExprTypeResolutionPass) must declare those fields in ``requires`` too —
    otherwise a new ctx-field read slips past the LLVM-style dependency
    contract (this is how ``module_rename_map`` leaked into
    expr_type_resolution without a requires entry).
    """
    reads = {}
    for node in ast.walk(cls):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                and node.value.id in ("ctx", "ctx_pass"):
            if not node.attr.startswith("_"):
                reads[node.attr] = reads.get(node.attr, 0) + 1
        elif isinstance(node, ast.Attribute) \
                and isinstance(node.value, ast.Attribute) \
                and isinstance(node.value.value, ast.Name) \
                and node.value.value.id == "self" \
                and node.value.attr == "_ctx":
            if not node.attr.startswith("_"):
                reads[node.attr] = reads.get(node.attr, 0) + 1
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
            and not node.args[1].value.startswith("_")
        ):
            target = node.args[0]
            is_ctx_target = (
                (isinstance(target, ast.Name) and target.id in ("ctx", "ctx_pass"))
                or (
                    isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id == "self"
                    and target.attr == "_ctx"
                )
            )
            if is_ctx_target:
                attr_name = node.args[1].value
                reads[attr_name] = reads.get(attr_name, 0) + 1
    return reads


def test_requires_covers_ctx_reads():
    """Every ctx field a pass reads is declared in requires/produces."""
    violations = []
    for pyfile in sorted(SRC.glob("*.py")):
        tree = ast.parse(pyfile.read_text())
        for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)]:
            if cls.name in ("PassPipeline", "Pass", "PassContext", "PassResult"):
                continue
            requires, produces = _pass_metadata(cls)
            reads = _ctx_reads(cls)
            uncovered = {a for a in reads
                         if a not in requires and a not in produces
                         and a not in WHITELIST}
            if uncovered:
                violations.append(
                    f"{pyfile.name} ({cls.name}): reads ctx fields not in "
                    f"requires/produces: {sorted(uncovered)}")
    assert not violations, (
        "Passes must declare every ctx field they read in requires (LLVM "
        "getAnalysis contract).  Violations:\n" + "\n".join(violations)
    )


def test_one_pass_per_file():
    """Every file under src/alforce/passes/ defines at most one Pass subclass."""
    violations = []
    for pyfile in sorted(SRC.glob("*.py")):
        tree = ast.parse(pyfile.read_text(encoding="utf-8"), filename=str(pyfile))
        pass_classes = []
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            bases = [ast.unparse(b) for b in node.bases]
            if any(b == "Pass" or b.endswith(".Pass") for b in bases):
                pass_classes.append(node.name)
        if len(pass_classes) > 1:
            violations.append(f"{pyfile.name}: {pass_classes}")
    assert not violations, (
        "Each file in src/alforce/passes/ must contain at most one Pass subclass.  "
        "Violations:\n" + "\n".join(violations)
    )


def _make_requiring_pass(name: str, requires) -> Pass:
    class _P(Pass):
        def run(self, ctx, input_data):
            return PassResult.success(input_data)

    _P.name = name
    _P.requires = requires
    _P.produces = set()
    return _P()


def test_pipeline_hard_fails_on_unmet_dependency():
    """A non-optional pass with an unproduced requires fails the pipeline."""
    pipeline = PassPipeline([_make_requiring_pass("needy", {"never_produced"})])
    result = pipeline.run(PassContext(), {"parse_result": {}})
    assert not result.ok
    assert result.diagnostics is not None
    assert result.diagnostics.has_errors
    rendered = str(result.diagnostics.report())
    assert "needy" in rendered and "never_produced" in rendered


def test_pipeline_hard_fails_on_invalid_pipeline_definition():
    """A requires field with no producer anywhere is a fatal definition error."""
    pipeline = PassPipeline([
        _make_requiring_pass("consumer", {"no_producer_at_all"}),
    ])
    result = pipeline.run(PassContext(), {"parse_result": {}})
    assert not result.ok
    assert result.diagnostics.has_errors
    assert "no_producer_at_all" in str(result.diagnostics.report())
