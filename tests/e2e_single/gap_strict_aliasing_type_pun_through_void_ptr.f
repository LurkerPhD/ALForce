C gap_strict_aliasing_type_pun_through_void_ptr.f
C
C 来源: EQUIVALENCE 的跨类型视图, 经哑元(void*)边界写入后被调用方以另一类型读取
C       —— 生成码里 `reinterpret_cast` 把同一块存储暴露成两个不同类型的数组
C       (NASTRAN strqd2.f 的 ISHED/FRLAST 就是这一形态)。
C
C 现象: 同一份生成码, 编译器带 -fno-strict-aliasing 时输出正确, 不带时输出错误。
C       gfortran 参考在两种编译选项下都正确 —— 这是 C++ 侧独有的正确性问题。
C
C 根因: C++ 标准下, 通过 int* 写入的存储被当作与 float 对象不相交 —— 这是
C       undefined behavior。带 -fstrict-aliasing(-O2/-O3 默认)时 g++ 据此把
C       调用前的 `F(1) = 1.0` 前向传播到调用后的读取, 于是子程序经 INTEGER
C       视图的写入被整条抹掉, F(1) 读回 1.0 而不是 3.0。
C
C 为什么 gfortran 不受影响: Fortran 里 EQUIVALENCE/COMMON 的别名是语言保证的,
C       gfortran 必须建模它, 优化受限但不会做错。两侧都开着 -fstrict-aliasing,
C       差别在别名的合法性, 不在 flag —— 所以该 flag 是 C++ 侧的正确性护栏,
C       而不是「关掉一个优化」。实测: 给 gfortran 加同一 flag, 60 个真实源里
C       57 个目标码逐字节不变, 另 3 个代码段也相同(它本就不需要)。
C
C 判别性(两点都不能省):
C   * 必须跨函数边界(本测试的 CALL SET3)。同一函数内的 `*(int*)&x` 与 union
C     双关 g++ 都保守对待, 不误优化; 只有经 void* 哑元传出去再回来才触发。
C   * 必须让差异超过 f2c_diff 的 5% 数值容差。先用 REAL(8)+写低 32 位试过:
C     带/不带 flag 差 2.4e-7, 被容差吃掉, 测试假绿 —— 所以这里用 REAL(4),
C     一个 32 位写覆盖整个值, 差异是 1.0 vs 3.0(200%)。
C
C 实测(本机 g++/gfortran 13.3):
C   gfortran -O2                         3.0000000000
C   生成码 -O3 -fno-strict-aliasing      3.0000000000   ← 与参考一致
C   生成码 -O3(不带该 flag)              1.0000000000   ← 写被抹掉, ctest DIFF
C
C 该 flag 由 src/data/driver_map/drivers/g++.json 的 runtime_flags 施加到所有
C 语料的 C++ 侧, 并由 tests/CMakeLists.txt 施加到 e2e 的 C++ 侧。删掉它本测试
C 即变红; 在真实语料上的后果是 NASTRAN 59 个 deck 出错(迭代求解器的发散指标
C EPSILON SUB E 从 ~1e-12 变成 -1.78e-02)。
      PROGRAM GAP_SA_TYPE_PUN
      IMPLICIT NONE
      REAL(4)    :: F(2)
      INTEGER(4) :: IW(2)
      EQUIVALENCE (F, IW)
      F(1) = 1.0
      CALL SET3(IW)
      WRITE(*,'(1X,F20.10)') F(1)
      END PROGRAM
      SUBROUTINE SET3(A)
      IMPLICIT NONE
      INTEGER(4) :: A(*)
C     1077936128 = 0x40400000 = REAL(4) 3.0 的位模式。
      A(1) = 1077936128
      END SUBROUTINE
