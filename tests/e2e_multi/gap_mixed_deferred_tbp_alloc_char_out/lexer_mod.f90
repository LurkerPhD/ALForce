! gap_mixed_deferred_tbp_alloc_char_out — native-Fortran concrete implementation.
module gap_dtbp_lexer_mod
   use gap_dtbp_abc_mod, only: abstract_lexer
   implicit none
   private

   public :: concrete_lexer

   type, extends(abstract_lexer) :: concrete_lexer
      character(len=:), allocatable :: filename
   contains
      procedure :: get_info => concrete_get_info
   end type concrete_lexer

contains

   subroutine concrete_get_info(lexer, meta, output)
      class(concrete_lexer), intent(in) :: lexer
      character(len=*), intent(in) :: meta
      character(len=:), allocatable, intent(out) :: output

      select case (meta)
      case ("filename")
         if (allocated(lexer%filename)) output = lexer%filename
      end select
   end subroutine concrete_get_info

end module gap_dtbp_lexer_mod
