! gap_product_ew_expr.f90
! Provenance: benchmark/035-dftbplus/dftbplus/src/dftbp/type/latpointiter.F90 (TLatPointIter_getAllPoints)
! Failure:    BUILD_FAIL — no matching function for call to
!             'product(f2c::_ew_bin<f2c::_ew_bin<f2c::_ew_sec<int, 2>,
!             f2c::_ew_sec<int, 2>, 1>, f2c::_ew_scl<int>, 0>)'
! Root cause: f2c::product(const A& a) in runtime/array_intrinsics_v2.h only
!             accepts array_like_rank1<A> (and fortran_descriptor.h only
!             accepts fortran_array<T, Rank>), with no _has_to_arr fallback
!             overload analogous to f2c::sum(const A& a).
! Fortran:    PASS (all 4 configs: gfortran/ifort x i4/i8)
! alforce:    FAIL (BUILD_FAIL)
program gap_product_ew_expr
  implicit none
  integer :: ranges(2, 3)
  integer :: n

  ranges(1, :) = [-1, -2, 0]
  ranges(2, :) = [ 1,  2, 3]
  n = product(ranges(2, :) - ranges(1, :) + 1)

  if (n == 60) then
    print '(A,I0)', 'PASS ', n
  else
    print '(A,I0)', 'FAIL ', n
    stop 1
  end if
end program gap_product_ew_expr
