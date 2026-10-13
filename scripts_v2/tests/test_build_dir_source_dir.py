"""A build dir configured from a moved source dir must be rebuilt, not reused.

CMake bakes the source path into CMakeCache.txt (``CMAKE_HOME_DIRECTORY``) and
REFUSES to configure a cache generated from a different one:

    CMake Error: The source ".../flow/CMakeLists.txt" does not match the source
    ".../flow_v2/CMakeLists.txt" used to generate cache.

So after a source-directory rename every existing build dir is unconfigurable,
and reconfiguring in place cannot repair it — the dir must be wiped.  That is
exactly what happened when flow_v2 was renamed to flow: all four configs died
at the first `test.py run` with "cmake configure failed".  ``_foreign_source``
is the check that catches it, and it must return the stale path (so the caller
wipes the dir) rather than ``None``.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flow import run as fr  # noqa: E402


def _cache(bd: Path, home: str) -> Path:
    bd.mkdir(parents=True, exist_ok=True)
    (bd / 'CMakeCache.txt').write_text(
        'CMAKE_BUILD_TYPE:STRING=Release\n'
        f'CMAKE_HOME_DIRECTORY:INTERNAL={home}\n', encoding='utf-8')
    return bd


def test_fresh_dir_is_not_foreign(tmp_path):
    """No cache -> nothing to detect (the dir will just be configured)."""
    assert fr._foreign_source(tmp_path / 'b1') is None


def test_dir_from_this_source_is_not_foreign(tmp_path):
    bd = _cache(tmp_path / 'b2', str(fr.HERE))
    assert fr._foreign_source(bd) is None


def test_dir_from_a_moved_source_is_foreign(tmp_path):
    """The regression: a dir built from flow_v2 must be reported as foreign."""
    bd = _cache(tmp_path / 'b3', '/home/lurker/deepf2c/scripts_v2/flow_v2')
    assert fr._foreign_source(bd) == '/home/lurker/deepf2c/scripts_v2/flow_v2'
