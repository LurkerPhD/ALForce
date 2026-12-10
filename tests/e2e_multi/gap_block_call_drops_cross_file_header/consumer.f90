! gap_block_call_drops_cross_file_header — the CALLER
!
! Both calls below resolve to procedures whose bodies live in gap_sub.f90, so
! their ABI symbols (`__gap_mod_MOD_twice_rk`, `__gap_mod_MOD_scale`) are
! declared in gap_sub.h.  The caller must therefore include gap_sub.h.
!
! Gap (reproduced: 025-fftpack test_fftpack_parseval.f90): when the call is
! inside a BLOCK construct, alforce drops that include.  The generated
! consumer.cpp includes only gap_mod.h and then refers to the symbols:
!
!   consumer.cpp: N: error: '__gap_mod_MOD_twice_rk' was not declared in this
!   scope
!
! Root cause: src/alforce/passes/name_export_plan.py builds
! `call_header_deps_by_scope` keyed by the CALL's own scope only; a call
! inside a BLOCK construct has the block's scope, so the dependency never
! reaches the enclosing procedure's unit scope.  `ref_header_deps_by_scope`
! (the variable-reference path) walks parent scopes for exactly this reason
! and is unaffected — the same code outside the BLOCK compiles and passes.
!
! Moving the two statements out of the BLOCK makes the case compile and run
! (measured); the BLOCK is what decides the verdict.
module consumer
    use gap_mod, only: twice, scale
    implicit none
contains
    subroutine consume(n, x)
        integer, intent(in) :: n
        real, intent(inout) :: x(n)
        real, allocatable :: y(:)
        block
            y = twice(x)
            call scale(x)
        end block
        x = x + y
    end subroutine consume
end module consumer
