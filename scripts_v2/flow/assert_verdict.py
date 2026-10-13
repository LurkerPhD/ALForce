"""ctest entry: exit 0 iff the verdict artifact says PASS."""
import sys
import pathlib
v = pathlib.Path(sys.argv[1])
sys.exit(0 if v.exists() and v.read_text().strip() == "PASS" else 1)
