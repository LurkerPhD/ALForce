! gap_fmt_read_derived_type — 判别变体: 格式化 READ 的 derived type 展开
! 区分"只展开 WRITE/PRINT 输出项"的代理修法: 输入列表中的 derived type
! 同样按组件顺序展开 (F2018 12.6.4.8 对输入/输出对称适用), 每个组件
! 消耗一个数据编辑描述符并读入对应组件。
! 代理 (不展开 READ 项) 会把整个 struct 当单项传给 read_one_fmt,
! 无法把 1/2/3.5 分别读入三个组件。
! 本测试用 internal file 读回, 再格式化输出验证三个组件均被正确填充。

      MODULE GAP_FMT_READ_DERIVED_MOD
      IMPLICIT NONE
      TYPE :: INT2_REAL1
         INTEGER :: COL_1
         INTEGER :: COL_2
         REAL(8) :: COL_3
      END TYPE
      END MODULE

      PROGRAM GAP_FMT_READ_DERIVED_TYPE
      USE GAP_FMT_READ_DERIVED_MOD
      IMPLICIT NONE
      TYPE(INT2_REAL1) :: O
      CHARACTER(LEN=32) :: BUF
      BUF = '   1   2    3.50'
      READ(BUF,'(I4,I4,F8.2)') O
      WRITE(*,'(I4,I4,F8.2)') O%COL_1, O%COL_2, O%COL_3
      WRITE(*,*) 'GAP FMT READ DERIVED TYPE PASSED'
      END
