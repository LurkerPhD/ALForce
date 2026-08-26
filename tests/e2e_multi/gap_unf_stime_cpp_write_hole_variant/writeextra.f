C gap_unf_stime_cpp_write_hole — second CONVERTED C++ unformatted write
C on the still-open unit.  Mirrors MYSTRAN WRITE_ENF_TO_L1O
C (benchmarks/MYSTRAN/Source/LK1/L1B/WRITE_ENF_TO_L1O.f90), which after
C FILE_OPEN wrote the STIME record, writes SPC data records into L1O.
C
C Converted to C++, its f2c::write() pulls the Fortran runtime's logical
C position (12, published by the C++ STIME write) into the C++ FILE*
C before accumulating another buffered record — the interaction that
C shifts the eventual flush to offset 12 and creates the zero hole.
      SUBROUTINE WRITEEXTRA(UNIT)
      INTEGER UNIT
      WRITE(UNIT) 42, 43
      END
