! gap_slice_view_strided_arr_mul
! Source: benchmark/035-dftbplus/dftbplus/src/dftbp/reks/reksgrad.F90
!   (derivative_blockL, lines 352-357:
!    `sum(shiftSprime(1:nOrb2,1:nOrb1) * DM(iSquare(iAtom2f):..., iSquare(iAtom1):..., 1, tmpLs))`)
! Production cycle: src/dftbp/reks/reksgrad.f90 (build_dftbplus/bisect_logs/144.log)
!   Failure: app/dftb+/reks/C6H8_extchrg_periodic_nosave forces mismatch (3.838e-05)
! Fortran:   passes (all 4 configs gfortran/ifort x i4/i8 exit 0, empty stderr, prints OK)
! alforce:   fails (runtime wrong value / DIFF)
!
! Root cause: `sp(1:n2, 1:n1)` on local `f2c::array<f2c_r8, 2> sp(m, m)` is a
! non-contiguous view that still satisfies `f2c::_is_arr_operand<A>` in
! `src/alforce/runtime/fortran_descriptor.h` (lines 108-113, checking only
! `data()` and `capacity()`).  When multiplied element-wise with a
! `fortran_array::slice_view` from assumed-shape dummy `dm_in(:,:,:,:)`,
! `slice_view::_arr_binop` (fortran_descriptor.h lines 2508-2517) reads raw
! consecutive elements `b.data()[i]`, ignoring the section's non-unit column
! stride whenever `n2 < m` and `n1 > 1`.  (All 8 `+`/`-`/`*`/`/` mixed
! overloads at lines 2518-2560 share `_arr_binop`.)
program gap_slice_view_strided_arr_mul
  implicit none
  real(8) :: dm(8, 8, 1, 2)
  integer :: i, j

  do j = 1, 8
    do i = 1, 8
      dm(i, j, 1, 1) = 0.0d0
      dm(i, j, 1, 2) = dble(i * 100 + j)
    end do
  end do

  ! Non-contiguous 1x4 sub-block inside 4x4 (matches H-C pair in C6H8).
  call check_mul(dm, 4, 1, 4, 1, 3, 2, 1)
  ! Non-contiguous 2x3 sub-block inside 4x4.
  call check_mul(dm, 4, 2, 3, 2, 4, 2, 2)
  ! Contiguous 4x1 control case.
  call check_mul(dm, 4, 4, 1, 3, 1, 2, 3)

  print *, 'SLICE VIEW STRIDED ARR MUL OK'
contains
  subroutine check_mul(dm_in, m, n2, n1, r0, c0, k, tag)
    real(8), intent(in) :: dm_in(:,:,:,:)
    integer, intent(in) :: m, n2, n1, r0, c0, k, tag
    real(8) :: sp(m, m)
    real(8) :: got, expected
    integer :: ii, jj

    sp = 0.0d0
    do jj = 1, m
      do ii = 1, m
        sp(ii, jj) = dble(ii * 10 + jj)
      end do
    end do

    got = sum(sp(1:n2, 1:n1) * dm_in(r0:r0+n2-1, c0:c0+n1-1, 1, k))

    expected = 0.0d0
    do jj = 1, n1
      do ii = 1, n2
        expected = expected + sp(ii, jj) * dm_in(r0+ii-1, c0+jj-1, 1, k)
      end do
    end do

    if (abs(got - expected) > 1.0d-12) then
      print *, 'FAIL tag=', tag, ' got=', got, ' expected=', expected
      stop 1
    end if
    print *, 'OK tag=', tag, ' sum=', got
  end subroutine check_mul
end program gap_slice_view_strided_arr_mul
