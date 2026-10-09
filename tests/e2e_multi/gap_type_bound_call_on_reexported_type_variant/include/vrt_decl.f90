! gap_type_bound_call_on_reexported_type_variant — the DECLARING module
! (not converted).
!
! Same shape as gap_type_bound_call_on_reexported_type (the re-export facade
! axis of json-fortran's json_module.F90 -> json_value_module.F90), with ONE
! extra declaration that makes the DISCRIMINATING axis observable:
!
!   ``vrt_other_t`` is a SECOND public derived type of the DECLARING module,
!   its binding is named ``vrt_pad``, and the facade re-exports ONLY
!   ``box_t``.  A fix that propagates a re-exported type by lifting the USE
!   import predicate — either off the target module's whole procedure set or
!   off the bindings of the structs it carries (including ones this USE does
!   not import) — leaks ``vrt_pad`` into the conversion's module-mangling
!   table, and the consumer's call to the TOP-LEVEL external ``vrt_pad``
!   (defined in vrt_driver.f90) is then emitted against
!   ``__vrt_decl_MOD_vrt_pad`` instead of ``vrt_pad_`` (and wrapped with
!   ``vrt_other_t``'s pass-object descriptor).
!
! The authority is the TYPE's own declaration: USE association carries a
! derived type together with the procedures it BINDS (F2018 12.5.1 — the
! binding is the type's access path) and nothing else.  ``vrt_other_t`` is
! not imported here, so neither it nor its binding travels.

module vrt_decl
    implicit none
    private
    public :: box_t, other_t

    type :: box_t
        real :: value = 0.0
    contains
        procedure :: put_real
        generic, public :: put => put_real
        procedure :: get_value
    end type box_t

    ! NOT imported by the facade (which re-exports box_t only).  Its binding
    ! shares a name with a top-level external the consumer calls; leaking it
    ! mis-mangles that call.
    type :: other_t
        real :: v = 0.0
    contains
        procedure :: vrt_pad
    end type other_t

contains

    subroutine put_real(self, v)
        class(box_t), intent(inout) :: self
        real, intent(in) :: v
        self%value = v
    end subroutine put_real

    function get_value(self) result(v)
        class(box_t), intent(in) :: self
        real :: v
        v = self%value
    end function get_value

    subroutine vrt_pad(self)
        class(other_t), intent(inout) :: self
        write(*, '(A,F0.2)') 'module pad ', self%v
    end subroutine vrt_pad

end module vrt_decl
