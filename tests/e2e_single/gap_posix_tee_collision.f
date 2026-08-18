C gap_posix_tee_collision — a SAVE'd local array named TEE collides with the
C POSIX function tee(2) (declared in <fcntl.h>): deepf2c hoists it to
C file-scope `static f2c::arr<f2c_double> tee(9);` and the C++ build fails
C ('tee' redeclared as different kind of entity / too few arguments to
C 'ssize_t tee(int,int,size_t,unsigned int)').
C
C Source: NASTRAN-95 mis/q4bmgd.f (DOUBLE PRECISION ... TEE(9), SAVE via
C -fno-automatic).  Same class as gap_c_libfunc_collision (times).
C
C Fortran:   PASS (prints 1)
C deepf2c:   FAIL (CPP_BUILD_FAIL — tee collides with POSIX tee)
      SUBROUTINE GAP_SUB
      DOUBLE PRECISION TEE(9)
      SAVE TEE
      TEE(1) = 1.0D0
      PRINT *, TEE(1)
      END
      PROGRAM GAP_MAIN
      CALL GAP_SUB
      END
