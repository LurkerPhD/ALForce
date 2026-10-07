! A module that stays NATIVE Fortran (kinds_mod.f90 is not converted) whose
! declarations carry the PUBLIC attribute while the module itself carries a
! bare `private` default -- the json_kinds shape.  main.f90 (converted) does
! `use kinds_mod` and references the named constants.
!
! The declaration's own PUBLIC attr-spec is the authority for visibility
! (F2018 R802); it must win over the module's `private` default exactly as
! the PRIVATE attr-spec does.
module kinds_mod
  implicit none
  private
  integer,parameter,public :: CK = 1
  integer,parameter,public :: IK = 4
  character(len=1),parameter,public :: tag = 'K'
end module kinds_mod
