! gap_char_literal_literal_concat — module defining the CHARACTER PARAMETERs
! that get inlined into the consumer (see sub.f90 for the failure).
!
! Source: benchmark/016-json-fortran/json-fortran/src/json_parameters.F90
!   character(kind=CK,len=*),parameter :: start_array = CK_'\['  !
!   character(kind=CK,len=*),parameter :: end_array   = CK_'\]'  !
!   character(kind=CK,len=*),parameter :: single_quote = CK_"'"
! Consumed by json_value_module.F90 (~:8138-8146, :7713) as
!   add_to_path (parent_name//array_start//trim (adjustl (istr))//array_end, ...)
!   iend = istart + index(path(...), quotation_mark//end_array)
!
! A named constant has no link symbol, so a USE-imported CHARACTER PARAMETER
! is inlined at every use site.  alforce inlines it as the generic
! `CppLiteral` node instead of the IR's canonical string-literal node
! (`CppStringLiteral`), so the `//` folder does not recognise the operand and
! two adjacent inlined constants reach g++ as `const char [2] + const char [2]`.
!
! PAIR is the second face of the same defect: its value is itself a folded
! concatenation of two literals, so the inlining record labels it with the
! INITIALIZER's kind (empty — the initializer is a `//`, not a literal) while
! the declaration's own type is CHARACTER.  Both faces must reach the folder
! as string literals.
      MODULE GAP_CHAR_PARAMS
      IMPLICIT NONE
      CHARACTER(LEN=1), PARAMETER :: START_ARRAY  = '['
      CHARACTER(LEN=1), PARAMETER :: END_ARRAY    = ']'
      CHARACTER(LEN=1), PARAMETER :: SINGLE_QUOTE = "'"
      CHARACTER(LEN=*), PARAMETER :: PAIR         = 'a'//'b'
      END MODULE GAP_CHAR_PARAMS
