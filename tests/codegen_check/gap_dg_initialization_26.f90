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
! The constructor lowers to the nested GENERATOR, so the assertion pins the
! two spans the case is about: the outer implied-do runs 1..2 and the inner
! one's end-expression is the OUTER loop counter j.  A parse that
! dropped the inner implied-do, or folded j away, changes one of them.
! The inquiry is TYPED by the integer width, so it is stated per width.
!
! `ac_values<T>(make_tuple(...))`, not `to_array(ido(...))`: the source writes
! a BRACKETED ac-value-list (`[ ( ... ) ]`), not a bare implied-do.  F2018
! R769/R770 make those two different forms, and `ac_values` is the runtime's
! authority for the list form — it CONCATENATES the pieces in the written
! order, while `to_array` is the expression form of a single grey implied-do.
! The value is unchanged by the choice: measured against gfortran, both this
! expression and the Fortran source give 3.
! CHECK[I4]: f2c::size<f2c_i4>(f2c::ac_values<f2c_i4>(std::make_tuple(f2c::ido(1, 2,
! CHECK[I4]: f2c::ido(1, j, [=](f2c_i4 i){ return i * j; })
! CHECK[I8]: f2c::size<f2c_i8>(f2c::ac_values<f2c_i8>(std::make_tuple(f2c::ido(1, 2,
! CHECK[I8]: f2c::ido(1, j, [=](f2c_i8 i){ return i * j; })

  integer i, j
  integer, parameter :: n = size( [( [(i*j,i=1,j)], j=1,2)] )
end
