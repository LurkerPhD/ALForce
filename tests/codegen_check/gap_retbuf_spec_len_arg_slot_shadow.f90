! CODEGEN_CHECK
! gap_retbuf_spec_len_arg_slot_shadow.f90 — nested call inside f2c::retbuf
! result-length lambda reuses and shadows the outer call's _f2c_arg_0_value
! slot, emitting self-initialization `str_t _f2c_arg_0_value = _f2c_arg_0_value;`.
!
! Originating production failure:
!   corpus 035-dftbplus, stem src/dftbp/dftbplus/parser.f90 (readGrid, lines 6392/6413/6431/6451)
!   build_dftbplus/bisect_logs/060.log: 4/434 tests abort with SIGABRT (exit 134):
!     app/dftb+/analysis/H2O_ESP
!     app/dftb+/analysis/H2O_mdESP
!     app/dftb+/analysis/10-0Ctube_ESP
!     app/dftb+/analysis/Ga4As4_ESP
!   gdb backtrace (H2O_ESP):
!     terminate called after throwing an instance of 'std::length_error'
!       what():  basic_string::_M_replace_aux
!     #12 f2c::fstring_dyn::resize -> #14 f2c::retbuf
!     #16 __dftbp_dftbplus_parser_MOD_readgrid (parser.cpp:8854)
!   Emitted C++ in parser.cpp:8849-8854:
!     string _f2c_arg_0_value = modifier;
!     f2c::fstring_dyn _f2c_retbuf_s_to_c_6 = f2c::retbuf([&]() -> f2c_i4 {
!     string _f2c_arg_0_value = _f2c_arg_0_value;
!     auto _f2c_call_result = f2c::abi_call(F2C_ABI_MODULE(xmlf90_strings, len_s), _f2c_arg_0_value);
!     return _f2c_call_result;
!     }());
!
! Root cause:
!   When a CHARACTER function's result length is a specification expression
!   calling another function on its derived-type INTENT(IN) dummy (e.g.
!   `character(len=str_len(s))`), and the caller materializes argument 0 into
!   `_f2c_arg_0_value` (making `before` non-empty so lowering takes the
!   `f2c::retbuf(...)` IIFE path instead of `f2c::call_char_ret`),
!   `_try_bind_scalar_spec_alias` binds the callee dummy name to the outer
!   `_f2c_arg_0_value`. Inside the nested `f2c::retbuf` length lambda,
!   argument 0 of `str_len` also gets slot name `_f2c_arg_0_value`, shadowing
!   the outer variable and reading uninitialized stack memory as its own
!   initializer (`-Wuninitialized`).
!
!   The same self-initialization pattern also exists in parser.cpp:8731..8906
!   and src/dftbp/common/filesystem.cpp:135,200,217.
!
! CHECK: NOT _f2c_arg_0_value = _f2c_arg_0_value;

module gap_retbuf_slot_shadow_m
  implicit none
  type :: str_t
    integer :: n = 0
    character(len=16) :: chars = ''
  end type str_t
contains
  pure function str_len(s) result(res)
    type(str_t), intent(in) :: s
    integer :: res
    res = s%n
  end function str_len

  pure function str_to_char(s) result(res)
    type(str_t), intent(in) :: s
    character(len=str_len(s)) :: res
    res = s%chars(1:str_len(s))
  end function str_to_char

  subroutine check(s)
    type(str_t), intent(in) :: s
    if (str_to_char(s) == 'abc') then
      print '(A)', 'PASS'
    else
      print '(A)', 'FAIL'
    end if
  end subroutine check
end module gap_retbuf_slot_shadow_m

program gap_retbuf_spec_len_arg_slot_shadow
  use gap_retbuf_slot_shadow_m
  implicit none
  type(str_t) :: x
  x%n = 3
  x%chars = 'abc'
  call check(x)
end program gap_retbuf_spec_len_arg_slot_shadow
