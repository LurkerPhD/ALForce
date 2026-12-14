"""Independent prima example programs each compile their own calfun_mod."""

import json
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("separate", [True, False])
def test_same_module_name_in_distinct_module_directories(tmp_path, separate):
    commands = []
    for name, value in (("first", 17), ("second", 29)):
        source = tmp_path / f"{name}.f90"
        source.write_text(f"""module example
  integer, parameter :: {name}_value = {value}
end module
program {name}
  use example, only: {name}_value
  implicit none
  print *, {name}_value
end program
""")
        directory = name if separate else "shared"
        commands.append(dict(directory=str(tmp_path), file=str(source),
                             command=f"gfortran -J{directory} -c {source.name}"))
    database = tmp_path / "commands.json"
    database.write_text(json.dumps(commands))
    out = tmp_path / "out"
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parents[2] / "scripts_v2/run_pipeline.py"),
         "--compile-commands", str(database), "--to-step", "transpile", "-o", str(out),
         *(item["file"] for item in commands)],
        capture_output=True, text=True, check=True,
    )
    log = result.stdout + result.stderr
    if separate:
        assert "Generated 2 file(s), 0 error(s)" in log, log
        assert ", 17" in (out / "first.cpp").read_text()
        assert ", 29" in (out / "second.cpp").read_text()
    else:
        assert "duplicate MODULE 'example'" in log
