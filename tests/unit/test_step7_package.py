"""Step 7 packages the generated-file inventory into a JSON report."""

import json
import runpy
import sys
from datetime import datetime, timedelta

import pytest

from alforce.pipeline_utils import PipelineError
from alforce.steps import step7_package


def test_package_cli_writes_the_report_to_the_work_directory(tmp_path, monkeypatch, capsys):
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    output_dir = tmp_path / "generated"
    inventory = {"files": [{"path": "a.cpp"}, {"path": "b.cpp"}]}
    (work_dir / "generate.json").write_text(json.dumps(inventory))
    monkeypatch.setattr(sys, "argv", [
        "step7_package.py", "--work-dir", str(work_dir),
        "--output-dir", str(output_dir), "--force",
    ])

    runpy.run_path(step7_package.__file__, run_name="__main__")

    report_path = work_dir / "f2c_report.json"
    report = json.loads(report_path.read_text())
    assert report["summary"] == {
        "total_files": 2, "converted": 2, "failed": 0, "warnings": 0,
    }
    assert datetime.fromisoformat(report["timestamp"]).utcoffset() == timedelta(0)
    assert capsys.readouterr().out.splitlines() == [
        f"Packaging complete. Report: {report_path}",
        f"Output directory: {output_dir}/",
    ]


def test_package_reports_missing_inventory_without_writing_a_report(tmp_path):
    with pytest.raises(PipelineError, match=r"Missing intermediate file: .*generate\.json"):
        step7_package.run_package(str(tmp_path))

    assert not (tmp_path / "f2c_report.json").exists()
