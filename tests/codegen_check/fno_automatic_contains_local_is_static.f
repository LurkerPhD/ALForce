C CODEGEN_CHECK
C NEEDS_FNO_AUTOMATIC
C -fno-automatic 下 CONTAINS 子程序的局部量必须是静态存储。
C
C -fno-automatic 的意思就是过程的每个局部对象都是静态存储 —— 这是 flag 的
C 全部含义, gfortran 就是这么实现的(实测: 被包含子程序的 REAL(8) :: TMP(3)
C 落在 .bss, 名字 tmp.3)。内部子程序本身是一个过程, 所以它的局部量也算。
C
C alforce 在 HIR 层已经建模了这一点(save_param_pass._mark_fno_automatic_save
C 经 _scan_hir 递归进 HirUnit.contains), 但 CONTAINS 子程序发射成 **lambda**,
C 里面字面量 extent 的数组仍是普通函数局部量 —— 每次 CALL 构造并析构一次,
C 每次一个堆分配, 而 gfortran 根本不分配。
C
C 来源: MYSTRAN MITC4_COVARIANT_STRAIN_DIRECT_INTERPOLATION.f90 的 ADD_TERM_M /
C ADD_TERM_B(CONTAINS 子程序)声明 DUMDRS(3)/DUMA(3)/DUMB(3)。在 deck
C "S30 mitc4 thermal strain free diamond cylinder" 上这三个占转换后程序
C 10,082,189 次分配中的 734,397 次, 以及 1.72% 的指令。
C
C 为什么是**形态**断言而不是输出断言: 两边打印同样的东西(数组在循环里被重新
C 初始化), 所以对拍输出无论如何都过 —— 这个缺陷对 e2e 是不可见的。存储才是
C 可观测量。参考 gfortran 的 .bss 放置即"正确形态"的定义。
C
C 只做正向断言就够了: 去掉 static 之后下面这个精确 pattern 就不再匹配。
C 不断言 f2c_r8{} 那部分 —— 它来自 --finit-local-zero(gfortran 侧才有),
C 钉它就是钉一个 flag 决定。
C CHECK: HAS static f2c::array<f2c_r8, 1, f2c::ext<3, 1>, f2c::own> tmp
C CHECK: HAS static f2c::array<f2c_r8, 1, f2c::ext<3, 1>, f2c::own> acc
      SUBROUTINE DRIVER(K)
      IMPLICIT NONE
      INTEGER K, I, IT
      K = 0
      DO IT = 1, 3
        CALL GAP_TERM(K, 1)
      ENDDO
      CONTAINS
      SUBROUTINE GAP_TERM(K, WHICH)
      IMPLICIT NONE
      INTEGER K, WHICH, I
      REAL*8 TMP(3)
      REAL*8 ACC(3)
      ACC = 0.0D0
      DO I = 1, 3
        TMP = DBLE(I) * DBLE(WHICH)
        ACC = ACC + TMP
      ENDDO
      K = K + INT(ACC(1)) + INT(ACC(3))
      END SUBROUTINE GAP_TERM
      END SUBROUTINE DRIVER
