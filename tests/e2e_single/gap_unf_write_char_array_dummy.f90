! ------------------------------------------------------------------------
! Provenance: openfast modules/nwtc-library/src/ModReg.f90
!   (Pack_C1_Rank1 / Pack_C1_Rank2 .. Rank5, called via FAST_PackParam ->
!    RegPackAlloc on BDBldFile(3,1) of character(1024))
!   Triggered by 5MW_OC3Mnpl_DLL_WTurb_WavesIrr_Restart:
!     UnpackAlloc_C1_Rank1: Read data number 538976288 expected 63
! Root cause: src/alforce/runtime/write.h
!   template<> struct is_fstring<fstrs_view> : std::true_type {};
!   In write_builder::operator,(T val) for is_unformatted, the
!   is_fstring<T> branch precedes array dispatch and calls
!   _unf_append_bytes(val.data(), val.capacity()).  For fstrs_view,
!   capacity() returns the single-element length rather than the array's
!   total character data (count() elements in array element order), so an
!   unformatted WRITE of an assumed-length CHARACTER array dummy writes
!   only element 1 (1 * LEN bytes instead of SIZE(a) * LEN bytes).
!   The subsequent unformatted READ consumes SIZE(a) * LEN bytes and
!   desynchronizes the stream / fails on the next record.
! ------------------------------------------------------------------------
program gap_unf_write_char_array_dummy
  implicit none
  character(len=12) :: a1(3), r1(3)
  character(len=10) :: a2(3, 2), r2(3, 2)
  character(len=12) :: r_sub(2)
  integer :: u, tag1, tag2, tag3, ios

  a1(1) = 'alpha_one'
  a1(2) = 'beta_two'
  a1(3) = 'gamma_three'

  a2(1, 1) = 'b11'
  a2(2, 1) = 'b21'
  a2(3, 1) = 'b31'
  a2(1, 2) = 'b12'
  a2(2, 2) = 'b22'
  a2(3, 2) = 'b32'

  ! Case 1: unformatted stream (ModReg checkpoint pattern)
  open(newunit=u, status='scratch', form='unformatted', access='stream', iostat=ios)
  if (ios /= 0) stop 1
  call write_c1(u, a1)
  write(u) 101
  call write_c2(u, a2)
  write(u) 202
  call write_c1(u, a1(1:3:2))
  write(u) 303

  rewind(u)
  r1 = ''
  r2 = ''
  r_sub = ''
  tag1 = -1
  tag2 = -1
  tag3 = -1
  call read_c1(u, r1)
  read(u, iostat=ios) tag1
  print '(A,I0,1X,I0)', 'stream_tag1=', tag1, ios
  print '(A,3("|",A))', 'r1=', r1(1), r1(2), r1(3)

  call read_c2(u, r2)
  read(u, iostat=ios) tag2
  print '(A,I0,1X,I0)', 'stream_tag2=', tag2, ios
  print '(A,6("|",A))', 'r2=', r2(1,1), r2(2,1), r2(3,1), r2(1,2), r2(2,2), r2(3,2)

  call read_c1(u, r_sub)
  read(u, iostat=ios) tag3
  print '(A,I0,1X,I0)', 'stream_tag3=', tag3, ios
  print '(A,2("|",A))', 'r_sub=', r_sub(1), r_sub(2)
  close(u)

  ! Case 2: sequential unformatted record
  open(newunit=u, status='scratch', form='unformatted', iostat=ios)
  if (ios /= 0) stop 2
  call write_c1(u, a1)
  call write_c2(u, a2)
  rewind(u)
  r1 = ''
  r2 = ''
  call read_c1(u, r1)
  call read_c2(u, r2)
  print '(A,3("|",A))', 'seq_r1=', r1(1), r1(2), r1(3)
  print '(A,6("|",A))', 'seq_r2=', r2(1,1), r2(2,1), r2(3,1), r2(1,2), r2(2,2), r2(3,2)
  close(u)

contains

  subroutine write_c1(unit, data)
    integer, intent(in) :: unit
    character(*), intent(in) :: data(:)
    write(unit) data
  end subroutine write_c1

  subroutine read_c1(unit, data)
    integer, intent(in) :: unit
    character(*), intent(out) :: data(:)
    read(unit) data
  end subroutine read_c1

  subroutine write_c2(unit, data)
    integer, intent(in) :: unit
    character(*), intent(in) :: data(:,:)
    write(unit) data
  end subroutine write_c2

  subroutine read_c2(unit, data)
    integer, intent(in) :: unit
    character(*), intent(out) :: data(:,:)
    read(unit) data
  end subroutine read_c2

end program gap_unf_write_char_array_dummy
