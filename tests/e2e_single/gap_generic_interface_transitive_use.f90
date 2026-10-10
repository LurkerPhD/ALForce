! Originating production failure:
!   corpus 016-json-fortran, stem test/jf_test_34.F90, state F2C_FAIL
!   error[H008]: unit 'TEST_34' contains an untyped expression
!                (HirFunctionCall): ExprTypeResolutionPass left cpp_type=None
!   -> generator error, no .cpp produced
!
! Source shape (json-fortran):
!   src/json_value_module.F90:965   interface json_core
!                                     module procedure initialize_json_core
!                                   end interface
!   src/json_module.F90:71          use json_value_module      ! facade re-export
!   test/jf_test_34.F90:48          json = json_core( escape_solidus = .true., &
!                                                     stop_on_error = .true.)
!     -- the generic interface `json_core` is declared in json_value_module;
!        the caller reaches it through the FACADE module json_module, which
!        only does `use json_value_module` (use association re-exports a
!        public generic interface, F2018 11.2.2).  The reference is a
!        FUNCTION reference (it is the right-hand side of an assignment),
!        so the generic name must resolve to the specific whose dummies the
!        actuals pick, and its result type is the specific's result type.
!
! Minimal core (one file, all units present):
!   a module declares a generic INTERFACE over two specifics and the caller
!   reaches the generic name through a SECOND module that merely USEs the
!   first.  Distinguishing axis (measured with the pipeline):
!     * one-hop  -- a call through the generic inside the module that USEs
!       the declaring module directly                      -> PASS (CONTROL)
!     * two-hop  -- a call through the generic in a unit that only USEs the
!       FACADE (which itself USEs the declaring module)    -> FAIL, H008
!   => failure iff the generic interface's name is reached through a
!      transitive USE chain, not a direct one.
!
! The one-hop call is the CONTROL: it must keep converting, so a fix that
! only handles the unit that directly USEs the declaring module is visible
! here.  Its printed value is checked by the self-check below.
!
! Mechanism (measured, read-only, at the failure point):
!   the generic name SURVIVES to the emitter, i.e. it was never rewritten to
!   the specific it dispatches to.  Two observations pin the layer:
!     * this reference is an expression, so the survived name reaches the
!       H008 gate as an untyped HirFunctionCall -> no .cpp at all;
!     * the SAME two-hop shape written as a generic SUBROUTINE call
!       (`call gen(41, i)`) passes the H008 gate (a HirCall is not an
!       expression) and emits `gen(41, i);` verbatim -- the generic name is
!       not a C++ symbol, so the .cpp cannot compile.  Same defect, a
!       symptom that shows only one stage later.
!   => the authority is whichever pass rewrites a generic name to its
!      specific (the generic-interface resolution pass, which decides its
!      visibility from the unit's OWN use statements); it is the visibility
!      of the DECLARING module through the facade that is lost, not the
!      node's type.
!
! Semantics authority: use association is transitive for the entities a USEd
! module re-exports (F2018 11.2.2 / 19.3.1); nothing about the INTERMEDIATE
! hop may decide whether the generic name resolves.  The distinct ROLES of
! the specifics (INTEGER vs REAL dummy) keep the generic genuinely generic:
! the call cannot be satisfied by simply naming one specific.
!
! Fortran: PASS (gfortran, i4 and i8: prints one-hop=42 / two-hop=42 /
!          SELF-CHECK PASS)
! alforce: FAIL (error[H008], no .cpp produced)

module gap_gi_spec_mod
  implicit none
  private
  public :: gen
  interface gen
    module procedure gen_i, gen_r
  end interface
contains
  function gen_i(k) result(v)
    integer, intent(in) :: k
    integer :: v
    v = k + 1
  end function gen_i
  function gen_r(x) result(v)
    real, intent(in) :: x
    real :: v
    v = x + 1.0
  end function gen_r
end module gap_gi_spec_mod

! The facade re-exports the generic interface by use association alone
! (json-fortran: json_module re-exports json_value_module's `json_core`).
module gap_gi_facade_mod
  use gap_gi_spec_mod
  implicit none
  public
contains
  subroutine one_hop(v)
    integer, intent(out) :: v
    ! CONTROL: the direct user of the declaring module resolves today.
    v = gen(41)
  end subroutine one_hop
end module gap_gi_facade_mod

program gap_generic_interface_transitive_use
  use gap_gi_facade_mod
  implicit none
  integer :: one, two

  call one_hop(one)
  ! The failing position: the same generic name, one USE hop further away.
  two = gen(41)

  write (*, '(A,I0)') 'one-hop=', one
  write (*, '(A,I0)') 'two-hop=', two
  if (one == 42 .and. two == 42) then
     write (*, '(A)') 'SELF-CHECK PASS'
  else
     write (*, '(A)') 'SELF-CHECK FAIL'
  end if
end program gap_generic_interface_transitive_use
