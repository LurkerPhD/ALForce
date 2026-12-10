! gap_separate_module_proc_use_assoc — the module
!
! Source: benchmark/025-fftpack, src/fftpack.f90 + src/fftpack_utils.f90.
! `fftfreq`/`rfftfreq` are SEPARATE MODULE PROCEDURES (F2018 15.6.2.5): their
! interface bodies live in an unnamed `interface` block in the MODULE's
! specification part and are declared public, while their bodies live in a
! SUBMODULE.  Members of the module then `use fftpack, only: fftfreq`.
!
! F2018 15.4.3.2: "A separate module procedure is accessible by use
! association if and only if its interface body is declared in the
! specification part of a module and is public."  C.9.4 makes the point
! explicitly: an SMP is accessible "even if it is defined in a submodule."
!
! alforce's export build (src/passes/association_closure.py) collected the
! interface body as an `is_module_procedure` entry, which BOTH export paths
! skip: the external-iface-proc bucket skips it (`if ep.is_module_procedure:
! continue`) and the generic path keys it by generic name (empty here), so a
! NON-generic SMP name reached no export.  `use ... only: fftfreq` then
! reported "'fftfreq' is PRIVATE or missing in MODULE 'fftpack'" and the
! whole batch produced 0 .cpp.
module separate_proc_mod
    implicit none
    private
    public :: fftfreq, rfftfreq

    interface
        !> Separate module function, body in submodule separate_proc_sub.
        pure module function fftfreq(n) result(out)
            integer, intent(in) :: n
            integer, dimension(n) :: out
        end function fftfreq

        pure module function rfftfreq(n) result(out)
            integer, intent(in) :: n
            integer, dimension(n) :: out
        end function rfftfreq
    end interface
end module separate_proc_mod
