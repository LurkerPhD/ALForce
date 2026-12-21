! gap_mixed_deferred_tbp_alloc_char_out — abstract base class with deferred TBP
! whose abstract interface has a deferred-length allocatable character intent(out) dummy.
module gap_dtbp_abc_mod
   implicit none
   private

   public :: abstract_lexer

   type, abstract :: abstract_lexer
   contains
      procedure(get_info_iface), deferred :: get_info
   end type abstract_lexer

   abstract interface
      subroutine get_info_iface(lexer, meta, output)
         import :: abstract_lexer
         class(abstract_lexer), intent(in) :: lexer
         character(len=*), intent(in) :: meta
         character(len=:), allocatable, intent(out) :: output
      end subroutine get_info_iface
   end interface

end module gap_dtbp_abc_mod
