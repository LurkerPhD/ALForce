"""Atomic flow modules.  Importing this package registers every module in
``edd.mod.MODULES``.  Add a new module = new file/functions + register.
"""
from . import tdd_mods  # noqa: F401
from . import error_to_test_mods  # noqa: F401
from . import edd_mods  # noqa: F401
from . import bisect_mods  # noqa: F401
