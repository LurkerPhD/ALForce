"""ctest entry: exit 0 iff the verdict artifact says PASS."""
import sys
import pathlib
v = pathlib.Path(sys.argv[1])
if v.exists() and v.read_text().strip() == "PASS":
    sys.exit(0)
log_path = v.with_name("verdict.log")
if log_path.is_file():
    sys.stderr.write(log_path.read_text(encoding="utf-8", errors="replace"))
sys.exit(1)
