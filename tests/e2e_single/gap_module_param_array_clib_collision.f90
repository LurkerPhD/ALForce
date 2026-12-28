! gap_module_param_array_clib_collision.f90
! Source: benchmark/032-openfast/openfast/modules/hydrodyn/src/HydroDyn_Output.f90
! Failure: BUILD_FAIL (baseline.log)
!
! Root cause: A module-scope PARAMETER array classified into
! local_mod_param_array_eids is emitted at file scope as a bare `static`
! C++ global (`static f2c::array<..., 2> fadd(...)`) without passing its
! name through `safe_ident` (unlike scalar module PARAMETERs).  Because
! `fadd` is declared at global scope by <cmath> / <bits/mathcalls-narrow.h>
! (`float fadd(double, double)`), g++ fails with:
!   error: 'f2c::array<int, 2> fadd' redeclared as different kind of entity
! and slice references `fadd(f2c::sec::all, ibody)` fail with:
!   error: cannot convert 'f2c::all_bound' to 'double'
MODULE GAP_MOD_PARAM_CLIB
   IMPLICIT NONE
   PRIVATE
   INTEGER, PARAMETER :: FAdd(2, 3) = reshape((/1, 2, 3, 4, 5, 6/), (/2, 3/))
   PUBLIC :: MAP_OUTS
CONTAINS
   SUBROUTINE MAP_OUTS(vals, out_arr)
      INTEGER, INTENT(IN)  :: vals(2)
      INTEGER, INTENT(OUT) :: out_arr(6)
      INTEGER :: ibody

      out_arr = 0
      DO ibody = 1, 3
         out_arr(FAdd(:, ibody)) = vals + (ibody - 1) * 10
      END DO
   END SUBROUTINE MAP_OUTS
END MODULE GAP_MOD_PARAM_CLIB

PROGRAM MAIN
   USE GAP_MOD_PARAM_CLIB, ONLY: MAP_OUTS
   IMPLICIT NONE
   INTEGER :: vals(2), out_arr(6)

   vals = (/100, 200/)
   CALL MAP_OUTS(vals, out_arr)
   WRITE(*, '(6I6)') out_arr
END PROGRAM MAIN
