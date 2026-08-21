C COMMON 整数变量作多维数组元素下标 → 生成的 C++ 以 common_ref<int>
C 实参调用 f2c::arr::operator() 变参模板。修复前该模板的约束是
C std::is_integral_v<std::decay_t<I>>，模板推导对 common_ref<int>
C 为 false → SFINAE 拒绝 → CPP_BUILD_FAIL（NASTRAN alg02/alg05/alg07/
C alg08/alg09 全部因此失败：r(j, i) 的 i 是 COMMON 变量）。
C 手写重载 operator()(int,int) 原本接受 common_ref 的隐式转换
C (operator T&())，变参模板必须保持同等语义（is_convertible）。
      PROGRAM GAP_COMMON_VAR_ARRAY_SUBSCRIPT
      IMPLICIT NONE
      INTEGER I, J
      REAL A(3, 4)
      COMMON /BLK/ I, J
      I = 2
      J = 3
      A = 0.0
      A(I, J) = 7.5
      WRITE(*, '(F4.1)') A(I, J)
      WRITE(*, '(F4.1)') A(1, J)
      WRITE(*, '(F4.1)') A(I, 1)
      END
