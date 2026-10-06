"""Unit tests for ``log.install_tee`` fd redirection.

``install_tee`` must capture *subprocess* output, not just Python-level
``sys.stdout`` writes.  The tdd_loop subprocess spawned by edd_loop
inherits the real fds 1/2; without redirecting those fds, its VERIFY
FAIL / FAIL lines bypass the tee and are lost — the "red FAIL missing
from the log" bug.
"""
import subprocess
import sys
from pathlib import Path

SCRIPTS_V2 = str(Path(__file__).resolve().parents[1])
REPO_ROOT = str(Path(__file__).resolve().parents[2])


def test_install_tee_captures_subprocess_output(tmp_path):
    log_path = tmp_path / 'sub.log'
    # In a child process: install_tee, then spawn a grandchild that prints
    # to stdout.  Both the grandchild's output (raw fd 1) and the parent's
    # sys.stdout.write (the tee's console+file legs) must land in the log.
    script = (
        "import subprocess, sys\n"
        "from pathlib import Path\n"
        f"sys.path.insert(0, {REPO_ROOT!r})\n"
        "import scripts_v2  # bootstraps the ALCorpora submodule path\n"
        "from alcorpora.verify import log\n"
        f"log.install_tee(Path({str(log_path)!r}))\n"
        "subprocess.run([sys.executable, '-c', "
        "'import sys; sys.stdout.write(\"CHILD_MARKER\\\\n\")'], check=True)\n"
        "sys.stdout.write('PARENT_MARKER\\n')\n"
        "sys.stdout.flush()\n"
    )
    subprocess.run([sys.executable, '-c', script], check=True,
                   cwd=SCRIPTS_V2)
    content = log_path.read_text(encoding='utf-8')
    assert 'CHILD_MARKER' in content   # grandchild output via fd 1
    assert 'PARENT_MARKER' in content  # parent tee writes the file leg
