! Discriminating variant for gap_generic_interface_transitive_use.
!
! The primary case fails at TWO hops (caller -> facade -> declaring module).
! A fix that merely widens the search by ONE more level — "also look at the
! direct USEs of the modules the unit directly USEs" — passes the primary
! case while still being a proxy: it counts hops instead of following use
! association to its end.  This variant makes the chain THREE hops deep
! (caller -> facade_a -> facade_b -> declaring module), so the hop-counting
! fix leaves the generic name unresolved and the H008 gate rejects the unit
! again.
!
! F2018 11.2.2 / 19.3.1: use association re-exports the entities a USEd
! module itself imports, at any depth — nothing about the number of
! intermediate hops may decide whether a generic interface name resolves.
!
! Fortran: PASS (gfortran, i4 and i8: prints hop3=42 / SELF-CHECK PASS)
! alforce: FAIL before the fix (error[H008], no .cpp produced)

module gap_gi3_spec_mod
  implicit none
  private
  public :: gen
  interface gen
    module procedure gen_i, gen_r
  end interface
contains
  function gen_i(k) result(v)
    integer, intent(in) :: k
    integer :: v
    v = k + 1
  end function gen_i
  function gen_r(x) result(v)
    real, intent(in) :: x
    real :: v
    v = x + 1.0
  end function gen_r
end module gap_gi3_spec_mod

! Second facade: re-exports the generic of the FIRST facade, one hop further.
module gap_gi3_facade_b
  use gap_gi3_spec_mod
  implicit none
  public
end module gap_gi3_facade_b

module gap_gi3_facade_a
  use gap_gi3_facade_b
  implicit none
  public
end module gap_gi3_facade_a

program gap_generic_interface_transitive_use_depth3_variant
  use gap_gi3_facade_a
  implicit none
  integer :: hop3

  hop3 = gen(41)

  write (*, '(A,I0)') 'hop3=', hop3
  if (hop3 == 42) then
     write (*, '(A)') 'SELF-CHECK PASS'
  else
     write (*, '(A)') 'SELF-CHECK FAIL'
  end if
end program gap_generic_interface_transitive_use_depth3_variant
