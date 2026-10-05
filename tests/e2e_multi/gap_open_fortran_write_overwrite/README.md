# gap_open_fortran_write_overwrite — C++ OPEN + Fortran WRITE overwrites the file
#
# Extracted from benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90 (FILE_OPEN) +
# MAIN/MYSTRAN_FILES.f90 (Fortran WRITE(F06, ...) after FILE_OPEN).
# Prod cycle: UTIL/FILE_OPEN  Failure: DIFF
#   103_one_subcase.bdf, 21 diffs — F06 file is garbage: the STIME /
#   "MYSTRAN Version" header written by FILE_OPEN is missing and the file
#   body contains null-byte holes.
#
# Why multi-file: the defect only shows in a mixed build — the converted
# C++ OPEN_WRITE_FILE opens unit 8 via f2c::open, and the Fortran driver
# then WRITEs to the same unit.  driver.f must stay Fortran (entry point),
# open_file.f90 is the converted unit (f2c_convert.txt).
#
# Root cause: alforce lowers Fortran OPEN to f2c::open() →
# UnitManager::open_unit(), which opens the file with its own FILE* and
# THEN registers a SECOND connection with libgfortran
# (register_with_fortran_runtime → _gfortran_st_open).  The two runtimes
# now own INDEPENDENT file descriptors with INDEPENDENT file offsets:
#   - the C++ WRITE lands on the f2c fd (with ftruncate to the written
#     length), then
#   - the Fortran WRITE starts from offset 0 on the gfortran fd and
#     overwrites the C++ data (verified via strace: write(5, STIME) then
#     write(6, ...) from offset 0 + ftruncate(5, ...) leaves only the
#     Fortran-side bytes in the file).
# In production MYSTRAN_FILES.f90 (still Fortran) calls the converted
# FILE_OPEN for the F06 output file, then keeps WRITE(F06, ...)ing — the
# F06 header written by FILE_OPEN is clobbered and the file is truncated
# into a null-byte hole (ftruncate after the Fortran write).
#
# Pure Fortran run:    file = "FIRST LINE FROM CXX" + "SECOND LINE FROM
#                      FORTRAN"; stdout prints both lines.
# Mixed (C++) run:     file contains only the Fortran line; stdout prints
#                      one line → DIFF.
