! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / initialization_26.f90
! Red: CONVERT_FAIL -- cluster parse-rejected-fallback
! Root cause (triage): the parser rejects the source and a fallback stub is
! emitted (E040: no HIR units)
! ------------------------------------------------------------------------

! { dg-do compile }
!
! Verify that the outer do-loop counter 'j' is accepted as
! as end-expression of the inner loop.
!
! The size is folded from the nested array constructor, so the assertion is
! the folded value itself: a parse that dropped the inner implied-do would
! emit a shape with the wrong extents (or none at all).  The folded size is
! TYPED by the integer width, so the assertion is stated per width.
! CHECK[I4]: f2c::size<f2c_i4>({{1}, {2, 4}});
! CHECK[I8]: f2c::size<f2c_i8>({{1}, {2, 4}});

  integer i, j
  integer, parameter :: n = size( [( [(i*j,i=1,j)], j=1,2)] )
end
