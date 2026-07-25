"""
Analysis passes — MIGRATION COMPLETE.

Each pass now lives in its own file under ``src/passes/``:
  - CommonLayoutPass    → ``common_layout.py``
  - FormatCollectorPass → ``format_collector.py``
  - CrossFileMapPass    → ``cross_file_map.py``
  - CharLenPass         → ``char_len.py``
  - CallArgCountPass    → ``call_arg_count.py``

Import directly from those files or from ``src.passes`` (``__init__.py``
re-exports them).  This module is kept as a stub to prevent import errors
in any remaining stale references — it will be removed in a future cleanup.
"""
