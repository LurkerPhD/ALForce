      PROGRAM TEST_PARAM_SHADOW
      USE MIN_LSQ
      IMPLICIT NONE
      LOGICAL :: ok = .true.
      CALL startup(3, .true.)
      CALL SHADOW_PARAMS(2)
      IF (ncol /= 4) THEN
        WRITE(*,*) 'FAIL: ncol =', ncol
        ok = .false.
      END IF
      IF (nobs /= 0) THEN
        WRITE(*,*) 'FAIL: nobs =', nobs
        ok = .false.
      END IF
      IF (initialized .eqv. .false.) THEN
        WRITE(*,*) 'FAIL: initialized'
        ok = .false.
      END IF
      IF (ok) THEN
        WRITE(*,*) 'PASS'
      END IF
      END PROGRAM TEST_PARAM_SHADOW
