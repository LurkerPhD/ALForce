! Provenance: benchmark/035-dftbplus/dftbplus/src/dftbp/dftbplus/parser.F90 (lines 5895-5950)
! Root cause: Inside ASSOCIATE (inp => ctrl%mixerInp%broydenMixerInp), passing a
! scalar component inp%mixParam (and integer/logical components in sibling mixer
! branches) as an INTENT(OUT) actual argument produces a non-definable copy-in
! cast (static_cast<f2c_r8>(inp.mixparam) / static_cast<f2c_i4>(...) /
! static_cast<f2c_l4>(f2c::as_logical(...))) to f2c::abi_call. The callee writes
! to the temporary stack copy, leaving inp%mixParam at 0.0 and causing 320 SCC
! tests in dftbplus to fail to converge.
module m_gap_assoc_member_out
  implicit none
  type :: inner_t
    real(8) :: mix_param = 0.0d0
    integer :: n_gen = 0
    logical :: from_start = .false.
  end type inner_t

  type :: outer_t
    type(inner_t), allocatable :: broyden
  end type outer_t
contains
  subroutine set_real(val, def)
    real(8), intent(out) :: val
    real(8), intent(in) :: def
    val = def
  end subroutine set_real

  subroutine set_int(val, def)
    integer, intent(out) :: val
    integer, intent(in) :: def
    val = def
  end subroutine set_int

  subroutine set_log(val, def)
    logical, intent(out) :: val
    logical, intent(in) :: def
    val = def
  end subroutine set_log

  subroutine parse_mixer(o)
    type(outer_t), intent(inout) :: o
    allocate(o%broyden)
    associate (inp => o%broyden)
      call set_real(inp%mix_param, 0.2d0)
      call set_int(inp%n_gen, 6)
      call set_log(inp%from_start, .true.)
    end associate
  end subroutine parse_mixer
end module m_gap_assoc_member_out

program gap_associate_member_out_arg_copy
  use m_gap_assoc_member_out
  implicit none
  type(outer_t) :: o
  logical :: ok

  call parse_mixer(o)
  ok = (abs(o%broyden%mix_param - 0.2d0) < 1.0d-12) .and. &
       (o%broyden%n_gen == 6) .and. &
       o%broyden%from_start
  if (ok) then
    write(*, '(A)') 'PASS'
  else
    write(*, '(A,F8.4,A,I0,A,L1)') 'FAIL mix=', o%broyden%mix_param, &
      ' gen=', o%broyden%n_gen, ' start=', o%broyden%from_start
    stop 1
  end if
end program gap_associate_member_out_arg_copy
