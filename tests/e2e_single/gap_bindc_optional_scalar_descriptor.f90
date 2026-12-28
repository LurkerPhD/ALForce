! gap_bindc_optional_scalar_descriptor.f90
! P2-3 (Issue #25): Passing ALLOCATABLE/POINTER scalars (allocated, unallocated,
! INTENT(IN) allocatable dummy, and disassociated/associated POINTER) to a
! BIND(C) scalar dummy (both OPTIONAL and non-OPTIONAL) must unwrap the scalar
! descriptor via f2c::target_object to a typed pointer (nullptr when absent/
! unallocated/disassociated per F2018 18.3.6 / 15.5.2.12), not emit `&a`
! (scalar_ptr<T>*).
module m_bindc_opt_scalar
  use iso_c_binding, only: c_int, c_double
  implicit none
contains
  subroutine bindc_opt_in(x, out_val) bind(c, name="gap_bindc_opt_in")
    integer(c_int), intent(in), optional :: x
    integer(c_int), intent(out) :: out_val
    if (present(x)) then
      out_val = x + 1_c_int
    else
      out_val = -99_c_int
    end if
  end subroutine bindc_opt_in

  subroutine bindc_req_inout(x) bind(c, name="gap_bindc_req_inout")
    integer(c_int), intent(inout) :: x
    x = x * 2_c_int
  end subroutine bindc_req_inout

  subroutine bindc_opt_real(r, out_r) bind(c, name="gap_bindc_opt_real")
    real(c_double), intent(in), optional :: r
    real(c_double), intent(out) :: out_r
    if (present(r)) then
      out_r = r + 0.5_c_double
    else
      out_r = -1.0_c_double
    end if
  end subroutine bindc_opt_real

  subroutine forward_intent_in_alloc(a, res)
    integer(c_int), allocatable, intent(in) :: a
    integer(c_int), intent(out) :: res
    call bindc_opt_in(a, res)
  end subroutine forward_intent_in_alloc
end module m_bindc_opt_scalar

program main
  use iso_c_binding, only: c_int, c_double
  use m_bindc_opt_scalar
  implicit none
  integer(c_int), allocatable :: ia
  integer(c_int), pointer :: ip => null()
  integer(c_int), target :: it
  real(c_double), allocatable :: ra
  integer(c_int) :: res
  real(c_double) :: rres

  ! 1. Unallocated allocatable -> absent (nullptr)
  call bindc_opt_in(ia, res)
  print '(A,I0)', 'unalloc=', res

  ! 2. Unallocated INTENT(IN) allocatable dummy -> absent (must not dereference)
  call forward_intent_in_alloc(ia, res)
  print '(A,I0)', 'unalloc_in=', res

  ! 3. Allocated allocatable -> present + inout mutation
  allocate(ia)
  ia = 20_c_int
  call bindc_opt_in(ia, res)
  print '(A,I0)', 'alloc=', res
  call forward_intent_in_alloc(ia, res)
  print '(A,I0)', 'alloc_in=', res
  call bindc_req_inout(ia)
  print '(A,I0)', 'inout=', ia

  ! 4. Disassociated and associated pointer
  call bindc_opt_in(ip, res)
  print '(A,I0)', 'null_ptr=', res
  it = 7_c_int
  ip => it
  call bindc_opt_in(ip, res)
  print '(A,I0)', 'assoc_ptr=', res
  call bindc_req_inout(ip)
  print '(A,I0)', 'ptr_inout=', it

  ! 5. Real allocatable optional
  call bindc_opt_real(ra, rres)
  print '(A,F5.1)', 'r_unalloc=', rres
  allocate(ra)
  ra = 3.0_c_double
  call bindc_opt_real(ra, rres)
  print '(A,F5.1)', 'r_alloc=', rres
end program main
