! gap_datetime_buffer_overflow.f90 - DATE_AND_TIME runtime buffer overflow
!
! Source: benchmarks/MYSTRAN/Source/UTIL/OURDAT.f90
! Prod stem: UTIL/OURDAT.f90   Failure: CRASHED (103_one_subcase.bdf,
!            "*** buffer overflow detected ***")
!
! OURDAT declares the DATE_AND_TIME CHARACTER buffers at their minimum
! Fortran lengths: DATE is CHARACTER(8), TIME is CHARACTER(10), ZONE is
! CHARACTER(5), and VALUES is an 8-element INTEGER array.  The deepf2c runtime
! f2c::date_and_time() writes a null-terminated C string into these
! fixed-length Fortran buffers (strftime/snprintf write N chars + NUL
! into an N-byte fstring), overflowing each buffer by one byte.
! With -O + _FORTIFY_SOURCE the snprintf helper aborts:
!     *** buffer overflow detected ***: terminated
!
! Root cause: src/runtime/intrinsics.h f2c::date_and_time() does not
! respect Fortran CHARACTER fixed-length semantics (no NUL slot).
!
! Fortran:   passes (exit 0, self-check prints 'date_and_time OK')
! deepf2c:   FAIL (generated C++ aborts at runtime)
      PROGRAM GAP_DATETIME_BUFFER_OVERFLOW
      CHARACTER(8)  :: DATE
      CHARACTER(10) :: TIME
      CHARACTER(5)  :: ZONE
      INTEGER       :: VALUES(8)
      INTRINSIC     :: DATE_AND_TIME
      CALL DATE_AND_TIME(DATE, TIME, ZONE, VALUES)
      IF (DATE(1:1) == ' ') THEN
          WRITE(*,'(A)') 'FAIL: date not set'
      ELSE
          WRITE(*,'(A)') 'date_and_time OK'
      END IF
      END PROGRAM
