"""Tests for flow/run.py infrastructure failure reporting and compiler auto-detection."""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import runner  # noqa: E402
from flow import run as fr  # noqa: E402


def test_run_config_returns_build_fail_on_cmake_configure_failure(tmp_path, monkeypatch):
    bd = tmp_path / "build"
    monkeypatch.setattr(fr, "build_dir", lambda fc, int8, tests_root=None: bd)
    monkeypatch.setattr(fr, "_foreign_source", lambda _bd: None)
    monkeypatch.setattr(fr, "_registered", lambda _bd: [])
    monkeypatch.setattr(fr, "_cmake_fingerprint", lambda *_a, **_k: "fp")
    monkeypatch.setattr(runner, "intel_env", lambda: {"PATH": "/usr/bin"})
    monkeypatch.setattr(fr, "_blacklist", lambda: {"gfortran": [], "ifort": [], "i4": [], "i8": [], "common": []})

    def fake_run(cmd, env=None):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="cmake error")

    monkeypatch.setattr(fr, "_run", fake_run)
    res = fr.run_config("gfortran", False, None, tests_root=tmp_path)
    assert len(res) == 1
    assert res[0].test == "__infra__:gfortran i4"
    assert res[0].status == runner.BUILD_FAIL
    assert "cmake configure failed" in res[0].detail


def test_run_config_returns_build_fail_on_unattributed_ninja_failure(tmp_path, monkeypatch):
    bd = tmp_path / "build"
    monkeypatch.setattr(fr, "build_dir", lambda fc, int8, tests_root=None: bd)
    monkeypatch.setattr(fr, "_foreign_source", lambda _bd: None)
    monkeypatch.setattr(fr, "_registered", lambda _bd: ["alpha"])
    monkeypatch.setattr(fr, "_cmake_fingerprint", lambda *_a, **_k: "fp")
    monkeypatch.setattr(fr, "_failed_stages", lambda *_a, **_k: {})
    monkeypatch.setattr(runner, "intel_env", lambda: {"PATH": "/usr/bin"})
    monkeypatch.setattr(fr, "_blacklist", lambda: {"gfortran": [], "ifort": [], "i4": [], "i8": [], "common": []})

    def fake_run(cmd, env=None):
        if cmd[0] == "cmake":
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="ninja assertion")

    monkeypatch.setattr(fr, "_run", fake_run)
    res = fr.run_config("gfortran", False, None, tests_root=tmp_path)
    assert len(res) == 1
    assert res[0].test == "__infra__:gfortran i4"
    assert res[0].status == runner.BUILD_FAIL
    assert "ninja build failed" in res[0].detail


def test_main_returns_nonzero_and_skips_sync_on_infra_failure(monkeypatch):
    synced = []
    monkeypatch.setattr(sys, "argv", ["flow", "--fc", "gfortran", "-i", "4"])
    monkeypatch.setattr(
        fr,
        "run_all",
        lambda *_a, **_k: [
            runner.RunResult(
                test="__infra__:gfortran i4",
                fc="gfortran",
                int8=False,
                status=runner.BUILD_FAIL,
                detail="cmake configure failed",
            )
        ],
    )
    monkeypatch.setattr(fr.verify, "sync_todo_v2_from_results", lambda r: synced.append(r))
    assert fr.main() == 1
    assert synced == []


def test_main_returns_zero_when_all_pass_or_skip(monkeypatch):
    synced = []
    monkeypatch.setattr(sys, "argv", ["flow", "--fc", "gfortran", "-i", "4"])
    monkeypatch.setattr(
        fr,
        "run_all",
        lambda *_a, **_k: [
            runner.RunResult(test="a", fc="gfortran", int8=False, status=runner.PASS),
            runner.RunResult(test="b", fc="gfortran", int8=False, status=runner.SKIP),
        ],
    )
    monkeypatch.setattr(fr.verify, "sync_todo_v2_from_results", lambda r: synced.append(r))
    assert fr.main() == 0
    assert len(synced) == 1


def test_run_all_autodetects_installed_compilers(tmp_path, monkeypatch):
    called_fcs = []
    monkeypatch.setattr(runner, "discover_tests", lambda: ["t1"])
    monkeypatch.setattr(runner, "classify_test", lambda _t: "e2e_single")
    monkeypatch.setattr(runner, "intel_env", lambda: {"PATH": "/usr/bin"})
    monkeypatch.setattr(fr.shutil, "which", lambda name, path=None: "/usr/bin/gfortran" if name == "gfortran" else None)

    def fake_run_config(fc, int8, partial, cc="g++", tests_root=None):
        called_fcs.append((fc, int8))
        return [runner.RunResult(test="t1", fc=fc, int8=int8, status=runner.PASS)]

    monkeypatch.setattr(fr, "run_config", fake_run_config)
    fr.run_all(["t1"], fc=None, int8=4, tests_root=tmp_path)
    assert called_fcs == [("gfortran", False)]
