! ------------------------------------------------------------------------
! A component's default initializer may be a component reference of a named
! PARAMETER whose own value is a structure constructor:
!
!     type(enum_stat), parameter :: toml_stat = enum_stat()
!     type :: toml_error
!        integer :: stat = toml_stat%fatal
!     end type
!
! F2018 R742 makes a component-init a CONSTANT EXPRESSION, and
! 10.1.12 makes a named constant's value available to one.  So `stat` is
! initialized to the value of toml_stat's `fatal` component, and a program
! that reads it must see that value -- not a zero.
!
! Red before the fix: the initializer is not foldable at the layer that
! renders it, so the member is emitted with NO initializer
! (`f2c_i4 stat;`), the program prints 0, and gfortran prints 1 (E041).
! A first fix made it a DIAGNOSED failure instead of a silent zero -- also
! wrong for a program whose initializer is a legal constant expression.
! Proved here: the constructor and the component reference are both
! foldable, so the value is available.
!
! The shape is taken from toml-f's src/tomlf/error.f90, where exactly this
! construct made three corpus stems unbuildable.
! ------------------------------------------------------------------------

! { dg-do run }
program p
  implicit none

  type :: enum_stat
     integer :: ok = 0
     integer :: fatal = 1
  end type enum_stat

  type(enum_stat), parameter :: toml_stat = enum_stat()

  type :: toml_error
     integer :: stat = toml_stat%fatal
     integer :: plain = 7
  end type toml_error

  type(toml_error) :: e

  ! The constructor-derived component reference, and a plain literal beside
  ! it so the two initializers are distinguishable in the output.
  print '(A,I0)', 'stat=', e%stat
  print '(A,I0)', 'plain=', e%plain
  if (e%stat /= 1) stop 1
  if (e%plain /= 7) stop 2
end program p
