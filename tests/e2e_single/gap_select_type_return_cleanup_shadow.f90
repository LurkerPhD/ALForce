! Provenance: benchmark/028-tblite/tblite/src/tblite/post_processing/xtb-ml/energy.f90
! (subroutine compute_features, lines 93, 158-193).
!
! When a procedure declares a local polymorphic allocatable variable `cont`,
! an inner `associate(cont => holder%dispersion)` + `select type(cont)` shadows
! `cont` with a non-allocatable reference (`d3_dispersion& cont` /
! `d4_dispersion& cont`). An early `return` inside the `type is` branch splices
! `state.exit_cleanup_stmts` verbatim using the unqualified name `cont`, so C++
! attempts `f2c::allocated(cont)`, `f2c::poly_finalize(cont)`, and
! `cont.deallocate()` on the shadowing `d3_dispersion&` / `d4_dispersion&`
! reference instead of the outer allocatable local `cont`.
module gap_st_ret_cleanup_mod
  implicit none

  integer :: local_fin_count = 0
  integer :: disp_fin_count = 0

  type :: container_type
     integer :: tag = 0
  end type container_type

  type, extends(container_type) :: local_item
     integer :: id = 0
  contains
     final :: finalize_local_item
  end type local_item

  type, extends(container_type) :: d3_dispersion
     integer :: val = 0
  contains
     final :: finalize_d3
  end type d3_dispersion

  type, extends(container_type) :: d4_dispersion
     integer :: val = 0
  contains
     final :: finalize_d4
  end type d4_dispersion

  type :: holder_type
     class(container_type), allocatable :: dispersion
  end type holder_type

contains

  subroutine finalize_local_item(self)
    type(local_item), intent(inout) :: self
    local_fin_count = local_fin_count + 1
  end subroutine finalize_local_item

  subroutine finalize_d3(self)
    type(d3_dispersion), intent(inout) :: self
    disp_fin_count = disp_fin_count + 1
  end subroutine finalize_d3

  subroutine finalize_d4(self)
    type(d4_dispersion), intent(inout) :: self
    disp_fin_count = disp_fin_count + 1
  end subroutine finalize_d4

  subroutine run_check(holder, early_ret, seen_val)
    type(holder_type), intent(inout) :: holder
    logical, intent(in) :: early_ret
    integer, intent(out) :: seen_val
    class(container_type), allocatable :: cont

    seen_val = -1
    allocate(local_item :: cont)
    select type (cont)
    type is (local_item)
       cont%id = 7
    end select

    if (allocated(holder%dispersion)) then
       associate(cont => holder%dispersion)
          select type (cont)
          type is (d3_dispersion)
             seen_val = cont%val
             if (early_ret) return
             seen_val = seen_val + 100
          type is (d4_dispersion)
             seen_val = cont%val
             if (early_ret) return
             seen_val = seen_val + 200
          end select
       end associate
    end if
  end subroutine run_check

end module gap_st_ret_cleanup_mod

program gap_select_type_return_cleanup_shadow
  use gap_st_ret_cleanup_mod
  implicit none
  type(holder_type) :: h
  integer :: seen_val
  logical :: ok

  ok = .true.

  allocate(d3_dispersion :: h%dispersion)
  select type (d => h%dispersion)
  type is (d3_dispersion)
     d%val = 42
  end select

  call run_check(h, .true., seen_val)
  if (seen_val /= 42) ok = .false.
  if (.not. allocated(h%dispersion)) ok = .false.
  if (local_fin_count /= 1) ok = .false.
  if (disp_fin_count /= 0) ok = .false.
  select type (d => h%dispersion)
  type is (d3_dispersion)
     if (d%val /= 42) ok = .false.
  class default
     ok = .false.
  end select
  deallocate(h%dispersion)

  allocate(d4_dispersion :: h%dispersion)
  select type (d => h%dispersion)
  type is (d4_dispersion)
     d%val = 99
  end select

  call run_check(h, .true., seen_val)
  if (seen_val /= 99) ok = .false.
  if (.not. allocated(h%dispersion)) ok = .false.
  if (local_fin_count /= 2) ok = .false.
  if (disp_fin_count /= 1) ok = .false.
  select type (d => h%dispersion)
  type is (d4_dispersion)
     if (d%val /= 99) ok = .false.
  class default
     ok = .false.
  end select

  if (ok) then
     print *, 'PASS', seen_val, local_fin_count, disp_fin_count
  else
     print *, 'FAIL', seen_val, local_fin_count, disp_fin_count
     stop 1
  end if
end program gap_select_type_return_cleanup_shadow
