!> Minimal reproduction for passing an ASSOCIATE name bound to an array section
!> (e.g., `associate (varvals => valary(i1:i2))` of an assumed-shape dummy
!> `valary(:)` or a strided section `a(1:5:2)`) as an actual argument to a
!> procedure with an explicit-shape dummy (`real(8) :: q(3)`).
!>
!> Root cause:
!> - `_lower_associate_construct` lowers `associate (varvals => valary(i1:i2))`
!>   to `auto varvals = valary({i1, i2});`, which is a `slice_view` (no `.data()`).
!> - At the call site `scale_vec(varvals)`, `_actual_is_section` in
!>   `src/alforce/passes/_op_plan_arg.py` checks `actual_tag` (`"Identifier"`),
!>   returning `False`, so `actual_is_noncontiguous` is `False` and
!>   `_adapt_section_or_copy_in` does not emit `f2c::arg_section(varvals, ...)`.
!> - `f2c_arg(varvals)` then falls through to the scalar fallback overload `&val`,
!>   passing the stack address of the `slice_view` object instead of the section's
!>   element buffer (and also losing copy-in/copy-out for strided sections).
module m_assoc_sec_arg
  implicit none
contains

  pure function scale_vec(q) result(c)
    real(8), intent(in) :: q(3)
    real(8)             :: c(3)
    c = 2.0d0 * q + 1.0d0
  end function scale_vec

  subroutine add_ten(q)
    real(8), intent(inout) :: q(3)
    q = q + 10.0d0
  end subroutine add_ten

  subroutine unpack_assumed(valary, i1, i2, out)
    real(8), intent(inout) :: valary(:)
    integer, intent(in)    :: i1, i2
    real(8), intent(out)   :: out(3)
    associate (varvals => valary(i1:i2))
      out = scale_vec(varvals)
      call add_ten(varvals)
    end associate
  end subroutine unpack_assumed

  subroutine unpack_strided(buf, out)
    real(8), intent(inout) :: buf(6)
    real(8), intent(out)   :: out(3)
    associate (odd => buf(1:5:2))
      out = scale_vec(odd)
      call add_ten(odd)
    end associate
  end subroutine unpack_strided

end module m_assoc_sec_arg

program gap_associate_section_explicit_arg
  use m_assoc_sec_arg
  implicit none
  real(8) :: a(6), b(6), res1(3), res2(3)
  logical :: ok

  a = [1.0d0, 2.0d0, 3.0d0, 4.0d0, 5.0d0, 6.0d0]
  call unpack_assumed(a, 3, 5, res1)

  b = [1.0d0, 2.0d0, 3.0d0, 4.0d0, 5.0d0, 6.0d0]
  call unpack_strided(b, res2)

  ok = all(abs(res1 - [7.0d0, 9.0d0, 11.0d0]) < 1.0d-12)
  ok = ok .and. all(abs(a - [1.0d0, 2.0d0, 13.0d0, 14.0d0, 15.0d0, 6.0d0]) < 1.0d-12)
  ok = ok .and. all(abs(res2 - [3.0d0, 7.0d0, 11.0d0]) < 1.0d-12)
  ok = ok .and. all(abs(b - [11.0d0, 2.0d0, 13.0d0, 4.0d0, 15.0d0, 6.0d0]) < 1.0d-12)

  if (ok) then
     print *, 'PASS'
  else
     print *, 'FAIL'
     stop 1
  end if
end program gap_associate_section_explicit_arg
