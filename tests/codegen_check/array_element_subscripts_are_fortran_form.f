C CODEGEN_CHECK
C CHECK: HAS f2c::fstrs_view a(
C CHECK: HAS a(i)
C CHECK: HAS strings(i)({2, 2})
C     A CHARACTER-element array section write is lowered one element at a
C     time (the element-loop path), so the assertion pins the loop body's
C     store.  The section spelling it replaced (``a({1, n}) = "ab"``) is the
C     same statement; what must hold either way is that the store lands on
C     the ELEMENT designator ``a(<index>)``.
C CHECK: HAS a(_lv0) = "ab"
C CHECK: HAS a(_lv0) = "q"
C CHECK: HAS ix(i)
C CHECK: HAS f2c::abi_call(F2C_ABI_PROC(cg_take), id, static_cast<f2c_i4>(4))
C CHECK: HAS elmtyp(i)({1, 5})
C CHECK: HAS elmtyp(i) == "BAR
C CHECK: HAS wrt_bug(0)
C     The extent ``10`` here is evaluated, not carried as the expression
C     ``MBUG-1``: a shape is only a compile-time shape if it IS a number,
C     and an unfolded expression is not one.  The element type is
C     width-specific (the default INTEGER is 4 bytes or 8 depending on the
C     build), so those two spellings are qualified by build.
C CHECK[I4]: HAS extern f2c::array<f2c_i4, 1, f2c::ext<10, 0>, f2c::own> F2C_ABI_MODULE(cg_iount1, wrt_bug);
C CHECK[I8]: HAS extern f2c::array<f2c_i8, 1, f2c::ext<10, 0>, f2c::own> F2C_ABI_MODULE(cg_iount1, wrt_bug);
C CHECK: HAS f2c::ext<10, 0>
C CHECK: HAS v.a(i, j)
C     The constructor is MATERIALISED, not left as a brace list: a braced
C     list is not a C++ expression, so on an assignment RHS it must carry
C     the container's type (see expr_hir._lower_array_constructor).  The
C     assertion pins the assignment happening, not the old spelling.
C CHECK[I4]: HAS v.flags = f2c::array<f2c_i4, 1>({1, 2, 3})
C CHECK[I8]: HAS v.flags = f2c::array<f2c_i8, 1>({1, 2, 3})
C CHECK: HAS v.flags;
C CHECK: NOT [
C
C     The generated C++ must subscript business arrays the way the Fortran
C     source does -- ``a(i, j)`` -- and must never reach for C's ``[]``.
C
C     ``[]`` is the universal escape hatch: it appears whenever a
C     declaration is a bare C array, and a bare C array appears whenever a
C     declaration site and its subscript site disagree about what that name
C     is.  The disagreement is always SILENT -- the code compiles and
C     indexes the wrong thing, or it fails to compile somewhere that names
C     neither site.  So the contract is stated on both sides:
C
C       * every unit below pins the Fortran spelling of its own subscripts,
C         and
C       * ``NOT [`` sweeps the whole emitted unit: not one ``[`` may
C         survive anywhere in it.
C
C     The sweep is the load-bearing half, and it is deliberately ONE
C     assertion rather than a list of bad spellings: enumerating the
C     spellings already seen catches only those, and the ones that cost a
C     rebuild are the ones nobody has written down yet.  Enumerated forms
C     would also all be subsumed by the sweep, i.e. unable to fail on their
C     own -- a check that cannot fail is not a check.
C
C     Its one known blind spot, stated so it is not rediscovered as a
C     mystery: a lambda capture list is spelled ``[&]`` / ``[=]`` and is
C     legitimate.  This unit contains no lambda, so the sweep is exact
C     here.  If a change ever makes the emitter put a lambda inside this
C     unit, the sweep must be replaced by per-name assertions -- NOT
C     dropped, because then nothing would be watching.
C
C     Each unit below walks a DISTINCT subscript path, and they are kept
C     apart on purpose: a fixture that only walks the ordinary element
C     subscript says nothing about the element *substring*, which takes its
C     own branch and answered the same question the other way round.
C
C     The paths, and what each one used to emit:
C
C       CG_SHOWC/CG_FILLC  CHARACTER(LEN=*) :: A(N) dummy, element form
C                          ``a[(i) - 1]`` -- index arithmetic in Python.
C       CG_SUB             the same dummy, element *substring* --
C                          ``strings[(i) - 1]({1, 1})``.  That path asked
C                          only "is this a descriptor view?", so a
C                          declaration that IS a view fell through to the
C                          C-array branch, and one name was spelled two
C                          ways in one file.  It has since been routed
C                          through the one substring-argument authority,
C                          which hands the region over by reference:
C                          ``strings(i)({2, 2})``, whose ``.data()`` is the
C                          substring's first character and whose
C                          ``.size()`` is the substring's own LEN.  The
C                          assertion below pins THAT adjacency; the old
C                          ``&strings(i)(2)`` address form is gone, and
C                          going back to it is what breaks the open-ended
C                          ``s(lo:)`` actual (no length -> temporary copy).
C       CG_FIXED/CG_ASSUMED ``A(1:N) = 'ab'`` lowered as a per-*character*
C                          loop ``a[(_lv - 1)] = "ab";`` -- wrong as well as
C                          unreadable: the assignment is per *element*, and
C                          each element receives the whole string.
C       CG_TAKE/CGMAIN     a PARAMETER array as an actual argument.  The
C                          call site classified by "CppArrayType with
C                          extents" instead of by the declaration, and
C                          handed the array object itself to the ``void*``
C                          dummy: cannot convert 'f2c::array<int>' to
C                          'void*'.
C       CG_CHK             a module array imported by USE, plain element
C                          and element substring; and a module array whose
C                          extent is the constant *expression* ``MBUG-1``
C                          imported from another module.  The expression
C                          was never folded, so it failed the compile-time
C                          shape test, so the array was declared as a bare C
C                          array -- ``wrt_bug[(k - 0)]``.  Folding here is
C                          also what keeps the two sides of a declaration
C                          identical (use side vs definition side:
C                          conflicting declaration).
C       CG_DT              derived-type member array.  A fixed-size member
C                          IS a genuine ``f2c_r4 a[2][3]`` when declared as
C                          one, and ``v.a[(i - 1)][(j - 1)]`` follows.  A
C                          container member carries a 1-based
C                          ``operator()``, and ``v.a(i, j)`` follows: the
C                          subscript spelling is decided by the
C                          declaration, not by a rule of its own.
C
C     Why a codegen_check and not an e2e: every assertion here is about the
C     *form* of the emitted text.  Behaviour for these shapes is already
C     covered by run-and-diff twins (tests/e2e_single/string_array.f for
C     the element substring, gap_derived_member_rank2_array.f90 for the
C     derived member, gap_param_array_subscript.f and
C     gap_param_array_data_call.f90 for the PARAMETER argument), and one
C     shape has no runnable difference at all -- ``a(_lv0) = "ab"`` over a
C     correct loop and a section write print the same thing, so only the
C     text separates them.
C
C     Fixed form on purpose: every statement stays within column 72.  The
C     CHARACTER initialiser below is 75 columns when written on one line,
C     and past column 72 fixed form ignores it -- gfortran reports
C     "Unterminated character constant" on the very same source.
      MODULE CG_SCONTR
      INTEGER, PARAMETER :: METYPE = 3
      INTEGER, PARAMETER :: MBUG = 10
      END MODULE CG_SCONTR

      MODULE CG_MODEL_STUF
      USE CG_SCONTR, ONLY: METYPE
      CHARACTER(8) :: ELMTYP(METYPE) = (/'BAR     ',
     &   'TRIA3   ','HEXA    '/)
      END MODULE CG_MODEL_STUF

      MODULE CG_IOUNT1
      USE CG_SCONTR, ONLY: MBUG
      INTEGER :: WRT_BUG(0:MBUG-1)
      END MODULE CG_IOUNT1

      MODULE CG_MTYPES
      TYPE MTX
        REAL(4) :: A(2, 3)
        INTEGER :: FLAGS(3)
      END TYPE MTX
      END MODULE CG_MTYPES

      SUBROUTINE CG_SHOWC(A, N)
      INTEGER N, I
      CHARACTER(LEN=*), INTENT(IN) :: A(N)
      DO I = 1, N
        WRITE(*,'(I2,1X,A)') I, A(I)
      END DO
      END

      SUBROUTINE CG_FILLC(A, N)
      INTEGER N, I
      CHARACTER(LEN=*), INTENT(OUT) :: A(N)
      DO I = 1, N
        A(I) = 'AbCd'
      END DO
      END

      SUBROUTINE CG_FOO(A)
      CHARACTER*(*) A
      WRITE(*,'(A)') A
      END

      SUBROUTINE CG_SUB(STRINGS)
      CHARACTER*(*) STRINGS(*)
      INTEGER I
      DO I = 1, 2
        CALL CG_FOO(STRINGS(I)(2:2))
      END DO
      END

      SUBROUTINE CG_FIXED(A, N)
      INTEGER N, I
      CHARACTER(LEN=4), INTENT(OUT) :: A(N)
      A(1:N) = 'ab'
      DO I = 1, N
        WRITE(*,'(A)') A(I)
      END DO
      END

      SUBROUTINE CG_ASSUMED(A, N)
      INTEGER N, I
      CHARACTER(LEN=*), INTENT(OUT) :: A(N)
      A(1:N) = 'q'
      DO I = 1, N
        WRITE(*,'(A)') A(I)
      END DO
      END

      SUBROUTINE CG_TAKE(IX, N)
      INTEGER N, I
      INTEGER, INTENT(IN) :: IX(N)
      DO I = 1, N
        WRITE(*,'(I3)') IX(I)
      END DO
      END

      SUBROUTINE CG_CHK
      USE CG_MODEL_STUF, ONLY: ELMTYP
      USE CG_IOUNT1, ONLY: WRT_BUG
      INTEGER I, METYPE
      METYPE = 3
      DO I = 1, METYPE
        IF (ELMTYP(I)(1:5) == 'TRIA3') WRITE(*,'(A,I1)') 'T', I
        IF (ELMTYP(I)(1:4) == 'HEXA') WRITE(*,'(A,I1)') 'H', I
        IF (ELMTYP(I) == 'BAR     ') WRITE(*,'(A,I1)') 'B', I
      END DO
      WRT_BUG(0) = 7
      WRT_BUG(3) = 9
      WRITE(*,'(2I3)') WRT_BUG(0), WRT_BUG(3)
      END

      SUBROUTINE CG_DT
      USE CG_MTYPES
      TYPE(MTX) :: V
      INTEGER I, J
      V%FLAGS = (/1, 2, 3/)
      DO I = 1, 2
        DO J = 1, 3
          V%A(I, J) = REAL(I * 10 + J)
        END DO
      END DO
      WRITE(*,'(3I3)') V%FLAGS
      WRITE(*,'(3F6.1)') V%A(2, 1), V%A(2, 2), V%A(2, 3)
      END

      PROGRAM CGMAIN
      INTEGER, PARAMETER :: ID(4) = (/ 1, 2, 7, 8 /)
      CHARACTER(6) :: B(2)
      CHARACTER(4) :: X(3)
      CHARACTER(7) :: Y(2)
      CHARACTER*3 STRINGS(2)
      STRINGS(1) = 'Abc'
      STRINGS(2) = 'dEF'
      CALL CG_FILLC(B, 2)
      CALL CG_SHOWC(B, 2)
      CALL CG_SUB(STRINGS)
      CALL CG_FIXED(X, 3)
      CALL CG_ASSUMED(Y, 2)
      CALL CG_TAKE(ID, 4)
      CALL CG_CHK
      CALL CG_DT
      END
