! Discriminating variant for gap_dg_entry_12:
!   1. Two modules (m_int, m_real) both define ENTRY e_shared with different
!      return types (INTEGER vs REAL) and generic interfaces referencing
!      MODULE PROCEDURE e_shared, defeating global name-keyed ENTRY sidecars.
!   2. USE-renaming (e_int_ren => e_shared, e_real_ren => e_shared) tests
!      EntityID-based resolution of module ENTRYs instead of bare-name fallback.
!   3. PRIVATE module ENTRY e_priv dispatched via PUBLIC generic g_priv.
!   4. A third module (m_primary) defines a primary FUNCTION e_shared (not an
!      ENTRY) with generic g_prim, defeating operation_plan.py's old bare-name
!      hijacking of primary procedures matching an ENTRY name.
module m_int
  implicit none
  public :: g_int, f_int, e_shared
  interface g_int
    module procedure f_int, e_shared
  end interface
contains
  integer function f_int()
    integer :: e_shared
    integer, intent(in) :: x
    f_int = 11
    return
  entry e_shared(x)
    e_shared = x + 100
  end function f_int
end module m_int

module m_real
  implicit none
  private
  public :: g_real, g_priv, f_real, e_shared
  interface g_real
    module procedure f_real, e_shared
  end interface
  interface g_priv
    module procedure e_priv
  end interface
contains
  real function f_real()
    real :: e_shared, e_priv
    real, intent(in) :: x, a, b
    f_real = 2.5
    return
  entry e_shared(x)
    e_shared = x + 0.5
    return
  entry e_priv(a, b)
    e_priv = a * b + 1.0
  end function f_real
end module m_real

module m_primary
  implicit none
  public :: g_prim, e_shared
  interface g_prim
    module procedure e_shared
  end interface
contains
  integer function e_shared(k)
    integer, intent(in) :: k
    e_shared = k * 3
  end function e_shared
end module m_primary

program test_gap_dg_entry_12_variant
  use m_int, only: g_int, e_int_ren => e_shared
  use m_real, only: g_real, g_priv, e_real_ren => e_shared
  use m_primary, only: g_prim
  implicit none
  integer :: i1, i2, i3, i4
  real :: r1, r2, r3, r4

  i1 = g_int()
  i2 = g_int(7)
  i3 = e_int_ren(9)
  i4 = g_prim(5)

  r1 = g_real()
  r2 = g_real(4.0)
  r3 = e_real_ren(6.0)
  r4 = g_priv(2.0, 3.0)

  print *, i1, i2, i3, i4, r1, r2, r3, r4

  if (i1 /= 11) stop 1
  if (i2 /= 107) stop 2
  if (i3 /= 109) stop 3
  if (i4 /= 15) stop 4
  if (abs(r1 - 2.5) > 1.0e-5) stop 5
  if (abs(r2 - 4.5) > 1.0e-5) stop 6
  if (abs(r3 - 6.5) > 1.0e-5) stop 7
  if (abs(r4 - 7.0) > 1.0e-5) stop 8
end program test_gap_dg_entry_12_variant
