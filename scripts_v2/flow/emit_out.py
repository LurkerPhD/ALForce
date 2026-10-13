"""Run an executable, capture stdout (bytes) to a file. (forward flow: golden)

The Intel oneAPI environment is applied, for the same reason ``f2c_diff``
applies it: an ifort-linked executable cannot start without its runtime on
``LD_LIBRARY_PATH``, and an empty golden would make every test DIFF.
"""
import os
import pathlib
import subprocess
import sys

exe, out = sys.argv[1], pathlib.Path(sys.argv[2])
env = {**os.environ}
ivar = '/opt/intel/oneapi/setvars.sh'
if os.path.isfile(ivar):
    _r = subprocess.run(f"bash -c 'source {ivar} 2>/dev/null && env'",
                        shell=True, capture_output=True, text=True)
    for line in _r.stdout.splitlines():
        if '=' in line:
            k, v = line.split('=', 1)
            env[k] = v
out.parent.mkdir(parents=True, exist_ok=True)
r = subprocess.run([exe], capture_output=True, stdin=subprocess.DEVNULL, env=env)
out.write_bytes(r.stdout)
