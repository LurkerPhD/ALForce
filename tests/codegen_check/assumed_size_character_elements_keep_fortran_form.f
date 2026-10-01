C CODEGEN_CHECK
C 假定大小的 **CHARACTER** 数组哑元必须用 Fortran 形态 name(i), 而不是 0 基 []。
C
C CHARACTER*(*) STRS(*) 的名字是一个**元素视图**: 一个元素是一整个 CHARACTER
C (长度运行时才知道), 不是 fstring_view 的单个 char。所以绑定它的类型必须把
C 元素作为取值返回 —— f2c::fstrs_view —— 而它的下标就是 Fortran 写的 STRS(I)。
C
C 这里曾经钉的是相反的形状: 名字绑成裸 fstring_view, 元素靠它 **0 基**的
C operator[] 取 (strs[i-1])。那个 "- 1" 是转译器在 Python 里做的下标算术,
C [] 也不是任何 Fortran 源会写的东西 —— 两者都随绑定一起删掉了。
C
C 这两个夹具的形状正是编译错误的历史现场(strs(i) = "AbCd" 的元素视图赋值,
C getarg(i, buf(i)) 的元素视图作 CHARACTER 实参), 所以"能编译"在这里是内容
C 断言不是形式 —— 由 tests/e2e_single/assumed_size_character_elements.f 真的
C 编译并运行来承担。
C
C 反向红线只钉元素视图那两个名字: 同一夹具里 main 的 buf 是**局部**
C f2c::array<fstring<4>>, 是另一个类型, 不在本条的判定面内。
C CHECK: HAS fstrs_view
C CHECK: HAS strs(
C CHECK: NOT strs[
C CHECK: HAS buf(
C CHECK: NOT buf[
      SUBROUTINE SHOWC( STRS )
      CHARACTER*(*) STRS(*)
      INTEGER I
      DO I = 1, 2
        WRITE(6, '(A)') STRS(I)
      END DO
      END

      SUBROUTINE FILLC( STRS )
      CHARACTER*(*) STRS(*)
      INTEGER I
      DO I = 1, 2
        STRS(I) = 'AbCd'
      END DO
      END

      SUBROUTINE GRABC( N, BUF )
      CHARACTER BUF*(*)(*)
      INTEGER N, I
      N = IARGC()
      DO I = 1, N
        CALL GETARG( I, BUF(I) )
      END DO
      END
