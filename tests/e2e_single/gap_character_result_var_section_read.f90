! gap_character_result_var_section_read.f90 — a SECTION read of a CHARACTER
! function result variable is emitted with the Fortran name, which is never
! declared in the generated C++.
!
! Provenance (016-json-fortran, full-C++ mixed sweep — f2c_log/baseline.log,
! family "was not declared in this scope": `s_lower` 1x in
! src/json_string_utilities.cpp, `is_child_of` 1x and `ipos` 1x in
! src/json_value_module.cpp; the same family was carried, untaken, through
! rounds 18/19/20):
!
!   * src/json_string_utilities.F90:960-977  (lowercase_string)
!         pure function lowercase_string(str) result(s_lower)
!         character(kind=CK,len=(len(str))) :: s_lower
!         s_lower = str
!         do i = 1, len_trim(str)
!           j = index(upper,s_lower(i:i))        <- READ a section of the result
!           if (j>0) s_lower(i:i) = lower(j:j)   <- write a section of the result
!         end do
!     -> generated:  j = f2c::index<f2c_i4>(upper, s_lower({i, i}));
!        error: 's_lower' was not declared in this scope; did you mean 'tolower'?
!
!   * src/json_value_module.F90:11943-12092 (pop_char)
!         character(kind=CK,len=1),intent(out) :: c
!         integer(IK) :: ios
!         read(unit=unit,pos=json%ipos,iostat=ios) json%chunk
!     -> generated:  f2c::read(unit, ipos).pos(json).iostat(ios), json.chunk;
!        error: 'ipos' was not declared in this scope; did you mean 'ios'?
!     (Recorded for the log's family accounting only — `ipos` is a READ
!      position specifier, not a function result.  It was NOT reduced to a
!      reproduction here, so this case does not claim its root cause.)
!   * `is_child_of` (json_value_module.F90:2938-2972) shares only the log's
!     family name: it is a LOGICAL result variable assigned from inside the
!     function's own CONTAINS'd subroutine, i.e. host association of a result
!     name across a nested procedure — a different mechanism, also not claimed
!     here.
!
! Root-cause shape: a CHARACTER result variable is not a local the emitter
! declares — it is bound by the function HEADER.  Its C++ spelling is the
! hidden result parameter `_ret_<name>_`, materialized in the body prologue by
! the `_ret_<name>_ = <result var>;` line.  When the body READS a SECTION of
! it, the reference is emitted as the Fortran name (`s_lower({i, i})`) instead
! of that prologue binding; nothing named `s_lower` exists in the emitted
! scope, so the reference dangles.  (The module-procedure form is used on
! purpose: it is the corpus shape, and it lowers to `F2C_ABI_MODULE(...)` void
! functions with a hidden result parameter.  The same procedures written
! inside `program ... contains` lower to lambdas and drag in two UNRELATED
! defects — `use of '<name>' before deduction of 'auto'` for the recursion,
! and a bogus `f2c::fstring<-1>` instantiation — which would point the verdict
! at the wrong root cause.)
!
! Discriminating axis = HOW the result variable is read.  Measured on this
! file's shapes (each emitted from a probe of the same form):
!
!   * section READ as a CALL argument    (`index(low(i:i), ...)`) -> dangles
!   * section READ as an assignment RHS  (`ch = first_of(1:1)`)    -> dangles
!   * section READ in a comparison       (`if (up(i:i) == 'e')`)   -> dangles
!   * section WRITE                      (`up(i:i) = 'E'`)         -> correct
!   * whole-variable READ                (`out = full`)            -> correct
!   * the prologue's own `low = str`                                -> correct
!
! so the defect is the READ path of the section lowerer, not CHARACTER results
! in general.  Three further points are pinned on purpose:
!
!   * Both declaration shapes are exercised — an explicit RESULT clause
!     (`result(low)`) and a function whose own name IS the result variable —
!     because the two spell the name in different places, so a fix keyed on
!     only one of them must still fail here.
!   * All three dangling read contexts appear (call argument, assignment RHS,
!     comparison), because they are different reference emitters.
!   * The controls are the genuine negatives: a pure-INTEGER result variable
!     read whole, a whole-variable READ of a CHARACTER result, and a section
!     WRITE of a CHARACTER result — all three compile today, so the gap is not
!     "a function result variable cannot be named in its own body".
!
! Fortran:  PASS (compiles and runs under the suite flags, prints "PASS")
! alforce:  FAIL (BUILD_FAIL: 'low' / 'first_of' / 'up' were not declared)
!
! Source is FREE form (.f90): the suite forbids FIXED_FORMAT tags, and the
! corpus function is free form too.
module gap_character_result_var_section_read_mod
  implicit none
