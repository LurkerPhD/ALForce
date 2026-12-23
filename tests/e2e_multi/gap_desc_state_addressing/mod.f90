! Native Fortran module providing descriptor edge cases read and mutated
! by converted C++ code in driver.f90.
module gap_desc_state_mod
  implicit none
  integer, allocatable :: unalloc(:)
  integer, allocatable :: empty_arr(:)
  character(len=0), allocatable :: c0(:)
  integer, allocatable, target :: nb(:,:)
  integer, target :: base(6)
  type :: holder_t
    integer, pointer :: rev(:) => null()
    integer, pointer :: rowp(:) => null()
  end type holder_t
  type(holder_t) :: h
  integer, allocatable :: sel(:)
  integer, allocatable :: buf(:)
contains
  subroutine make_sel(x)
    integer, allocatable, intent(out) :: x(:)
    logical :: mask(5)
    integer :: ii
    mask = [.false., .true., .true., .true., .false.]
    x = pack([(ii, ii = 1, 5)], mask)
  end subroutine make_sel

  subroutine init_state()
    integer :: i, j
    allocate(empty_arr(1:0))
    allocate(c0(3))
    allocate(nb(-2:0, 0:2))
    do j = 0, 2
      do i = -2, 0
        nb(i, j) = (i + 3) * 10 + j
      end do
    end do
    base = [1, 2, 3, 4, 5, 6]
    h%rev => base(6:1:-2)
    h%rowp => nb(-1, :)
    call make_sel(sel)
    allocate(buf(2))
    buf = [7, 8]
  end subroutine init_state

  subroutine verify_after_cpp()
    integer :: i, j
    write(*, '(A,L1,1X,I0)') 'UNALLOC:', allocated(unalloc), size(unalloc)
    write(*, '(3(I0,1X))') unalloc
    write(*, '(A,6(I0,1X))') 'BASE:', base
    write(*, '(A,9(I0,1X))') 'NB:', ((nb(i, j), i = -2, 0), j = 0, 2)
    write(*, '(A,L1,1X,I0)') 'BUF:', allocated(buf), size(buf)
    write(*, '(4(I0,1X))') buf
  end subroutine verify_after_cpp

  subroutine check_char0_dummy(x)
    character(len=*), intent(in) :: x(:)
    write(*, '(A,I0,1X,I0)') 'C0DUMMY:', size(x), len(x)
  end subroutine check_char0_dummy
end module gap_desc_state_mod
