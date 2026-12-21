! Reproduces SIGABRT ("free(): invalid pointer") in tblite loadz.f90
! when reading unformatted stream data into an allocatable character(len=1)
! array dummy argument (f2c::array<f2c::fstring<0>, 1, f2c::abi>).
!
! read_builder::operator, dispatches the descriptor through _has_to_arr,
! producing arr<fstring_dyn, 1>, then calls _unf_seq_read(arr.data(),
! sizeof(fstring_dyn) * n), overwriting std::string objects with raw file bytes.
module gap_unformatted_read_char_array_descriptor_mod
   implicit none
contains
   subroutine read_buf(io, n, buf, stat)
      integer, intent(in) :: io, n
      character(len=1), allocatable, intent(out) :: buf(:)
      integer, intent(out) :: stat

      allocate(buf(n), stat=stat)
      if (stat == 0) then
         read(io, iostat=stat) buf
      end if
   end subroutine read_buf
end module gap_unformatted_read_char_array_descriptor_mod

program gap_unformatted_read_char_array_descriptor
   use gap_unformatted_read_char_array_descriptor_mod
   implicit none
   integer, parameter :: n = 64
   character(len=1) :: src(n)
   character(len=1), allocatable :: buf(:)
   integer :: io, i, stat

   do i = 1, n
      src(i) = achar(65 + mod(i - 1, 26))
   end do

   open(newunit=io, status="scratch", form="unformatted", access="stream", &
      & iostat=stat)
   if (stat /= 0) error stop 1

   write(io, iostat=stat) src
   if (stat /= 0) error stop 2

   rewind(io, iostat=stat)
   if (stat /= 0) error stop 3

   call read_buf(io, n, buf, stat)
   close(io)

   if (stat /= 0) error stop 4
   if (.not. allocated(buf)) error stop 5
   if (size(buf) /= n) error stop 6
   do i = 1, n
      if (buf(i) /= src(i)) error stop 7
   end do

   print '(A)', "PASS"
end program gap_unformatted_read_char_array_descriptor
