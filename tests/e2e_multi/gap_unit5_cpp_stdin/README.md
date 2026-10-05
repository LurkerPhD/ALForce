# gap_unit5_cpp_stdin — READ on unit 5 in converted C++ reads stdin, not the
# file opened by the (unconverted) Fortran main program.
#
# NASTRAN-95 mixed build (baseline.log) fails with
#   "USER FATAL MESSAGE 74, EOF ENCOUNTERED ON UNIT 5 ... IN SUBROUTINE NASCAR"
# because:
#   1. Main program `nastran.f90` (always Fortran) opens unit 5 on the .inp
#      file through the gfortran runtime: OPEN(UNIT=5, FILE=inpnm, STATUS="OLD")
#   2. Converted subroutines (semint→nascar→xread→ffread) run READ(5,...).
#      alforce's runtime `UnitManager::init_defaults()` pre-wires unit 5 to
#      stdin (src/runtime/unit_manager.h) and — unlike unit 6, which has
#      `_sync_fortran_stdout()` — there is no sync for unit 5, so the C++ side
#      never sees the gfortran-opened file.
#   3. stdin is DEVNULL under the benchmark/test harness → immediate EOF →
#      FATAL 74 on the first input read.
#
# This multi-file test reproduces the exact cross-language structure with a
# 2-file minimum: Fortran main (not converted) + one converted subroutine
# doing READ(5,...).  The all-Fortran build reads cards.txt and PASSes;
# the mixed build reads stdin and FAILs/DIFFs.
