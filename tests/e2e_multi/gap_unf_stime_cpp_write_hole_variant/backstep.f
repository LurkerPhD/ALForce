C gap_unf_stime_cpp_write_hole_variant — converted C++ BACKSPACE on the
C still-open unit, mirroring MYSTRAN's BACKSPACE usage on L1O.  In the
C C++ runtime BACKSPACE is a sync point: backspace_unit() calls
C flush_unf_buf() BEFORE pulling the Fortran runtime's logical position
C and repositioning.  A close-only anchor fix would land the buffered
C records at the pulled FILE* position here, creating the zero hole.
      SUBROUTINE BACKSTEP(UNIT)
      INTEGER UNIT
      BACKSPACE(UNIT)
      END
