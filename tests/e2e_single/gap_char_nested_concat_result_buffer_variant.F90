! gap_char_nested_concat_result_buffer_variant — discriminating variant of
! gap_char_nested_concat_result_buffer.
!
! Same defect mechanism, isolated from the mixed-KIND generic so that no
! KIND selector is involved: the nesting is spelled with an ordinary
! CHARACTER-valued module function whose result length is a specification
! expression over ITS assumed-length dummies.
!
!   call take(catjoin(catjoin(x, y), z))
!
! The INNER ``catjoin`` call is the OUTER call's first actual, so the outer
! call's hidden result buffer is sized by a specification expression whose
! only operand is a CALL RESULT rather than a name.  In the base case that
! nesting arrives through the overloaded ``//`` operator; here it arrives
! through a plain reference, which is why a fix keyed on the operator
! spelling, on CHARACTER KIND, or on "the actual is a variable" cannot
! answer it.
!
! The variant exists to reject the proxy fix that keeps the historical
! ``_hir_is_call_free`` refusal for a call-valued actual (the outer call
! then falls back to an undeclared ``_f2c_retbuf_catjoin`` reference and the
! translation unit does not compile) instead of expanding the inner call's
! own result specifier.
!
! Fortran:  PASS (prints "... PASS [xyz] len=3")
! alforce (before the fix): FAIL (BUILD_FAIL: '_f2c_retbuf_catjoin' was not
! declared in this scope).

module gap_nested_concat_variant_mod
  implicit none
contains

  pure function catjoin(a, b) result(r)
    character(len=*), intent(in) :: a, b
    character(len=(len(a)+len(b))) :: r
    r = a // b
  end function catjoin

  subroutine take(t)
    character(len=*), intent(in) :: t
    if (len(t) == 3 .and. t == 'xyz') then
      write(*,'(A,A,A,I0,A)') &
        'gap_char_nested_concat_result_buffer_variant: PASS [', t, &
        '] len=', len(t), ' (expected 3)'
    else
      write(*,'(A,A,I0,A,I0,A)') &
        'gap_char_nested_concat_result_buffer_variant: FAIL [', t, &
        '] len=', len(t), ' (expected [xyz] len=3)'
      call exit(1)
    end if
  end subroutine take

  ! One statement, two nested calls of the SAME procedure, the inner one an
  ! actual of the outer.
  subroutine run(x, y, z)
    character(len=*), intent(in) :: x, y, z
    call take(catjoin(catjoin(x, y), z))
  end subroutine run

end module gap_nested_concat_variant_mod

program gap_char_nested_concat_result_buffer_variant
  use gap_nested_concat_variant_mod
  implicit none
  call run('x', 'y', 'z')
end program gap_char_nested_concat_result_buffer_variant
