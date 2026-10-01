C 整数组实参穿过 [=] lambda(隐含 DO 降级)时不能被 const 挡住。
C
C 语料: MYSTRAN Source/Modules/BANDIT/BANDIT_MODULE.f, 修前在
C BANDIT_MODULE.cpp:3455 报 invalid conversion from 'const void*' to 'void*':
C   [=] 按值捕获 -> lambda 体内 inv 是 const 副本 -> inv.data() 命中
C   const T* 重载, 而 intern 的形参是 void*。
      MODULE BANDIT_MODULE
      CONTAINS
      INTEGER FUNCTION INTERN( IGRID, INV, II3, IER )
      INTEGER IGRID, II3, IER
      INTEGER INV( 2, II3 )
      INTERN = INV( 2, IGRID )
      RETURN
      END FUNCTION INTERN

      SUBROUTINE SUMUP( NN, INT_, INV, II3, IER )
      INTEGER NN, II3, IER
      INTEGER INT_( * ), INV( 2, * )
      INTEGER I, IOU6
      DATA IOU6 / 6 /
      WRITE( IOU6, 20 ) ( INT_( I ), I, INTERN( INT_( I ), INV, II3,
     &                    IER ), I = 1, NN )
 20   FORMAT( 5X, 'Criterion', I6, '  Bandwidth', I6, '  Intern', I6 )
      RETURN
      END SUBROUTINE SUMUP
      END MODULE BANDIT_MODULE

      PROGRAM BANDIT
      USE BANDIT_MODULE
      INTEGER NN, II3, IER
      INTEGER INT_( 2 ), INV( 2, 2 )
      INT_( 1 ) = 1
      INT_( 2 ) = 2
      INV( 1, 1 ) = 0
      INV( 2, 1 ) = 10
      INV( 1, 2 ) = 0
      INV( 2, 2 ) = 20
      NN = 2
      II3 = 2
      CALL SUMUP( NN, INT_, INV, II3, IER )
      END
