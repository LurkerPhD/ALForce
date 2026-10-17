! contains_child_named_after_cxx_keyword — a CONTAINS child may be named after
! a C++ keyword or a C library global function; its lambda must be declared
! and CALLED under the escaped identifier.
!
! Nothing is reserved in Fortran outside a type-spec (F2018 6.3.2): a
! procedure may be called ``double`` or ``div`` — ``gfortran.dg`` writes
! ``character(len=i) function double (x)`` in char_result_1..4.  The child
! lowers to a C++ lambda, though, and a lambda's name is a C++ IDENTIFIER:
!     error: expected unqualified-id before '=' token      (auto double = ...)
!     error: invalid cast from type 'void*' to type 'double'
! The escape is the one every emitted identifier uses
! (``AbiTarget.safe_ident`` — a trailing ``_``, AGENTS.md invariant 4), and
! the DECLARATION and every reference to it must take it from the same
! answer: escaping only one of the two sides is the same defect with the sign
! flipped (``double_`` declared, ``double(...)`` called).
!
! Both reference sites the escape reaches are covered, because each is a
! separate emission: an internal CALL from the host (``double`` as a function
! reference) and a SIBLING call (a child calling a child lowered inside the
! same host).  The third site — the child's CODE ADDRESS handed to a
! ``procedure(iface)`` dummy (``f2c::proc_address(<ident>)``) — takes the
! same escape and was verified by inspection of the generated call
! (``f2c::proc_address(div_)``); it is not asserted here because that
! construct's runtime answer is decided by a different mechanism (the
! interface's declared result type does not type the emitted call cast).
!
! Both halves of the escape are covered too, because the two lists are the
! same rule: a C++ KEYWORD (``double``) and a C library GLOBAL FUNCTION name
! (``div``), which the generated translation unit has no ``using``
! declaration to keep apart from the C library's own.
!
! Fortran:   PASS (prints PASS: contains_child_named_after_cxx_keyword)
! alforce:   PASS
      PROGRAM MAIN
      IMPLICIT NONE
      INTEGER :: V
      INTEGER :: W

      V = DOUBLE(3)          ! host → C++-keyword-named child
      W = DIV_WRAP(6)        ! host → child → sibling (libc-named child)

      IF (V == 21 .AND. W == 42) THEN
         WRITE(*,'(A)') 'PASS: contains_child_named_after_cxx_keyword'
      ELSE
         WRITE(*,'(A)') 'FAIL: contains_child_named_after_cxx_keyword'
      END IF

      CONTAINS

      PURE FUNCTION DOUBLE (X)
      INTEGER, INTENT(IN) :: X
      INTEGER :: DOUBLE
      DOUBLE = X * 7
      END FUNCTION DOUBLE

      INTEGER FUNCTION DIV_WRAP (X)
      INTEGER, INTENT(IN) :: X
      DIV_WRAP = DIV(X)
      END FUNCTION DIV_WRAP

      PURE FUNCTION DIV (X)
      INTEGER, INTENT(IN) :: X
      INTEGER :: DIV
      DIV = DOUBLE(X)
      END FUNCTION DIV


      END PROGRAM MAIN
