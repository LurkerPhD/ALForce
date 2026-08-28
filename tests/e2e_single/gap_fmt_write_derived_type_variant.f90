! gap_fmt_write_derived_type_variant — 判别变体:嵌套 derived type + list-directed
! 在 gap_fmt_write_derived_type (标量组件, 格式化 WRITE) 之上区分代理修法:
!   1. 只展开一层的代理 → 嵌套组件 TYPE(INNER) :: IN 不会递归展开, 输出丢列;
!   2. 只处理 FORMAT label / 显式格式串的代理 → WRITE(*,*) 列表导向输出仍把
!      derived type 当单项, 只打印首字段。
! 正确语义 (F2018 12.6.4.8): 格式化与列表导向 I/O 中 derived type 按组件
! 声明序递归展开, 每个组件(含嵌套)消耗一个数据编辑描述符。
! 本测试同时覆盖两种 I/O 形态, 期望输出均为 1 2 3.50 4。

      MODULE GAP_FMT_DT_NESTED_MOD
      IMPLICIT NONE
      TYPE :: INNER
         INTEGER :: A
         REAL(8) :: B
      END TYPE
      TYPE :: OUTER
         INTEGER :: X
         TYPE(INNER) :: IN
         INTEGER :: Y
      END TYPE
      END MODULE

      PROGRAM GAP_FMT_WRITE_DERIVED_TYPE_VARIANT
      USE GAP_FMT_DT_NESTED_MOD
      IMPLICIT NONE
      TYPE(OUTER) :: O
      O = OUTER(1, INNER(2, 3.5D0), 4)
      WRITE(*,'(I2,I2,F5.1,I2)') O
      WRITE(*,*) O
      WRITE(*,*) 'GAP FMT WRITE DERIVED TYPE VARIANT PASSED'
      END
