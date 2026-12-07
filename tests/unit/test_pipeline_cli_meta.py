"""Unit tests for pipeline CLI meta-commands and error handling."""

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUN_PIPELINE = REPO_ROOT / "scripts_v2" / "run_pipeline.py"


def _run_cli(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(RUN_PIPELINE), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )


def test_version_flag(tmp_path: Path) -> None:
    import alforce

    res = _run_cli("--version", cwd=tmp_path)
    assert res.returncode == 0
    assert f"alforce {alforce.__version__}" in res.stdout


def test_status_default_work_dir(tmp_path: Path) -> None:
    res = _run_cli("--status", cwd=tmp_path)
    assert res.returncode == 0
    assert "Work directory: .f2c_output/.f2c_work" in res.stdout
    assert "Completed steps: (none)" in res.stdout


def test_clean_respects_output_dir(tmp_path: Path) -> None:
    custom_out = tmp_path / "custom_out"
    custom_work = custom_out / ".f2c_work"
    custom_work.mkdir(parents=True)
    (custom_out / "keep_me.cpp").write_text("// test", encoding="utf-8")

    unrelated_out = tmp_path / ".f2c_output"
    unrelated_out.mkdir()
    (unrelated_out / "keep.txt").write_text("stay", encoding="utf-8")

    res = _run_cli("--clean", "-o", str(custom_out), cwd=tmp_path)
    assert res.returncode == 0
    assert not custom_out.exists()
    assert unrelated_out.exists()


def test_missing_input_returns_clean_error(tmp_path: Path) -> None:
    res = _run_cli(cwd=tmp_path)
    assert res.returncode != 0
    assert "[ERROR]" in res.stderr
    assert "Traceback" not in res.stderr
