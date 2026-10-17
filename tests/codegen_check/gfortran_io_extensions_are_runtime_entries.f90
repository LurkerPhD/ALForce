C CODEGEN_CHECK
C The gfortran streaming-I/O and process extensions are INTRINSICS, and the
C intrinsic table is where they must be registered.
C
C gfortran serves each of these from its own runtime — a probe object
C references `_gfortran_fgetc_i4_sub`, `_gfortran_fputc_i4_sub`,
C `_gfortran_ftell_i8_sub`, `_gfortran_unlink_i4_sub`, `_gfortran_abort`,
C `_gfortran_mclock` for them — so the compiler KNOWS the names and they
C belong in `src/intrinsics.py` (FORTRAN_INTRINSIC_TO_C), not on the
C external-procedure path.  A missing entry takes that path, which emits
C `fgetc_` / `fputc_` / `ftell_` / `unlink_` / `abort_` / `mclock_`: symbols
C that exist nowhere, so the link fails with "undefined reference"
C (gcc-15 gfortran.dg / fgetc_1.f90, fgetc_2.f90, ftell_1.f90, ftell_2.f90,
C list_read_9.f90, open_new.f90, pr81509_1.f90,
C dollar_edit_descriptor_4.f90, mclock.f90).
C
C Both directions are asserted, because a one-sided file cannot tell the fix
C from the failure: the negative half is what a wrong "just add the symbol"
C patch violates, and the positive half is what the old code violates.
C CHECK: HAS f2c::fortran_fgetc
C CHECK: HAS f2c::fortran_fputc
C CHECK: HAS f2c::fortran_ftell
C CHECK: HAS f2c::unlink
C CHECK: HAS f2c::mclock
C CHECK: HAS f2c::mclock8
C CHECK: HAS f2c::abort
C CHECK: NOT F2C_ABI_PROC(fgetc)
C CHECK: NOT F2C_ABI_PROC(fputc)
C CHECK: NOT F2C_ABI_PROC(ftell)
C CHECK: NOT F2C_ABI_PROC(unlink)
C CHECK: NOT F2C_ABI_PROC(mclock)
C CHECK: NOT F2C_ABI_PROC(abort)
      PROGRAM P
      IMPLICIT NONE
      CHARACTER(LEN=5) S
      INTEGER ST
      INTEGER(KIND=8) O
      INTEGER(KIND=4) I4
      INTEGER(KIND=8) I8
      INTEGER U
      U = 10
      S = "12345"
      OPEN(UNIT=U, STATUS="scratch")
      WRITE(U,"(A)") "abcde"
      REWIND(U)
      CALL FGETC(U, S, ST)
      CALL FPUTC(U, S, ST)
      CALL FTELL(U, O)
      CALL UNLINK("no_such_file_here.dat")
      I4 = MCLOCK()
      I8 = MCLOCK8()
      IF (I4 .GT. I8) CALL ABORT
      CLOSE(U)
      PRINT *, S, ST, O
      END
