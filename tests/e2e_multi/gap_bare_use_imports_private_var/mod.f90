! mod.f90 — module with a PRIVATE member named `i` (mirrors MYSTRAN IOUNT1:
! `INTEGER(LONG), PRIVATE :: I`).  PRIVATE members must NOT be imported by
! any USE statement, bare or ONLY.
module m_iount
  implicit none
  integer, private :: i = 0   ! must stay invisible to sub.f90
  integer :: err              ! the only public member
end module m_iount
