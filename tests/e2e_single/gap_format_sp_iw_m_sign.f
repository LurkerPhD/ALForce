C gap_format_sp_iw_m_sign.f - Source: 024-nceplibs-w3emc/src/w3pradat.f
C Production cycle: w3pradat  Failure: DIFF (test_w3pradat_4, test_w3pradat_d)
C Root cause: in src/alforce/runtime/write.h, the 'I' format descriptor
C handler omits the '+' flag when explicit minimum digits d >= 0 (Iw.m / I0.m),
C dropping the active SP sign-control modifier (e.g. (sp,i3.2) -> %3.2d).
C Fortran: PASS (compiles and runs)
C alforce: FAIL (SP with Iw.m omits leading '+' sign)
      PROGRAM GAP_FORMAT_SP_IW_M_SIGN
      IMPLICIT NONE
      CHARACTER*12 S
      INTEGER KH, KM, OK
      OK = 1

      KH = 5
      S = ' '
      WRITE(S, '("UTC",SP,I3.2,"h")') KH
      IF (TRIM(S) .NE. 'UTC+05h') THEN
         PRINT *, 'FAIL1:', TRIM(S)
         OK = 0
      END IF

      KH = 0
      S = ' '
      WRITE(S, '("UTC",SP,I3.2,"h")') KH
      IF (TRIM(S) .NE. 'UTC+00h') THEN
         PRINT *, 'FAIL2:', TRIM(S)
         OK = 0
      END IF

      KH = 5
      KM = 30
      S = ' '
      WRITE(S, '("UTC",SP,I3.2,"h",SS,I2.2,"m")') KH, KM
      IF (TRIM(S) .NE. 'UTC+05h30m') THEN
         PRINT *, 'FAIL3:', TRIM(S)
         OK = 0
      END IF

      KH = -9
      KM = 30
      S = ' '
      WRITE(S, '("UTC",SP,I3.2,"h",SS,I2.2,"m")') KH, KM
      IF (TRIM(S) .NE. 'UTC-09h30m') THEN
         PRINT *, 'FAIL4:', TRIM(S)
         OK = 0
      END IF

      KH = 5
      S = ' '
      WRITE(S, '(SP,I0.2)') KH
      IF (TRIM(S) .NE. '+05') THEN
         PRINT *, 'FAIL5:', TRIM(S)
         OK = 0
      END IF

      IF (OK .EQ. 1) THEN
         PRINT *, 'PASS'
      ELSE
         PRINT *, 'FAIL'
         STOP 1
      END IF
      END
