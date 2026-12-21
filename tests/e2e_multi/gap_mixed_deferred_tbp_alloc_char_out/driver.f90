! gap_mixed_deferred_tbp_alloc_char_out — Fortran driver (never converted).
! Verifies C++ -> native Fortran deferred TBP call with deferred-length
! ALLOCATABLE CHARACTER INTENT(OUT) dummy argument ABI.
program gap_mixed_deferred_tbp_alloc_char_out
   use gap_dtbp_lexer_mod, only: concrete_lexer
   implicit none
   interface
      subroutine run_consumer(lexer, ok)
         use gap_dtbp_abc_mod, only: abstract_lexer
         class(abstract_lexer), intent(inout) :: lexer
         integer, intent(out) :: ok
      end subroutine run_consumer
   end interface
   type(concrete_lexer) :: lexer
   integer :: ok

   lexer%filename = 'test.toml'
   ok = 0
   call run_consumer(lexer, ok)

   write(*, '(A,1X,I0)') 'RESULT:', ok
   if (ok == 1) then
      write(*, '(A)') 'PASS'
   else
      write(*, '(A)') 'FAIL'
      stop 1
   end if
end program gap_mixed_deferred_tbp_alloc_char_out
