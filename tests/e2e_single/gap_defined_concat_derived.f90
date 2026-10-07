! gap_defined_concat_derived — a defined CONCATENATION operator (//) with a
! derived-type operand is emitted as C++ `operator+` on std::string.
!
! Source: benchmark/020-test-drive/test-drive/src/testdrive.F90
!         `interface operator(//)` / `concat_color_left` / `concat_color_right`
!         (lines 402-405) used 26 times, e.g. run_testsuite line 489:
!             (color%blue)//testsuite(it)%name//color%reset
!         (5 `color_code`-vs-`color_code` errors plus 7 more against
!         std::string / f2c::fstring, all in testdrive.cpp)
! EDD cycle: 020-test-drive, baseline BUILD_FAIL
!         build_test_drive/f2c_log/baseline.log
!
! Root cause:
!   For a CHARACTER operand pair the `//` intrinsic maps onto
!   std::string's `operator+`, and that mapping is applied to every `//` node
!   including the ones bound to the user's defined operator:
!       c + std::string("x"),  std::string("x") + c
!       error: no match for 'operator+' (operand types are 'cc' and
!              'std::__cxx11::basic_string<char>')
!   The defined-operator binding (here `concat_right` / `concat_left`, resolved
!   through `interface operator(//)`) must be consulted before the character
!   concatenation shortcut, so the call lowers to the specific procedure.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL (CPP_BUILD_FAIL — 'no match for operator+' on std::string)
      MODULE M_CODE
      IMPLICIT NONE
      PRIVATE
      PUBLIC :: COND, OPERATOR(//)

      TYPE :: COND
         INTEGER :: CODE = 0
      END TYPE COND

      INTERFACE OPERATOR(//)
         MODULE PROCEDURE :: COND_THEN_TEXT
         MODULE PROCEDURE :: TEXT_THEN_COND
      END INTERFACE OPERATOR(//)

      CONTAINS

      FUNCTION COND_THEN_TEXT( LVAL, RVAL ) RESULT( STR )
         TYPE(COND), INTENT(IN) :: LVAL
         CHARACTER(LEN=*), INTENT(IN) :: RVAL
         CHARACTER(LEN=8) :: STR
         STR = RVAL(1:3)
      END FUNCTION COND_THEN_TEXT

      FUNCTION TEXT_THEN_COND( LVAL, RVAL ) RESULT( STR )
         CHARACTER(LEN=*), INTENT(IN) :: LVAL
         TYPE(COND), INTENT(IN) :: RVAL
         CHARACTER(LEN=8) :: STR
         STR = LVAL(1:3)
      END FUNCTION TEXT_THEN_COND

      END MODULE M_CODE

      PROGRAM GAP_DEFINED_CONCAT_DERIVED
      USE M_CODE, ONLY : COND, OPERATOR(//)
      IMPLICIT NONE
      TYPE(COND) :: C
      CHARACTER(LEN=8) :: S
      C%CODE = 4
      S = C // 'abc'
      PRINT *, 'OK: ', S
      S = 'abc' // C
      PRINT *, 'OK: ', S
      END PROGRAM GAP_DEFINED_CONCAT_DERIVED
