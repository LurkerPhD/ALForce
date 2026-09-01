! gap_implied_do_int_array_init_variant — discriminates the loop-variable
! substitution semantics from symbol-table / step-1 proxy fixes:
!   1) K is declared but never PARAMETER-initialized: a proxy that resolves
!      the body reference through the symbol table / param_values cannot
!      fold it (K is not a named constant), while the correct semantics
!      treats it as the data-implied-DO loop variable;
!   2) non-unit step (I=1,5,2): a step=1-only proxy emits the wrong list;
!   3) descending step (I=4,1,-1): same, reversed;
!   4) the loop variable I shadows a same-named module variable (I=7): a
!      proxy substituting the module symbol's value emits 7*10=70,210,350.
module gap_mod_v
integer :: i = 7
integer :: k
integer :: a(4) = (/(k, k=1,4)/)
integer :: b(3) = (/(i*10, i=1,5,2)/)
integer :: c(4) = (/(i, i=4,1,-1)/)
end module gap_mod_v

program gap_implied_do_int_array_init_variant
use gap_mod_v
implicit none
write(*, '(4I3)') a
write(*, '(3I4)') b
write(*, '(4I3)') c
end
