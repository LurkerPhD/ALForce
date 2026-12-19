module m_class_move_alloc_d2b
  implicit none
  type :: base_t
    integer :: id = 0
  end type base_t

  type, extends(base_t) :: child_t
    integer :: val = 0
  end type child_t
end module m_class_move_alloc_d2b

program gap_class_move_alloc_derived_to_base
  use m_class_move_alloc_d2b
  implicit none
  class(child_t), allocatable :: src
  class(base_t), allocatable :: dst

  allocate(src)
  src%id = 10
  src%val = 42
  call move_alloc(src, dst)

  if (allocated(src)) error stop 1
  if (.not. allocated(dst)) error stop 2
  print '(a,i0)', 'id=', dst%id
  select type (dst)
  type is (child_t)
    print '(a,i0)', 'val=', dst%val
  class default
    error stop 3
  end select
end program gap_class_move_alloc_derived_to_base
