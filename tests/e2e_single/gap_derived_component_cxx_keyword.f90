! gap_derived_component_cxx_keyword — a derived type's component named like a
! C++ keyword is emitted UNESCAPED as a C++ struct field.
!
! Failure mode (BUILD_FAIL on an all-C++ sweep): the struct definition in the
! generated header spells the component with its raw Fortran name, so the
! header does not compile at all:
!
!     struct kind_t {
!        f2c_i4 plain = 0;
!        f2c_i4 int = 16;      // error: expected unqualified-id before '='
!        f2c_i4 float = 15;    // error: expected unqualified-id before '='
!        f2c_i4 bool = 17;     // error: expected unqualified-id before '='
!     };
!
! Every use site (`x%int`) has the same hole, so escaping only the
! declaration would break the build differently — both must go through the
! ONE ABI mangler.
!
! Root cause (semantic authority): a C++ identifier is produced from a
! Fortran name by ``AbiTarget.safe_ident`` (src/abi/target.py), and every
! other name-producing path routes through it — local variables, module
! variables, COMMON members, EQUIVALENCE names, dummy arguments, derived-type
! NAMES (``derived_type_name``).  The derived type's COMPONENT path does not:
! the struct member is built from ``member.name.lower()`` and the member
! access from ``expr.member``, so neither the declaration nor its uses ever
! meet the mangler.
!
! Discriminating axis: the component name must be a C++ keyword (or a C
! library global name — the same authority's other class).  A name that needs
! no escape produces the same spelling on both paths and does not hit this.
!
! Provenance: benchmark/017-toml-f/tomlf/src/tomlf/de/token.f90, whose
! ``enum_token`` declares components ``float``, ``int`` and ``bool``; its
! generated token.h did not compile.
!
! Fortran:  PASS (gfortran i4/i8, compiles and runs, prints its own verdict)
! alforce:  FAIL (BUILD_FAIL — the generated struct member is a keyword)

module gap_cxx_keyword_mod
  implicit none
  private
  public :: kinds_t, kinds, token_t, stringify

  !> Components whose names are all C++ keywords, and whose declared defaults
  !> are what the generated struct must carry.
  type :: kinds_t
     integer :: plain = 0
     integer :: int = 16
     integer :: float = 15
     integer :: bool = 17
  end type kinds_t

  !> A named PARAMETER of that type: `kinds%int` is a constant-component
  !> reference (F2018 7.5.10.2 + 10.1.12), which the constant fold answers
  !> from the type definition.
  type(kinds_t), parameter :: kinds = kinds_t()

  !> A derived type whose component INITIALIZER references a keyword-named
  !> component of a named PARAMETER.
  type :: token_t
     integer :: kind = kinds%int
     integer :: len = 3
  end type token_t

contains

  !> Selects on a keyword-named component read.  The case labels are literal
  !> because a named PARAMETER's COMPONENT reference is a separate, unrelated
  !> gap (it is not folded in expression context, only the ``T(...)%c``
  !> structure-constructor form is), and this case is about the component
  !> NAME, not about that fold.
  pure function stringify(token) result(str)
    type(token_t), intent(in) :: token
    character(len=:), allocatable :: str

    select case (token%kind)
    case (16)
       str = "integer"
    case (15)
       str = "float"
    case (17)
       str = "bool"
    case default
       str = "other"
    end select
  end function stringify

end module gap_cxx_keyword_mod

program gap_derived_component_cxx_keyword
  use gap_cxx_keyword_mod
  implicit none
  type(token_t) :: tok
  type(kinds_t) :: k

  ! The component initializer reached through the keyword-named component of
  ! a named PARAMETER.
  print '(A,I0)', 'tok.kind=', tok%kind
  print '(A,A)', 'tok.str=', stringify(tok)
  print '(A,L1)', 'isint=', tok%kind == kinds%int

  ! Declared defaults of keyword-named components.
  k = kinds_t()
  print '(A,4(I0,1X))', 'default=', k%plain, k%int, k%float, k%bool

  ! Component WRITE, then READ back: the assignment target and the reference
  ! are the same spelling.
  k%int = 1
  k%float = 2
  k%bool = 3
  print '(A,4(I0,1X))', 'assigned=', k%plain, k%int, k%float, k%bool
  print '(A,I0)', 'sum=', k%int + k%float + k%bool

  ! Keyword structure constructor: the actual names a keyword-named
  ! component, and the omitted components keep their declared defaults.
  k = kinds_t(float=70, bool=80)
  print '(A,4(I0,1X))', 'ctor=', k%plain, k%int, k%float, k%bool

  if (tok%kind /= 16) stop 1
  if (stringify(tok) /= "integer") stop 2
  if (k%float /= 70 .or. k%bool /= 80 .or. k%int /= 16) stop 3
  if (k%int + k%float + k%bool /= 166) stop 4

  print '(A)', 'gap_derived_component_cxx_keyword: PASS'
end program gap_derived_component_cxx_keyword
