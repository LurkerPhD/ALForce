      MODULE MIN_LSQ

      IMPLICIT NONE

      INTEGER, SAVE                :: nobs, ncol, r_dim
      LOGICAL, SAVE                :: initialized = .false.,                  &
                                      tol_set = .false., rss_set = .false.

      INTEGER, PARAMETER           :: dp = SELECTED_REAL_KIND(12,60)
      REAL (dp), ALLOCATABLE, SAVE :: d(:), rhs(:), r(:), tol(:), rss(:)
      REAL (dp), SAVE              :: zero = 0.0_dp, one = 1.0_dp, vsmall
      REAL (dp), SAVE              :: sserr, toly

      PUBLIC                       :: dp, nobs, ncol, r_dim,                  &
                                      initialized, tol_set, rss_set,          &
                                      d, rhs, r, tol, rss, sserr
      PRIVATE                      :: zero, one, vsmall

      CONTAINS

      SUBROUTINE startup(nvar, fit_const)
      IMPLICIT NONE
      INTEGER, INTENT(IN)  :: nvar
      LOGICAL, INTENT(IN)  :: fit_const
      INTEGER   :: i
      vsmall = 10. * TINY(zero)
      nobs = 0
      IF (fit_const) THEN
        ncol = nvar + 1
      ELSE
        ncol = nvar
      END IF
      IF (initialized) DEALLOCATE(d, rhs, r, tol, rss)
      r_dim = ncol * (ncol - 1)/2
      ALLOCATE( d(ncol), rhs(ncol), r(r_dim), tol(ncol), rss(ncol) )
      d = zero
      rhs = zero
      r = zero
      sserr = zero
      initialized = .true.
      tol_set = .false.
      rss_set = .false.
      RETURN
      END SUBROUTINE startup

      END MODULE MIN_LSQ

      PROGRAM TEST_MIN_LSQ
      USE MIN_LSQ
      IMPLICIT NONE
      LOGICAL :: ok = .true.
      CALL startup(3, .true.)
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
      END PROGRAM TEST_MIN_LSQ
