! gap_positional_io_unit_module_param — positional unit specifiers in FLUSH,
! REWIND, BACKSPACE, ENDFILE, and CLOSE referencing a module PARAMETER integer
! fail to compile because the reference is emitted as F2C_ABI_MODULE(mod, name)
! instead of folding the parameter's constant value.
!
! Source: build_dftbplus/f2c_log/baseline.log (035-dftbplus [191/373])
!   * Producer: build_dftbplus/origin_release/build/src/dftbp/common/globalenv.f90
!       use, intrinsic :: iso_fortran_env, only : error_unit, output_unit
!       integer, parameter :: stdOut0 = output_unit
!     Generated globalenv.cpp:21 emits file-scope `constexpr f2c_i4 stdout0 = 6;`
!     and globalenv.h does not export parameter constants.
!   * Consumer: build_dftbplus/origin_release/build/src/dftbp/io/message.f90
!       use dftbp_common_globalenv, only : abortProgram, stdOut0, synchronizeAll
!       write(stdOut0, '(1a)') 'ERROR!'   ! lowered to f2c::write(6, ...)
!       flush(stdOut0)                    ! lowered to f2c::flush(F2C_ABI_MODULE(dftbp_common_globalenv, stdout0))
!   * g++ error:
!       error: '__dftbp_common_globalenv_MOD_stdout0' was not declared in this scope
!
! Root cause:
!   * For WRITE/READ, statement_kernel.py populates `internal_file` with the
!     Identifier AST node so _stmt_io.py lowers it through lower_bound_expr(),
!     folding module PARAMETER `stdOut0` to 6. Keyword `flush(unit=stdOut0)` also
!     stores a SourceChild -> IOExpressionControl -> lower_bound_expr() -> 6.
!   * For positional FLUSH/REWIND/BACKSPACE/ENDFILE/CLOSE, statement_kernel.py
!     stores only a bare SyntaxScalar("stdOut0"), so _op_plan_io.py emits
!     IOReferenceControl and _stmt_io.py:_io_unit_str (lines 476-484) calls
!     module_var_ref_expr() directly without checking/folding PARAMETER constants.
!   * Pre-existing bug (predates commit dfac3edba: _resolve_io_var_name previously
!     called module_var_ref_expr() directly as well).
!
! Fortran:   PASS (gfortran/ifort x i4/i8 exit 0, stdout PASS, empty stderr)
! alforce:   FAIL (BUILD_FAIL — '__..._MOD_stdout0' was not declared in this scope)

module gap_pos_io_unit_param_mod
  use, intrinsic :: iso_fortran_env, only : output_unit
  implicit none
  private
  public :: stdOut0, scratch_unit
  integer, parameter :: stdOut0 = output_unit
  integer, parameter :: scratch_unit = 42
end module gap_pos_io_unit_param_mod

program gap_positional_io_unit_module_param
  use gap_pos_io_unit_param_mod, only : stdOut0, scratch_unit
  implicit none
  character(len=16) :: line

  write(stdOut0, '(a)') 'FLUSH_OK'
  flush(stdOut0)

  open(unit=scratch_unit, status='scratch', form='formatted')
  write(scratch_unit, '(a)') 'HELLO'
  flush(scratch_unit)
  rewind(scratch_unit)
  read(scratch_unit, '(a)') line
  if (trim(line) /= 'HELLO') stop 1
  backspace(scratch_unit)
  line = ''
  read(scratch_unit, '(a)') line
  if (trim(line) /= 'HELLO') stop 2
  endfile(scratch_unit)
  close(scratch_unit)

  print '(a)', 'PASS'
end program gap_positional_io_unit_module_param
