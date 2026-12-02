#!/usr/bin/env python3
"""
Entry point for the alforce command-line tool.

Sets up PYTHONPATH so that ``src.*`` imports work without per-file
``sys.path.insert`` hacks (see architecture audit H-2).
"""
import sys
import os

# Add project root to sys.path ONCE — all src/ modules inherit this.
# realpath resolves symlink invocations (e.g. tests/run_pipeline.py) so the
# project root is derived from the script's true location, not the symlink path.
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from src.pipeline import main  # noqa: E402  (must follow the sys.path setup above)

if __name__ == "__main__":
    import atexit
    import logging

    exit_code = 0
    try:
        main()
    except SystemExit as exc:
        if isinstance(exc.code, int):
            exit_code = exc.code
        elif exc.code is not None:
            print(exc.code, file=sys.stderr)
            exit_code = 1
    atexit._run_exitfuncs()
    logging.shutdown()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(exit_code)
