! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / unlimited_polymorphic_6.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): request for member ‘resize’ in ‘this_’, which is of
! non-class type ‘f2c_r4’ {aka ‘float’}
! ------------------------------------------------------------------------

! { dg-do run }
!
! PR fortran/55763
!
! Contributed by Reinhold Bader
!
module mod_alloc_scalar_01
contains
  subroutine construct(this)
    class(*), allocatable, intent(out) :: this
    integer :: this_i
    this_i = 4
    allocate(this, source=this_i)
  end subroutine
end module

program alloc_scalar_01
  use mod_alloc_scalar_01
  implicit none
  class(*), allocatable :: mystuff

  call construct(mystuff)
  call construct(mystuff)

  select type(mystuff)
  type is (integer)
    if (mystuff == 4) then
!      write(*,*) 'OK'
    else 
      STOP 1
!     write(*,*) 'FAIL 1'
    end if
  class default
    STOP 2
!    write(*,*) 'FAIL 2'
  end select
end program
