! Minimal reproduction: calling ABS() on a const (INTENT(IN)) deferred-shape
! ALLOCATABLE component (const f2c::fortran_array<T, Rank>&).
!
! Previously, fortran_descriptor.h forward-declared the old eager
! `f2c::abs(const arr<T, N>&)` and defined `f2c::abs(const fortran_array&)`
! delegating to `f2c::abs(a.to_arr())`. For a const lvalue descriptor, that
! more-specialized overload beat `array_intrinsics_v2.h`'s lazy `abs(A&&)`
! and resolved to the undefined forward declaration, causing a link error.
module gap_abs_desc_mod
  implicit none
  type :: box_t
    real(8), allocatable :: lattice(:,:)
    complex(8), allocatable :: cvec(:)
  end type box_t
contains
  subroutine check_box(b)
    type(box_t), intent(in) :: b
    logical :: has_lat
    has_lat = any(abs(b%lattice) > 1.0d-12)
    print *, has_lat
    print '(F10.2)', sum(abs(b%lattice))
    print '(2F8.2)', abs(b%cvec)
  end subroutine check_box
end module gap_abs_desc_mod

program gap_abs_descriptor_array
  use gap_abs_desc_mod
  implicit none
  type(box_t) :: b
  allocate(b%lattice(2, 3), b%cvec(2))
  b%lattice = reshape([-1.5d0, 2.0d0, -3.25d0, 4.0d0, -5.5d0, 6.0d0], [2, 3])
  b%cvec = [(3.0d0, -4.0d0), (-5.0d0, 12.0d0)]
  call check_box(b)
end program gap_abs_descriptor_array
