! gap_derived_char_substr_assign — derived-type character-member substring
! slice assignment, e.g. BAR_SHAPE(I)%Col_1(1:8) = 'BAR     '.
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1A-BD/BD_PBARL.f90
!   TYPE(CHAR1_INT1) :: BAR_SHAPE(25)
!   BAR_SHAPE(1)%Col_1(1:8) = 'BAR     ';  BAR_SHAPE(1)%Col_2 = 2
!   ...
! Prod cycle: LK1/L1A-BD/BD_PBARL.f90 (MYSTRAN)  Failure: CPP_BUILD_FAIL
!   When the stem is forced to C++ (single-stem attribution check), alforce
!   emits f2c::fstring<8>.slice(f2c::range{1,8}) = '...', but the runtime
!   fstring has no `slice` member — the C++ fails to compile.
!   Fortran: 通过 (编译并运行, exit 0, stdout 自检 OK)
!   alforce: 失败 (CPP_BUILD_FAIL — fstring 缺 slice 方法)
!
      PROGRAM GAPDERIVEDCHARSUBSTR
      IMPLICIT NONE
      TYPE CHAR1_INT1
        CHARACTER(LEN=8) :: COL_1
        INTEGER          :: COL_2
      END TYPE
      TYPE(CHAR1_INT1) :: BAR_SHAPE(25)
      INTEGER :: I
      DO I = 1, 25
         BAR_SHAPE(I)%COL_1 = '        '
         BAR_SHAPE(I)%COL_2 = 0
      END DO
      BAR_SHAPE( 1)%COL_1(1:8) = 'BAR     '
      BAR_SHAPE( 1)%COL_2 = 2
      BAR_SHAPE( 2)%COL_1(1:8) = 'BOX     '
      BAR_SHAPE( 2)%COL_2 = 4
      BAR_SHAPE( 3)%COL_1(1:8) = 'BOX1    '
      BAR_SHAPE( 3)%COL_2 = 6
      WRITE(*,'(A,1X,I1)') BAR_SHAPE(1)%COL_1, BAR_SHAPE(1)%COL_2
      WRITE(*,'(A,1X,I1)') BAR_SHAPE(2)%COL_1, BAR_SHAPE(2)%COL_2
      WRITE(*,'(A,1X,I1)') BAR_SHAPE(3)%COL_1, BAR_SHAPE(3)%COL_2
      IF (BAR_SHAPE(1)%COL_1(1:3) == 'BAR' .AND. &
          BAR_SHAPE(2)%COL_1(1:3) == 'BOX' .AND. &
          BAR_SHAPE(3)%COL_1(1:3) == 'BOX') THEN
         WRITE(*,*) 'OK'
      ELSE
         WRITE(*,*) 'FAIL'
      ENDIF
      END