contains

  ! (1) RESULT clause (`low`).  Section READ as a call argument, section WRITE
  !     beside it — the corpus shape verbatim.
  pure function mark_upper(str) result(low)
    character(len=*), intent(in) :: str
    character(len=(len(str)))    :: low
    character(len=1)             :: probe
    integer                      :: i
    low = str
    probe = 'A'
    do i = 1, len(low)
      ! section READ of the result variable, as a CALL argument
      if (index(low(i:i), probe) > 0) low(i:i) = '!'
    end do
  end function mark_upper

  ! (2) no RESULT clause: `first_of` IS the result variable (Fortran standard,
  !     same authority as the RESULT clause).  Section READ as an assignment RHS.
  function first_of(str)
    character(len=*), intent(in) :: str
    character(len=(len(str)))    :: first_of
    character(len=1)             :: ch
    first_of = str
    ! section READ of the result variable, as an assignment RHS
    ch = first_of(1:1)
    first_of = ch
  end function first_of

  ! (3) RESULT clause (`up`).  Section READ inside a comparison.
  pure function shout(str) result(up)
    character(len=*), intent(in) :: str
    character(len=(len(str)))    :: up
    integer                      :: i
    up = str
    do i = 1, len(up)
      ! section READ of the result variable, in a comparison
      if (up(i:i) == 'e') up(i:i) = 'E'
    end do
  end function shout

  ! (4a) control: INTEGER result variable read whole in its own body.
  pure integer function bump(x)
    integer, intent(in) :: x
    integer             :: r
    r = x
    r = r + 1
    bump = r
  end function bump

  ! (4b) control: CHARACTER result variable read WHOLE (never by section).
  pure function tag(str) result(full)
    character(len=*), intent(in) :: str
    character(len=(len(str)))    :: full
    character(len=8)             :: out
    full = str
    out = full
    full = out
  end function tag

  ! (4c) control: CHARACTER result variable only ever WRITTEN by section; the
  !      condition reads the DUMMY, not the result.
  pure function drop_e(str) result(dst)
    character(len=*), intent(in) :: str
    character(len=(len(str)))    :: dst
    integer                      :: i
    dst = str
    do i = 1, len(dst)
      if (str(i:i) == 'e') dst(i:i) = 'X'
    end do
  end function drop_e

end module gap_character_result_var_section_read_mod

program gap_character_result_var_section_read
  use gap_character_result_var_section_read_mod
  implicit none
  integer :: nbad

  nbad = 0

  if (mark_upper('AbC') /= '!bC')   nbad = nbad + 1   ! (1) RESULT clause, call-arg read
  if (first_of('Zebra') /= 'Z')     nbad = nbad + 1   ! (2) name-is-result, RHS read
  if (shout('hey') /= 'hEy')        nbad = nbad + 1   ! (3) RESULT clause, compare read
  if (bump(4) /= 5)                 nbad = nbad + 1   ! (4a) control
  if (tag('ab') /= 'ab')            nbad = nbad + 1   ! (4b) control
  if (drop_e('he he') /= 'hX hX')   nbad = nbad + 1   ! (4c) control

  if (nbad == 0) then
    print *, 'PASS'
  else
    print *, 'FAIL', nbad
  end if
end program gap_character_result_var_section_read
