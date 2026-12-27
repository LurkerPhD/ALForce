! Minimal reproducer from build_openfast (WaveTank batch blocker
! modules/subdyn/src/SubDyn_Output.f90:239):
!   ConfigOutputNode_MKF_ID's first executable statement assigns to a
!   derived-type array component indexed by simple identifiers:
!     pLst%ElmIDs(iiNode, iStore) = iElem
! DeclarationCollectPass calls source_array_subscripts(target_node), which
! decodes MemberArrayRef into (member_name="ElmIDs", subscripts=(iiNode, iStore)),
! misclassifying the derived-type component assignment as a statement function
! named 'elmids'.
! Fails transpilation with:
!   error[E_UNBOUND]: statement function 'elmids' has no result type
!   error[E_UNBOUND]: statement function 'elmids' has incomplete types
module m_member_array_assign
  implicit none

  type :: mesh_aux_t
    integer, allocatable :: elmids(:,:)
    integer, allocatable :: elmnds(:,:)
  end type mesh_aux_t

  type :: outer_t
    type(mesh_aux_t) :: inner
  end type outer_t

  type :: fixed_box_t
    integer :: grid(2, 2) = 0
  end type fixed_box_t
contains
  subroutine set_elem_id(plst, ielem, iinode, istore)
    type(mesh_aux_t), intent(inout) :: plst
    integer, intent(in) :: ielem, iinode, istore
    plst%elmids(iinode, istore) = ielem
    plst%elmnds(iinode, istore) = 2
  end subroutine set_elem_id

  subroutine set_nested_elem_id(wrap, ielem, iinode, istore)
    type(outer_t), intent(inout) :: wrap
    integer, intent(in) :: ielem, iinode, istore
    wrap%inner%elmids(iinode, istore) = ielem
  end subroutine set_nested_elem_id
end module m_member_array_assign

subroutine set_fixed_grid_implicit(box, i, j, val)
  use m_member_array_assign, only: fixed_box_t
  type(fixed_box_t), intent(inout) :: box
  integer, intent(in) :: i, j, val
  box%grid(i, j) = val
end subroutine set_fixed_grid_implicit

program gap_member_array_assign_not_stmt_func
  use m_member_array_assign
  implicit none
  type(mesh_aux_t) :: aux
  type(outer_t) :: wrap
  type(fixed_box_t) :: fbox

  allocate(aux%elmids(2, 2), aux%elmnds(2, 2))
  aux%elmids = 0
  aux%elmnds = 0
  call set_elem_id(aux, 42, 2, 1)

  allocate(wrap%inner%elmids(2, 2))
  wrap%inner%elmids = 0
  call set_nested_elem_id(wrap, 99, 1, 2)

  call set_fixed_grid_implicit(fbox, 2, 2, 77)

  print '(a,i0)', 'elmids=', aux%elmids(2, 1)
  print '(a,i0)', 'elmnds=', aux%elmnds(2, 1)
  print '(a,i0)', 'nested=', wrap%inner%elmids(1, 2)
  print '(a,i0)', 'fixed=', fbox%grid(2, 2)
end program gap_member_array_assign_not_stmt_func
