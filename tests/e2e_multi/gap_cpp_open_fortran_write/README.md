# gap_cpp_open_fortran_write — C++ OPEN cannot be seen by the Fortran
# runtime, so a Fortran WRITE to the unit the C++ side opened fails.
#
# Extracted from benchmarks/NASTRAN-95/source/mds/dsocff.f (DSOCFF) +
# mds/dswrit.f (DSWRIT).
# Prod cycle: dsocff  Failure: DIFF
#   D01-00-0A: "ERROR ENCOUNTERED IN DSWRCC, UNIT= 8 RECORD= 1 STATUS= 5001"
#   (retried 3x).  Reverting dsocff to .f makes D01-00-0A PASS.
#
# Why multi-file: the defect only shows in a mixed build — the converted
# C++ GAPOPN opens unit 8 via f2c::open (the connection is owned by the
# C++ UnitManager), and the Fortran driver's WRITE(8, REC=1) then fails
# because libgfortran never sees that unit.  driver.f must stay Fortran
# (entry point), gapopn.f is the converted unit (f2c_convert.txt).
#
# This is the mirror image of gap_close_fortran_unit: there the unit was
# opened by the Fortran runtime and a C++ CLOSE was a no-op; here the
# unit is opened by C++ and the Fortran runtime cannot write to it.
#
# Root cause: alforce lowers Fortran OPEN to f2c::open() →
# UnitManager::open_unit(), which registers the unit only in the C++
# UnitManager.  libgfortran's own unit table never learns about it, so a
# subsequent Fortran WRITE(8, REC=...) executed by the gfortran runtime
# cannot connect the direct-access unit and returns a nonzero IOSTAT.
# In production the failing write is DSWRIT (Fortran) writing the first
# record of the NPTP file — the "ERROR ENCOUNTERED IN DSWRCC" banner.
#
# Pure Fortran run:    OPEN OK IS= 0 / WRITE OK IS= 0
# Mixed (C++) run:     OPEN OK IS= 0 / WRITE ERR IS= <nonzero>
