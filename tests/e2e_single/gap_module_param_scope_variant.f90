! ------------------------------------------------------------------------
! Variant separating the hypotheses behind gap_dg_function_kinds_4:
! a named constant's identity is its DECLARING SCOPE, not its spelling.
!
!   * vma and vmb each declare `kp` (4 and 8) — two entities, two values.
!   * vmb's module-variable initializer `seen = kp` folds against ITS OWN
!     constant (8), not against a same-named constant of another module in
!     the same file.
!   * vmc USEs vmb and folds `twice = 2*kp` against vmb's constant (16);
!     vmd USEs vma and folds `half = kp/2` against vma's (2).
!   * the program USEs vmb's `kp`, so its reference must bind vmb's entity
!     even though vma (declared first) holds the same spelling.
!
! A fix that only stops the collection from dropping the second `kp` still
! fails here: the use-site reference must bind the module the USE names, and
! the two file-scope definitions need distinct C++ names.
! ------------------------------------------------------------------------
module vma
  implicit none
  integer, parameter :: kp = 4
end module vma

module vmb
  implicit none
  integer, parameter :: kp = 8
  integer :: seen = kp
end module vmb

module vmc
  use vmb, only: kp
  implicit none
  integer, parameter :: twice = 2 * kp
end module vmc

module vmd
  use vma, only: kp
  implicit none
  integer, parameter :: half = kp / 2
  ! A module-variable initializer naming a USE-associated constant of the
  ! SAME FILE: it must fold against the module the USE names (vma: 4), not
  ! against a same-named constant of the module declared just before it.
  integer :: imported = kp + 1
end module vmd

program main
  use vmb, only: kp, seen
  use vmc, only: twice
  use vmd, only: half, imported
  implicit none
  if (kp /= 8) stop 1
  if (seen /= 8) stop 2
  if (twice /= 16) stop 3
  if (half /= 2) stop 4
  if (imported /= 5) stop 5
end program main
