! gap_abi_call_c_ptr_by_ref — forwarding a `type(c_ptr), value, intent(in)`
! dummy to a module procedure taking `type(c_ptr), intent(in)` (non-VALUE)
! loses one level of indirection when lowered through `f2c::abi_call`.
!
! Source: 035-dftbplus `src/dftbp/api/capi.F90` (`c_DftbPlus_init` calling
! `handleOutputFile_(outputFileName, instance%outputFile)`).
!
! Lowering emits `void* _f2c_arg_0_value = p;` and wraps it in `CppF2CArg`,
! which `bound_call.py` unwraps inside `f2c::abi_call(...)`.  In
! `runtime/f2c_call_helpers.h`, `f2c::detail::to_abi_arg` matches
! `std::is_pointer_v<void*>` and returns the pointer VALUE (`0x0` for
! `c_null_ptr`, or the pointee address) instead of `&_f2c_arg_0_value`,
! while the callee dereferences `*static_cast<void**>(_p_p)` -> SIGSEGV on
! `c_null_ptr` and reads pointee bytes as a pointer for non-null `c_ptr`.
!
! Fortran: PASS (all 4 configs: gfortran/ifort x i4/i8)
! alforce: FAIL (SIGSEGV in callee)

module gap_abi_call_c_ptr_by_ref_m
  use, intrinsic :: iso_c_binding, only : c_associated, c_f_pointer, c_int, c_ptr
  implicit none
  private
  public :: entry_sub

contains

  subroutine entry_sub(p, out_val) bind(C, name='gap_cptr_entry')
    type(c_ptr), value, intent(in) :: p
    integer(c_int), intent(out) :: out_val
    call inspect_ptr(p, out_val)
  end subroutine entry_sub

  subroutine inspect_ptr(p, out_val)
    type(c_ptr), intent(in) :: p
    integer(c_int), intent(out) :: out_val
    integer(c_int), pointer :: iv
    if (c_associated(p)) then
      call c_f_pointer(p, iv)
      out_val = iv
    else
      out_val = 0_c_int
    end if
  end subroutine inspect_ptr

end module gap_abi_call_c_ptr_by_ref_m

program gap_abi_call_c_ptr_by_ref
  use, intrinsic :: iso_c_binding, only : c_int, c_loc, c_null_ptr
  use gap_abi_call_c_ptr_by_ref_m, only : entry_sub
  implicit none
  integer(c_int), target :: target_val
  integer(c_int) :: r_null, r_nonnull

  target_val = 42_c_int
  call entry_sub(c_null_ptr, r_null)
  call entry_sub(c_loc(target_val), r_nonnull)

  if (r_null == 0_c_int .and. r_nonnull == 42_c_int) then
    print *, 'PASS'
  else
    print *, 'FAIL', r_null, r_nonnull
  end if
end program gap_abi_call_c_ptr_by_ref
