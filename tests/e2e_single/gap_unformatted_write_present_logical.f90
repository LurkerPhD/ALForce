! gap_unformatted_write_present_logical.f90
! Source: benchmark/035-dftbplus/dftbplus/src/dftbp/dftb/sccinit.F90 (writeQToFile / initQFromFile)
! Cycle: build_dftbplus/bisect_logs/124.log (stem: sccinit)
! Failing benchmark: app/dftb+/hybrid/periodic/GaAs-gamma-restart
!   ("ERROR! -> Error during reading external file of charge data")
!
! Root cause:
!   writeQToFile writes PRESENT(coeffsAndShifts) (optional assumed-shape array)
!   and PRESENT(multipoles) (optional scalar derived type) directly in an
!   unformatted WRITE record alongside default LOGICAL/INTEGER/REAL values.
!   The generated C++ passes `_f2c_present_coeffsandshifts` (bool, 1 byte,
!   src/alforce/lowering/bound_proc.py) and `present_(_p_multipoles)` (bool,
!   1 byte, src/alforce/runtime/common.h) to f2c::write(...).unformatted(),
!   whose operator,(T val) in src/alforce/runtime/write.h falls through to
!   _unf_append_bytes(&val, sizeof(T)) and writes 1 byte each instead of a
!   default LOGICAL storage unit (4 bytes under i4, 8 bytes under i8).
!   In charges.bin, record 1 is 30 bytes instead of 36 bytes, so
!   initQFromFile's unformatted READ fails with iostat /= 0.
module gap_unformatted_write_present_logical_mod
  implicit none
  type :: t_opt_scalar
    integer :: val = 0
  end type t_opt_scalar
contains
  subroutine write_record(unit, opt_arr, opt_scalar)
    integer, intent(in) :: unit
    real(8), intent(in), optional :: opt_arr(:,:)
    type(t_opt_scalar), intent(in), optional :: opt_scalar
    logical :: lead_flag
    integer :: tail_tag, ios

    lead_flag = .true.
    tail_tag = 42
    write(unit, iostat=ios) lead_flag, present(opt_arr), present(opt_scalar), tail_tag
    if (ios /= 0) then
      print '(A,I0)', 'FAIL write iostat=', ios
      error stop 1
    end if
  end subroutine write_record

  subroutine check_record(unit, exp_arr, exp_scalar, label)
    integer, intent(in) :: unit
    logical, intent(in) :: exp_arr, exp_scalar
    character(len=*), intent(in) :: label
    logical :: lead_flag, got_arr, got_scalar
    integer :: tail_tag, ios

    read(unit, iostat=ios) lead_flag, got_arr, got_scalar, tail_tag
    if (ios /= 0) then
      print '(A,A,A,I0)', 'FAIL ', label, ' read iostat=', ios
      error stop 2
    end if
    if ((.not. lead_flag) .or. (got_arr .neqv. exp_arr) .or. &
        (got_scalar .neqv. exp_scalar) .or. (tail_tag /= 42)) then
      print '(A,A,3L2,I4)', 'FAIL ', label, lead_flag, got_arr, got_scalar, tail_tag
      error stop 3
    end if
  end subroutine check_record
end module gap_unformatted_write_present_logical_mod

program gap_unformatted_write_present_logical
  use gap_unformatted_write_present_logical_mod
  implicit none
  real(8) :: arr(2, 2)
  type(t_opt_scalar) :: obj
  integer :: unit, ios

  arr = 1.0d0
  obj%val = 7

  open(newunit=unit, status='scratch', form='unformatted', access='sequential', iostat=ios)
  if (ios /= 0) then
    print '(A,I0)', 'FAIL open iostat=', ios
    error stop 10
  end if

  call write_record(unit)
  call write_record(unit, opt_arr=arr)
  call write_record(unit, opt_scalar=obj)
  call write_record(unit, opt_arr=arr, opt_scalar=obj)

  rewind(unit, iostat=ios)
  if (ios /= 0) then
    print '(A,I0)', 'FAIL rewind iostat=', ios
    error stop 11
  end if

  call check_record(unit, .false., .false., 'FF')
  call check_record(unit, .true.,  .false., 'TF')
  call check_record(unit, .false., .true.,  'FT')
  call check_record(unit, .true.,  .true.,  'TT')

  close(unit)
  print '(A)', 'PASS'
end program gap_unformatted_write_present_logical
