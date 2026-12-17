! ------------------------------------------------------------------------
! gap_alloc_char_dummy_arg_hoisted_abi.f90
! Source: benchmark/027-dftd4/dftd4/build/_deps/mctc-lib-src/src/mctc/io/read/
!         ctfile.f90 (subroutine next_v30 -> call next_line(unit, line, ...,
!         iomsg) where `line` and optional `iomsg` are
!         `character(len=:), allocatable, intent(out)`).
! Failure: BUILD_FAIL -- mixed dftd4 build
!   ctfile.cpp:1225: error: expected ')' before '.' token (macro expansion)
!   ctfile.cpp:1229: error: cannot convert 'f2c_i4*' to 'f2c::f2c_len_t*'
! ------------------------------------------------------------------------
! Root cause:
!   The ABI argument for a deferred-length allocatable CHARACTER dummy is the
!   two-argument macro F2C_ABI_ALLOC_CHAR_DUMMY_ARG(obj) ->
!   (obj.abi_pstr()), (obj.abi_plen()).  When the same call ALSO has another
!   allocatable INTENT(OUT) actual (here the optional `msg`, mirroring
!   next_line's optional `iomsg`), _apply_intent_out_deallocs /
!   _hoist_non_trivial_arg_for_intent_out in lowering/bound_call.py treats the
!   macro call as a single non-trivial expression and hoists it into
!     decltype(auto) _f2c_io_val_0 = F2C_ABI_ALLOC_CHAR_DUMMY_ARG(_f2c_arg_...);
!   (a) the expansion is a top-level comma expression inside a declaration,
!       which is a parse error, and
!   (b) the macro must expand to TWO call arguments at the call site, so
!       hoisting it into one variable cannot be correct.
!
! Fortran: PASS (all 4 configs; prints PASS)
! alforce: FAIL (generated .cpp does not compile)
! ------------------------------------------------------------------------
module gap_alloc_char_dummy_mod
   implicit none
contains
   subroutine fill_line(line, msg)
      character(len=:), allocatable, intent(out) :: line
      character(len=:), allocatable, intent(out), optional :: msg

      allocate(character(len=3) :: line)
      line = 'abc'
      if (present(msg)) then
         allocate(character(len=2) :: msg)
         msg = 'ok'
      end if
   end subroutine fill_line
end module gap_alloc_char_dummy_mod

program gap_alloc_char_dummy_arg_hoisted_abi
   use gap_alloc_char_dummy_mod
   implicit none
   character(len=:), allocatable :: s
   character(len=:), allocatable :: o

   call fill_line(s, o)

   if (allocated(s) .and. allocated(o)) then
      if (s == 'abc' .and. o == 'ok') then
         write(*, '(A)') 'PASS'
      else
         write(*, '(A)') 'FAIL'
         stop 1
      end if
   else
      write(*, '(A)') 'FAIL'
      stop 1
   end if
end program gap_alloc_char_dummy_arg_hoisted_abi
