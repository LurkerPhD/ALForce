# gap_close_fortran_unit — C++ CLOSE cannot release a unit opened by the
# gfortran runtime, so a following Fortran OPEN of the same unit fails
# with IOSTAT=5002 (gfortran already_open / "Cannot change STATUS").
#
# Extracted from benchmarks/NASTRAN-95/source/mds/dsclos.f.
# Prod cycle: dsclos  Failure: DIFF
#   D01-00-0A: "FATAL ERROR IN DSOPFF, UNABLE TO OPEN UNIT= 8 IOSTAT= 5002"
#   (retried 3x).  Reverting dsclos to .f makes D01-00-0A PASS.
#
# Why multi-file: the defect only shows in a mixed build — the Fortran
# driver opens unit 8 (libgfortran owns the connection), the converted
# C++ GAPCLOS runs f2c::close(8), and a second Fortran OPEN(8) then
# fails.  driver.f must stay Fortran (entry point), gapclos.f is the
# converted unit (f2c_convert.txt).
#
# Root cause: deepf2c lowers Fortran CLOSE to f2c::close() →
# UnitManager::close_unit(), which only knows units the C++ side itself
# opened.  A unit opened by the Fortran runtime (STATUS='NEW' in
# DSOCFF) is invisible to the UnitManager, so close is a silent no-op.
# The Fortran connection survives, and the next Fortran OPEN on the
# same unit goes through libgfortran's already_open() path, which
# rejects the changed STATUS (NEW→OLD vs UNKNOWN) with IOSTAT=5002.
#
# Pure Fortran run:    REOPEN IS= 0            (CLOSE works)
# Mixed (C++) run:     REOPEN ERR IS= 5002     (close was a no-op)
