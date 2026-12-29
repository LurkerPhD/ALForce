! Minimal reproducer from build_openfast (WaveTank batch blocker):
!   modules/nwtc-library/src/NWTC_Base.f90 (DLL_Type with TYPE(C_PTR) / TYPE(C_FUNPTR))
!   modules/externalinflow/src/ExternalInflow_Types.f90 (ExtInfw_*_C with TYPE(C_PTR))
!
! When lowering a derived-type assignment `b = a` where the derived type (or a
! nested component derived type) has an intrinsic-module derived component such
! as `TYPE(C_PTR)` or `TYPE(C_FUNPTR)` from `ISO_C_BINDING`,
! `_lower_single_assignment` (`bound_stmt.py`) calls
! `_has_any_comp_defined_assign` -> `_find_defined_assign_proc` ->
! `_defined_assign_proc_names` (`_stmt_alloc_ptr.py`), which unconditionally
! calls `program.node(comp_tid.defining_entity.declaration_node)`.  Intrinsic
! module derived types (`c_ptr`, `c_funptr`) have a synthetic declaration
! `NodeID(file_id=('intrinsic_module', 'ISO_C_BINDING'))` that is absent from
! `BoundProgram._node_map`, crashing transpile with `MissingBoundRecord`.
module m_derived_c_ptr_component_assign
  use iso_c_binding, only: c_ptr, c_funptr, c_null_ptr, c_null_funptr, c_int
  implicit none

  type :: dll_holder_t
    type(c_ptr) :: handle = c_null_ptr
    type(c_funptr) :: procs(2) = c_null_funptr
    integer :: tag = 0
  end type dll_holder_t

  type, bind(c) :: inner_c_t
    type(c_ptr) :: data_ptr = c_null_ptr
    integer(c_int) :: n = 0_c_int
  end type inner_c_t

  type :: outer_c_t
    type(inner_c_t) :: c_obj
    integer :: id = 0
  end type outer_c_t

  type :: counted_t
    integer :: val = 0
  contains
    procedure :: assign_counted
    generic :: assignment(=) => assign_counted
  end type counted_t

  type :: mixed_t
    type(c_ptr) :: raw = c_null_ptr
    type(counted_t) :: item
  end type mixed_t

contains

  subroutine assign_counted(lhs, rhs)
    class(counted_t), intent(out) :: lhs
    type(counted_t), intent(in) :: rhs
    lhs%val = rhs%val + 100
  end subroutine assign_counted

end module m_derived_c_ptr_component_assign

program gap_derived_c_ptr_component_assign
  use iso_c_binding, only: c_int, c_loc, c_associated
  use m_derived_c_ptr_component_assign
  implicit none

  integer(c_int), target :: x = 7_c_int
  integer(c_int), target :: y = 9_c_int
  type(dll_holder_t) :: d1, d2
  type(outer_c_t) :: o1, o2
  type(mixed_t) :: m1, m2

  d1%handle = c_loc(x)
  d1%tag = 42
  d2 = d1

  o1%c_obj%data_ptr = c_loc(y)
  o1%c_obj%n = 15_c_int
  o1%id = 3
  o2 = o1

  m1%raw = c_loc(x)
  m1%item%val = 5
  m2 = m1

  print '(a,i0,1x,i0,1x,i0)', 'dll=', d2%tag, &
      merge(1, 0, c_associated(d2%handle, d1%handle)), &
      merge(1, 0, c_associated(d2%procs(1)))
  print '(a,i0,1x,i0,1x,i0)', 'outer=', o2%id, int(o2%c_obj%n), &
      merge(1, 0, c_associated(o2%c_obj%data_ptr, o1%c_obj%data_ptr))
  print '(a,i0,1x,i0)', 'mixed=', m2%item%val, &
      merge(1, 0, c_associated(m2%raw, m1%raw))
end program gap_derived_c_ptr_component_assign
