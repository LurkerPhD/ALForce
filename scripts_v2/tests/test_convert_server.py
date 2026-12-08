"""Tests for the pre-warmed fork-zygote convert_server + convert.py flow."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import select
import subprocess
import sys

REPO = Path(__file__).resolve().parents[2]
CONVERT_PY = REPO / "scripts_v2" / "flow" / "convert.py"
SERVER_PY = REPO / "scripts_v2" / "flow" / "convert_server.py"
PIPELINE_PY = REPO / "scripts_v2" / "run_pipeline.py"

FIXTURES = [
    REPO / "tests" / "e2e_single" / "add_reals.f",
    REPO / "tests" / "e2e_single" / "gap_tbp_array_section_assumed_shape.f90",
    REPO / "tests" / "e2e_single" / "hello.f",
    REPO / "tests" / "e2e_single" / "do_loop.f",
]


def _run_convert(src: Path, root: Path, env: dict[str, str]) -> subprocess.CompletedProcess:
    work = root / src.stem / "work"
    out = work / "out"
    gen = root / src.stem / "gen"
    return subprocess.run(
        [
            sys.executable,
            str(CONVERT_PY),
            str(PIPELINE_PY),
            str(src),
            "--",
            str(work),
            str(out),
            str(gen),
            "gfortran",
        ],
        env=env,
        capture_output=True,
        text=True,
    )


def _start_server(sock_path: Path) -> subprocess.Popen:
    r_fd, w_fd = os.pipe()
    proc = subprocess.Popen(
        [
            sys.executable,
            str(SERVER_PY),
            "--socket",
            str(sock_path),
            "--ready-fd",
            str(w_fd),
        ],
        pass_fds=(w_fd,),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    os.close(w_fd)
    ready, _, _ = select.select([r_fd], [], [], 15.0)
    line = os.read(r_fd, 64) if ready else b""
    os.close(r_fd)
    assert line.startswith(b"OK"), f"server failed to start: {line!r}"
    return proc


def test_convert_server_concurrent_byte_identical_and_error_isolation(tmp_path):
    fixtures = [f for f in FIXTURES if f.exists()]
    assert len(fixtures) >= 2

    cold_dir = tmp_path / "cold"
    warm_dir = tmp_path / "warm"
    sock_path = tmp_path / "conv.sock"

    base_env = dict(os.environ)
    base_env.pop("F2C_CONVERT_SOCKET", None)

    for fx in fixtures:
        r = _run_convert(fx, cold_dir, base_env)
        assert r.returncode == 0, f"cold convert failed for {fx.name}: {r.stderr}"

    proc = _start_server(sock_path)
    try:
        warm_env = dict(base_env)
        warm_env["F2C_CONVERT_SOCKET"] = str(sock_path)

        with ThreadPoolExecutor(max_workers=len(fixtures)) as pool:
            warm_results = list(
                pool.map(lambda fx: _run_convert(fx, warm_dir, warm_env), fixtures)
            )
        for fx, res in zip(fixtures, warm_results):
            assert res.returncode == 0, f"warm convert failed for {fx.name}: {res.stderr}"
            assert (warm_dir / fx.stem / "work" / "pipeline.log").is_file()
            for ext in (".cpp", ".h"):
                cold_bytes = (cold_dir / fx.stem / "gen" / f"{fx.stem}{ext}").read_bytes()
                warm_bytes = (warm_dir / fx.stem / "gen" / f"{fx.stem}{ext}").read_bytes()
                assert warm_bytes == cold_bytes, f"mismatch on {fx.stem}{ext}"

        bad_src = tmp_path / "does_not_exist_source.f90"
        bad_res = _run_convert(bad_src, warm_dir, warm_env)
        assert bad_res.returncode != 0

        # Server must remain healthy after a failing request.
        after_dir = tmp_path / "after"
        ok_res = _run_convert(fixtures[0], after_dir, warm_env)
        assert ok_res.returncode == 0, ok_res.stderr
        assert (
            after_dir / fixtures[0].stem / "gen" / f"{fixtures[0].stem}.cpp"
        ).read_bytes() == (
            cold_dir / fixtures[0].stem / "gen" / f"{fixtures[0].stem}.cpp"
        ).read_bytes()
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        if proc.stderr:
            proc.stderr.close()


def test_convert_falls_back_when_socket_missing(tmp_path):
    fx = FIXTURES[0]
    env = dict(os.environ)
    env["F2C_CONVERT_SOCKET"] = str(tmp_path / "does_not_exist.sock")
    res = _run_convert(fx, tmp_path / "fallback", env)
    assert res.returncode == 0, res.stderr
    assert (tmp_path / "fallback" / fx.stem / "gen" / f"{fx.stem}.cpp").is_file()


def test_convert_multifile_bypasses_server(tmp_path):
    import socket
    import tempfile
    import threading

    mod_a = tmp_path / "mod_a.f90"
    main_a = tmp_path / "main_a.f90"
    mod_a.write_text("module mod_a\n  integer, parameter :: k = 7\nend module mod_a\n")
    main_a.write_text("program p\n  use mod_a\n  print *, k\nend program p\n")

    with tempfile.TemporaryDirectory(prefix="f2c_") as sock_dir:
        sock_path = Path(sock_dir) / "t.sock"
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_path))
        srv.listen(4)
        srv.settimeout(0.1)

        stop_event = threading.Event()
        connected = False

        def _accept_loop():
            nonlocal connected
            while not stop_event.is_set():
                try:
                    conn, _ = srv.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                connected = True
                conn.close()

        t = threading.Thread(target=_accept_loop, daemon=True)
        t.start()
        try:
            work = tmp_path / "multi" / "work"
            out = work / "out"
            gen = tmp_path / "multi" / "gen"
            env = dict(os.environ)
            env["F2C_CONVERT_SOCKET"] = str(sock_path)
            res = subprocess.run(
                [
                    sys.executable,
                    str(CONVERT_PY),
                    str(PIPELINE_PY),
                    str(mod_a),
                    str(main_a),
                    "--",
                    str(work),
                    str(out),
                    str(gen),
                    "gfortran",
                ],
                env=env,
                capture_output=True,
                text=True,
            )
            assert res.returncode == 0, res.stderr
            assert (gen / "mod_a.cpp").is_file()
            assert (gen / "main_a.cpp").is_file()
            assert not connected, "multi-file convert unexpectedly connected to F2C_CONVERT_SOCKET"
        finally:
            stop_event.set()
            t.join(timeout=2)
            srv.close()
