! Track 4a e2e test: C_PTR and C_FUNPTR across BY_REFERENCE, VALUE,
! OPTIONAL (present & absent), and BIND(C) call boundaries.
module gap_abi_call_c_ptr_variants_m
  use, intrinsic :: iso_c_binding, only : c_associated, c_f_pointer, c_f_procpointer, &
       c_funloc, c_funptr, c_int, c_loc, c_null_funptr, c_null_ptr, c_ptr
  implicit none
  private
  public :: run_all

  abstract interface
    function int_fn_t(x) result(y)
      import :: c_int
      integer(c_int), intent(in) :: x
      integer(c_int) :: y
    end function int_fn_t
  end interface

contains

  function add_ten(x) result(y)
    integer(c_int), intent(in) :: x
    integer(c_int) :: y
    y = x + 10_c_int
  end function add_ten

  subroutine set_ptr_by_ref(p, t)
    type(c_ptr), intent(out) :: p
    integer(c_int), target, intent(in) :: t
    p = c_loc(t)
  end subroutine set_ptr_by_ref

  subroutine read_ptr_by_ref(p, out_val)
    type(c_ptr), intent(in) :: p
    integer(c_int), intent(out) :: out_val
    integer(c_int), pointer :: iv
    if (c_associated(p)) then
      call c_f_pointer(p, iv)
      out_val = iv
    else
      out_val = -1_c_int
    end if
  end subroutine read_ptr_by_ref

  subroutine read_ptr_opt(p, out_val)
    type(c_ptr), intent(in), optional :: p
    integer(c_int), intent(out) :: out_val
    integer(c_int), pointer :: iv
    if (present(p)) then
      if (c_associated(p)) then
        call c_f_pointer(p, iv)
        out_val = iv
      else
        out_val = -2_c_int
      end if
    else
      out_val = -3_c_int
    end if
  end subroutine read_ptr_opt

  subroutine read_funptr_by_ref(fp, x, y)
    type(c_funptr), intent(in) :: fp
    integer(c_int), intent(in) :: x
    integer(c_int), intent(out) :: y
    procedure(int_fn_t), pointer :: pf
    if (c_associated(fp)) then
      call c_f_procpointer(fp, pf)
      y = pf(x)
    else
      y = -10_c_int
    end if
  end subroutine read_funptr_by_ref

  subroutine bindc_entry(p, fp, out_p, out_fp) bind(C, name='gap_cptr_variants_entry')
    type(c_ptr), value, intent(in) :: p
    type(c_funptr), value, intent(in) :: fp
    integer(c_int), intent(out) :: out_p, out_fp
    call read_ptr_by_ref(p, out_p)
    call read_funptr_by_ref(fp, 5_c_int, out_fp)
  end subroutine bindc_entry

  subroutine run_all()
    integer(c_int), target :: v1, v2
    type(c_ptr) :: p
    integer(c_int) :: r1, r2, r3, r4, r5, r6, r7

    v1 = 42_c_int
    v2 = 99_c_int
    p = c_null_ptr

    call set_ptr_by_ref(p, v1)
    call read_ptr_by_ref(p, r1)
    call read_ptr_opt(p, r2)
    call read_ptr_opt(c_null_ptr, r3)
    call read_ptr_opt(out_val=r4)
    call bindc_entry(c_loc(v2), c_funloc(add_ten), r5, r6)
    call read_funptr_by_ref(c_null_funptr, 5_c_int, r7)

    if (r1 == 42_c_int .and. r2 == 42_c_int .and. r3 == -2_c_int .and. &
        r4 == -3_c_int .and. r5 == 99_c_int .and. r6 == 15_c_int .and. &
        r7 == -10_c_int) then
      print *, 'PASS'
    else
      print *, 'FAIL', r1, r2, r3, r4, r5, r6, r7
    end if
  end subroutine run_all

end module gap_abi_call_c_ptr_variants_m

program gap_abi_call_c_ptr_variants
  use gap_abi_call_c_ptr_variants_m, only : run_all
  implicit none
  call run_all()
end program gap_abi_call_c_ptr_variants
