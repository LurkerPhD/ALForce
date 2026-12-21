! CODEGEN_CHECK
! Source: build_tblite / build/_deps/toml-f-src/src/tomlf/de/lexer.f90
! Red: tblite/xtb-param (gfn2-xtb-c) hung >37s (baseline 0.042s) -> ctest exit 8
! Root cause: src/alforce/abi/calling.py binds INTENT(IN) derived-type dummies
! by VALUE (`const T x = *static_cast<T*>(_p_x);`) instead of by const
! reference (`const T& x = ...`). The by-value scalar rule exists to avoid
! `-fno-strict-aliasing` reloads of primitive scalars (see
! `intent_in_scalar_binds_by_value.f90`), NOT to deep-copy derived types
! containing allocatable arrays/strings. In toml-f's lexer, `peek`/`match`/
! `match_all` copied the entire `toml_lexer` (including `context%token` with
! 4162+ tokens, allocating 66KB per call) on every character/token match,
! spending >70% wall time in `sys` (`malloc`/`free`).
!
! CHECK: HAS const my_lexer& lexer = *static_cast<my_lexer*>(_p_lexer)
! CHECK: NOT const my_lexer lexer = *static_cast<my_lexer*>(_p_lexer)

module gap_intent_in_derived_mod
  implicit none

  type :: my_tok
    integer :: kind = 0
    integer :: first = 0
    integer :: last = 0
  end type my_tok

  type :: my_lexer
    character(len=:), allocatable :: chunk
    integer :: pos = 0
    type(my_tok), allocatable :: tokens(:)
  end type my_lexer

contains

  elemental pure function peek(lexer, pos) result(ch)
    type(my_lexer), intent(in) :: lexer
    integer, intent(in) :: pos
    character(len=1) :: ch
    if (pos <= len(lexer%chunk)) then
      ch = lexer%chunk(pos:pos)
    else
      ch = ' '
    end if
  end function peek

  pure function match_all(lexer, pos, kind) result(ok)
    type(my_lexer), intent(in) :: lexer
    integer, intent(in) :: pos(:)
    character(len=1), intent(in) :: kind(:)
    logical :: ok
    ok = all(peek(lexer, pos) == kind)
  end function match_all

end module gap_intent_in_derived_mod
