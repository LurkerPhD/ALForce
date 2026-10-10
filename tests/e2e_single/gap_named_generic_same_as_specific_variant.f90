! gap_named_generic_same_as_specific_variant — C2 (FINDINGS.md), discriminating variant
!
! Companion of gap_named_generic_same_as_specific.  That case exposes ONE
! wrong authority: lowering asked "is this reference a bare C (BIND(C))
! symbol?" of ctx.interface_map — a map whose job is "which specifics does
! this GENERIC name dispatch to?" — so a NAMED generic that shares its only
! specific's name was called as a bare C function.
!
! The tempting repair is to keep reading interface_map and exclude the shape
! it mistook for BIND(C) (an entry whose specific list is exactly [name]).
! That repair is a proxy: a NAMELESS BIND(C) interface block registers the
! SAME shape (`c_time: ['c_time']`), so excluding it breaks the real BIND(C)
! call.  This variant holds both in one program — the shape is identical, so
! only the BIND(C) DECLARATION can tell them apart.
!
! It also spells the named generic as a CALL statement (`call sub(42)`),
! which reaches a different lowering site than the function-form case does;
! both sites shared the same defective predicate.
!
! Fortran: PASS (gfortran -std=f2018 -pedantic-errors;
!                prints CALL 42 / FUNC 42 / BIND_OK)
module gngssv_gen
  implicit none
  interface sub
     module procedure sub
  end interface
  interface fun
     module procedure fun
  end interface
contains
  subroutine sub(x)
    integer, intent(in) :: x
    print '(A,I0)', 'CALL ', x
  end subroutine sub
  integer function fun(x)
    integer, intent(in) :: x
    fun = x + 1
  end function fun
end module gngssv_gen

program gap_named_generic_same_as_specific_variant
  use gngssv_gen
  use, intrinsic :: iso_c_binding, only: c_ptr, c_null_ptr, c_int
  implicit none
  interface
    function c_time(tloc) bind(c, name='time')
      import :: c_ptr, c_int
      type(c_ptr), value :: tloc
      integer(c_int) :: c_time
    end function c_time
  end interface
  integer(c_int) :: t
  call sub(42)
  print '(A,I0)', 'FUNC ', fun(41)
  t = c_time(c_null_ptr)
  if (t >= 0) print '(A)', 'BIND_OK'
end program gap_named_generic_same_as_specific_variant
