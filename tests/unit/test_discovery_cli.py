"""Standalone discovery resolves input sources and records their build facts."""

import hashlib
import json
import runpy
import sys

import pytest

from alforce.pipeline_utils import ConfigError
from alforce.steps import step1_discover


def test_discover_cli_loads_legacy_input_and_keeps_the_database_format_override(tmp_path, monkeypatch):
    source = tmp_path / "checkout" / "legacy.f"
    source.parent.mkdir()
    source.write_text("subroutine legacy\nend\n")
    override = tmp_path / "checkout" / "fixed.f90"
    override.write_text("      END\n")
    config = tmp_path / "project.json"
    config.write_text(json.dumps({"f": [str(source), str(override)]}))
    protocol = tmp_path / "protocol.json"
    protocol.write_text(json.dumps({"compile_commands": [
        {"directory": "${TREE}", "file": "${CORPUS}/legacy.f", "arguments": [
            "gfortran", "-ffree-form", "-DDEBUG=1",
        ]},
        {"directory": "${TREE}", "file": "${CORPUS}/fixed.f90", "arguments": [
            "gfortran", "-ffixed-form",
        ]},
    ]}))
    work = tmp_path / "work"
    monkeypatch.setattr(sys, "argv", [
        "step1_discover.py", "--work-dir", str(work), "--config", str(config),
        "--compile-commands", str(protocol), "--compile-commands-tree-root", str(tmp_path / "obj"),
        "--compile-commands-corpus-root", str(source.parent), "--force",
    ])

    runpy.run_path(step1_discover.__file__, run_name="__main__")

    manifest = json.loads((work / "manifest.json").read_text())
    assert manifest["step"] == "discover" and manifest["total_count"] == 2
    assert manifest["config"] == {
        "paths_input": [str(source), str(override)], "json_config_file": str(config),
    }
    entries = {item["abs_path"]: item for item in manifest["files"]}
    entry = entries[str(source)]
    assert entry["format"] == "free" and entry["flags"]["fixed_format"] is False
    assert entries[str(override)]["format"] == "fixed"
    assert entry["sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert entry["size_bytes"] == source.stat().st_size
    (candidate,) = entry["external_macro_candidate_sets"]
    assert candidate["operations"] == ["-DDEBUG=1"]
    assert candidate["candidate_source_path"] == str(protocol)


def test_discover_explicit_paths_take_precedence_over_config_paths(tmp_path):
    source = tmp_path / "actual.f90"
    source.touch()
    ignored = tmp_path / "configured.f"
    ignored.touch()
    config = tmp_path / "project.json"
    config.write_text(json.dumps({"paths_input": [str(ignored)]}))

    configured = step1_discover.run_discover(str(tmp_path), config_path=str(config))
    assert [entry["path"] for entry in configured["files"]] == [str(ignored)]
    explicit = step1_discover.run_discover(str(tmp_path), [str(source)], config_path=str(config))
    (entry,) = explicit["files"]
    assert entry["path"] == str(source) and entry["format"] == "free"
    assert "flags" not in entry


def test_discover_requires_input_paths_before_writing_manifest(tmp_path):
    with pytest.raises(ConfigError, match="No input paths specified"):
        step1_discover.run_discover(str(tmp_path))
    assert not (tmp_path / "manifest.json").exists()


@pytest.mark.parametrize("operations", [["-DOK"], ("-DOK", 17)])
def test_discover_rejects_malformed_macro_candidates(tmp_path, monkeypatch, operations):
    source = tmp_path / "unit.f90"
    source.touch()

    def invalid_candidates(path, **roots):
        return {}, {str(source): ({"operations": operations},)}

    monkeypatch.setattr(step1_discover, "compile_command_maps", invalid_candidates)
    with pytest.raises(ValueError, match="malformed compile-command macro candidate set"):
        step1_discover.run_discover(str(tmp_path), [str(source)], compile_commands="compile.json")
    assert not (tmp_path / "manifest.json").exists()
