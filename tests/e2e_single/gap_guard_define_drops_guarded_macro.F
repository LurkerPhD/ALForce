C Reproducer for netcdf-fortran nf_test (nf_test.F / test_get.F / test_read.F):
C tests.inc has an include guard that defines NDIMS/NVARS/MAX_NELS inside it.
C alforce emits the guard's #define UD_TESTS_INC at file scope but drops the
C value #defines, so the emitted #ifndef/#else arm that references the macro
C fails to compile: 'GAP_NDIMS' was not declared in this scope.
      program guarddefine
      implicit none
      integer n
      n = 0
      call fetch_n(n)
      if (n .eq. 5) then
          print *, 'PASS'
      else
          print *, 'FAIL', n
      end if
      end
      subroutine fetch_n(n)
      implicit none
#include "gap_guard_define_drops_guarded_macro.inc"
      integer n
      n = GAP_NDIMS
      end
