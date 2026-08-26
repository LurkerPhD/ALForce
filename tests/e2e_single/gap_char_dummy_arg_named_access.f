C gap_char_dummy_arg_named_access.f — CHARACTER*(*) dummy argument whose
C name is the Fortran keyword ACCESS.
C
C Source pattern: MYSTRAN UTIL/FILE_OPEN.f90 (benchmarks/MYSTRAN/Source/
C UTIL/FILE_OPEN.f90) — FILE_OPEN takes FILE=, STATUS=, FORM=, ACCESS=,
C ACTION=, POSITION= specifiers, several as CHARACTER*(*) dummy args.
C The deepf2c codegen for a CHARACTER*(*) dummy argument named ACCESS
C mangles the pointer to _p_access_ and then emits the hidden-length
C variable as `_f2c_len_access_` (with a trailing underscore), but only
C declares `_f2c_len_access` (no trailing underscore) in the parameter
C list — a compile error:
C
C   error: '_f2c_len_access_' was not declared in this scope
C
C Prod cycle: FILE_OPEN  Failure: CPP_BUILD_FAIL
C Fortran:    PASS (opens UNFORMATTED file, writes a record, exit 0)
C deepf2c:    FAIL (generated C++ does not compile)
      PROGRAM GAP_ACCESS
      CALL SUB('SEQUENTIAL')
      PRINT *, 'GAP_ACCESS OK'
      END

      SUBROUTINE SUB(ACCESS)
      CHARACTER*(*) ACCESS
      INTEGER IS
      OPEN(10, FILE='gap_access.dat', STATUS='REPLACE',
     &     FORM='UNFORMATTED', ACCESS=ACCESS, ACTION='WRITE',
     &     IOSTAT=IS)
      WRITE(10) 42
      CLOSE(10, STATUS='DELETE')
      END
