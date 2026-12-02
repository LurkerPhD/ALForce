"""Fork worker budget for bound-lowering must fit copy-on-write dirtying in RAM."""

from __future__ import annotations

from src.lowering.bound_unit import _fork_jobs_for_memory

GIB = 1024 * 1024  # KiB per GiB


def test_small_heap_uses_cpu_cap() -> None:
    jobs = _fork_jobs_for_memory(
        99, cpu_count=24, vm_rss_kb=500 * 1024, mem_available_kb=48 * GIB)
    assert jobs == 8


def test_lapack_scale_heap_shrinks_workers() -> None:
    jobs = _fork_jobs_for_memory(
        3305, cpu_count=24, vm_rss_kb=18 * GIB, mem_available_kb=35 * GIB)
    assert 1 <= jobs <= 2


def test_tight_memory_falls_back_to_one_job() -> None:
    jobs = _fork_jobs_for_memory(
        3305, cpu_count=24, vm_rss_kb=18 * GIB, mem_available_kb=6 * GIB)
    assert jobs == 1


def test_unknown_memory_keeps_cpu_cap() -> None:
    jobs = _fork_jobs_for_memory(
        50, cpu_count=4, vm_rss_kb=None, mem_available_kb=None)
    assert jobs == 4
