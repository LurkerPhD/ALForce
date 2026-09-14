C     Internal-file list-directed WRITE of a whole LOGICAL array.
C
C     An array item of an internal list-directed WRITE reaches the
C     sprintf_list_builder value path as the array object itself, which
C     has no matching overload — the compiler rejects the cast in its
C     fallback branch, so the record could not be written at all.  The
C     emitter now tags such items with f2c::as_logical (one canonical
C     element per element), which the builder emits as one T/F field each.
      PROGRAM LOGKINDARR
      IMPLICIT NONE
      LOGICAL*1 A1(2)
      LOGICAL*4 A4(2)
      CHARACTER*40 B

      A1(1) = .TRUE.
      A1(2) = .FALSE.
      A4(1) = .FALSE.
      A4(2) = .TRUE.
      WRITE (B, *) A1
      PRINT '(A)', B
      WRITE (B, *) A4
      PRINT '(A)', B

C     Array elements mixed with scalar LOGICAL kinds.
      WRITE (B, *) A1(1), A4(2), A4
      PRINT '(A)', B
      END
