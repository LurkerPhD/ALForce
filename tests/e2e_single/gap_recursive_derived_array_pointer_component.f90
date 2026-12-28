! Recursive derived type with a self-referential deferred-shape array pointer
! component (`type(node_t), dimension(:), pointer :: branches => null()`).
! Lowers to `f2c::array<node_t, 1, f2c::abi>` (`f2c::fortran_array<node_t, 1>`)
! inside `struct node_t` while `node_t` is still an incomplete type.
! Instantiating `fortran_array<node_t, 1>` eagerly instantiates `arr<node_t, 1>`
! via non-dependent member return types (`typename arr<T, Rank>::row_proxy`),
! which evaluates `std::is_trivially_copyable_v<node_t>` and `sizeof(node_t)`
! on the incomplete type `node_t`.
! Reproduces openfast FVW_VortexTools.h (`struct t_node` / `branches`) baseline BUILD_FAIL.
module gap_rec_derived_arr_ptr_mod
  implicit none

  type :: node_t
    integer :: val = 0
    type(node_t), dimension(:), pointer :: branches => null()
  end type node_t

contains

  recursive subroutine sum_tree(node, total)
    type(node_t), intent(in) :: node
    integer, intent(inout) :: total
    integer :: i

    total = total + node%val
    if (associated(node%branches)) then
      do i = 1, size(node%branches)
        call sum_tree(node%branches(i), total)
      end do
    end if
  end subroutine sum_tree

  recursive subroutine free_tree(node)
    type(node_t), intent(inout) :: node
    integer :: i

    if (associated(node%branches)) then
      do i = 1, size(node%branches)
        call free_tree(node%branches(i))
      end do
      deallocate(node%branches)
      nullify(node%branches)
    end if
  end subroutine free_tree

end module gap_rec_derived_arr_ptr_mod

program gap_recursive_derived_array_pointer_component
  use gap_rec_derived_arr_ptr_mod
  implicit none

  type(node_t) :: root
  integer :: total
  logical :: init_assoc, mid_assoc, end_assoc

  init_assoc = associated(root%branches)
  root%val = 1

  allocate(root%branches(2))
  root%branches(1)%val = 10
  root%branches(2)%val = 20

  allocate(root%branches(1)%branches(1))
  root%branches(1)%branches(1)%val = 100

  mid_assoc = associated(root%branches)

  total = 0
  call sum_tree(root, total)

  call free_tree(root)
  end_assoc = associated(root%branches)

  print '(L1,1X,L1,1X,L1,1X,I0)', init_assoc, mid_assoc, end_assoc, total
  if ((.not. init_assoc) .and. mid_assoc .and. (.not. end_assoc) .and. total == 131) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
    stop 1
  end if
end program gap_recursive_derived_array_pointer_component
