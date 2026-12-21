! gap_mixed_deferred_tbp_alloc_char_out — converted C++ consumer.
! Source: benchmark/028-tblite/tblite/build/_deps/toml-f-src/src/tomlf/de/parser.f90
! Prod cycle: build/_deps/toml-f-src/src/tomlf/de/parser.f90
!             failure: CRASHED tftest and tblite suite (SIGSEGV in tomlf_de_lexer::get_info
!             and tomlf_de_lexer::extract_string: hidden length pointer _output=0x0)
!
! Calls a deferred type-bound procedure on `class(abstract_lexer)` whose abstract
! interface declares `character(len=:), allocatable, intent(out) :: output`.
subroutine run_consumer(lexer, ok)
   use gap_dtbp_abc_mod, only: abstract_lexer
   use gap_dtbp_lexer_mod, only: concrete_lexer
   implicit none
   class(abstract_lexer), intent(inout) :: lexer
   integer, intent(out) :: ok
   character(len=:), allocatable :: filename

   ok = 0
   select type (lexer)
   type is (concrete_lexer)
      ok = 0
   end select
   call lexer%get_info("filename", filename)
   if (.not. (allocated(filename) .and. len(filename) == 9 &
       .and. filename == 'test.toml')) return

   ! Call again when already allocated to a different length
   filename = 'X'
   call lexer%get_info("filename", filename)
   if (.not. (allocated(filename) .and. len(filename) == 9 &
       .and. filename == 'test.toml')) return

   ok = 1
end subroutine run_consumer
