! Regression test for section-to-section assignment between derived-type
! POINTER array components and local POINTER arrays.
!
! Provenance: benchmark/015-wannier90/wannier90/src/library_interface.F90:697
! (``common_data%u_matrix(:, :, :) = common_data%u_matrix_opt(:, :, :)``).
!
! Commit 8731ad9a8 migrated derived-type POINTER array components to native
! descriptor ``f2c::fortran_array<T, Rank>``, whose ``slice_view<R>`` lacked
! ``assign_elements`` (and ``section_view_1d`` lacked it too), even though
! ``bound_stmt.py`` emits ``.assign_elements(rhs)`` for pointer-to-pointer
! section assignments.
program gap_pointer_comp_section_assign
  implicit none

  type :: holder_t
    complex(kind=8), pointer :: u(:, :, :) => null()
    complex(kind=8), pointer :: v(:, :, :) => null()
    integer, pointer :: p1(:) => null()
    integer, pointer :: q1(:) => null()
  end type holder_t

  type(holder_t) :: h
  complex(kind=8), target :: target_u(3, 2, 2), target_v(3, 2, 2)
  integer, target :: t1(4), t2(4), tl1(4), tl2(4)
  integer, pointer :: lp(:), lq(:)
  integer :: i, j, k

  do k = 1, 2
    do j = 1, 2
      do i = 1, 3
        target_u(i, j, k) = dcmplx(-1.0d0, -1.0d0)
        target_v(i, j, k) = dcmplx(dble(i + 10 * j + 100 * k), dble(i - j + 2 * k))
      end do
    end do
  end do

  h%u => target_u
  h%v => target_v

  ! 1. Whole-section 3D pointer-component copy (must copy elements, not rebind)
  h%u(:, :, :) = h%v(:, :, :)
  h%v(:, :, :) = (0.0d0, 0.0d0)
  print *, associated(h%u, target_u), associated(h%v, target_v)
  print *, sum(real(h%u)), sum(aimag(h%u)), sum(real(h%v)), sum(aimag(h%v))

  ! 2. Overlapping self-section shift on 3D pointer component (RHS-first)
  h%u(2:3, :, :) = h%u(1:2, :, :)
  print *, nint(real(h%u(1, 1, 1))), nint(real(h%u(2, 1, 1))), nint(real(h%u(3, 1, 1)))
  print *, nint(real(h%u(1, 2, 2))), nint(real(h%u(2, 2, 2))), nint(real(h%u(3, 2, 2)))

  ! 3. 1D pointer-component section copy and overlapping self-shift
  t1 = (/ 10, 20, 30, 40 /)
  t2 = (/ 100, 200, 300, 400 /)
  h%p1 => t1
  h%q1 => t2
  h%p1(1:3) = h%q1(2:4)
  print *, h%p1
  h%p1(2:4) = h%p1(1:3)
  print *, h%p1

  ! 4. Local 1D pointer array section copy
  tl1 = (/ 1, 2, 3, 4 /)
  tl2 = (/ 50, 60, 70, 80 /)
  lp => tl1
  lq => tl2
  lp(1:3) = lq(2:4)
  print *, lp
end program gap_pointer_comp_section_assign
