PROGRAM GAP_ALLOCATE_TYPE_SPEC_RAW_NAME
! ALLOCATE's CHARACTER type-spec branch (and its sibling DEALLOCATE) name the
! target by the RAW Fortran spelling instead of the target symbol's resolved
! C++ name (cpp_name), so the emitted call lands on an identifier the
! declaration does not define whenever that name had to be escaped.
!
! Source: benchmark/016-json-fortran/json-fortran/src/json_string_utilities.F90
!         string_to_integer (line 138)
!             character(kind=CDK,len=:),allocatable :: digits
!             allocate(character(kind=CDK,len=ndigits_digits) :: digits)
!         EDD cycle: 016-json-fortran, baseline BUILD_FAIL
!         build_jsonfortran/f2c_log/baseline.log
!             json_string_utilities.cpp:50:9: error: 'digits' was not declared
!                                            in this scope; did you mean
!                                            'ndigits'?
!
! Root cause:
!   The declaration is emitted under the symbol's resolved cpp_name -- here
!   `digits_`, because a Fortran local that spells a Fortran intrinsic name
!   (DIGITS is in FORTRAN_INTRINSIC_TO_C -> f2c::model_digits) gets a trailing
!   `_` so it cannot collide with the runtime function.  The ALLOCATE
!   type-spec branch, however, builds the resize target from
!   `alloc.name.lower()` -- no cpp_name lookup -- so it emits the bare
!   `digits.resize(ndigits_digits);`.  DEALLOCATE re-derives the name the same
!   way, and emits the same bare `digits.deallocate();`.  Every other site
!   (declaration, assignment, read) goes through the symbol table:
!       f2c::fortran_char digits_;
!       digits.resize(4);          // error: 'digits' was not declared
!       digits_ = "1234";          // fine
!       f2c::write(6), f2c::trim(digits_);
!
!   The discriminator is NOT "which escape rule fired" but "did cpp_name
!   differ from name.lower()".  The same two sites are wrong for a name
!   escaped by a completely unrelated rule -- TIME, escaped by the
!   C-library/keyword wordlist in src/abi/target.py, also emerges raw -- and
!   they are right for a name that needed no escaping at all (MYBUF, the
!   control below).  A fix that wraps the site in safe_ident() is therefore a
!   proxy: safe_ident('digits') == 'digits', so the intrinsic-collision shape
!   still fails while the C-library shape passes by luck.  The single
!   authority for how an object is spelled in C++ is its symbol's cpp_name.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL (CPP_BUILD_FAIL -- 'digits' was not declared in this scope)
      IMPLICIT NONE
      CHARACTER(LEN=:), ALLOCATABLE :: DIGITS   ! intrinsic collision -> digits_
      CHARACTER(LEN=:), ALLOCATABLE :: TIME     ! C-library name     -> time_
      CHARACTER(LEN=:), ALLOCATABLE :: MYBUF    ! no escaping needed -> mybuf
      INTEGER :: N

      N = 1234

      ALLOCATE(CHARACTER(LEN=4) :: DIGITS)
      WRITE(DIGITS,'(I0)') N

      ALLOCATE(CHARACTER(LEN=3) :: TIME)
      TIME = 'abc'

      ALLOCATE(CHARACTER(LEN=5) :: MYBUF)
      MYBUF = 'hello'

      IF (TRIM(DIGITS) == '1234' .AND. TRIM(TIME) == 'abc' .AND. &
          TRIM(MYBUF) == 'hello') THEN
         PRINT *, 'OK: allocated strings hold their value', &
                  LEN(DIGITS), LEN(TIME), LEN(MYBUF)
      ELSE
         PRINT *, 'FAIL: contents wrong'
      END IF

      DEALLOCATE(DIGITS)
      DEALLOCATE(TIME)
      DEALLOCATE(MYBUF)
      IF (.NOT. ALLOCATED(DIGITS) .AND. .NOT. ALLOCATED(TIME) .AND. &
          .NOT. ALLOCATED(MYBUF)) THEN
         PRINT *, 'OK: deallocated'
      ELSE
         PRINT *, 'FAIL: still allocated'
      END IF
END PROGRAM GAP_ALLOCATE_TYPE_SPEC_RAW_NAME
