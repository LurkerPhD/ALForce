C 假定大小的 **CHARACTER** 数组哑元必须按元素视图寻址。
C
C CHARACTER*(*) STRS(*) 的名字是一个**元素视图**: 一个元素是一整个 CHARACTER
C (长度运行时才知道), 不是 fstring_view 的单个 char。所以绑定它的类型必须把
C 元素作为取值返回 —— f2c::fstrs_view —— 而它的下标就是 Fortran 写的 STRS(I)。
C
C 这里曾经钉的是相反的形状: 名字绑成裸 fstring_view, 元素靠它 **0 基**的
C operator[] 取 (strs[i-1])。那个 "- 1" 是转译器在 Python 里做的下标算术,
C [] 也不是任何 Fortran 源会写的东西。
C
C 这个程序的两条语句正是编译错误的历史现场:
C     strs(i) = 'AbCd'       元素视图的赋值(fstring_view <= const char*)
C     write(6,'(A)') strs(i) 元素视图参与 I/O
C 绑成裸 fstring_view 时前者编不过; 绑成单个 char& 时后者编不过。
C 所以**编译本身就是内容断言**, 不是形式 —— 再由运行输出钉住取值。
C
C 形态断言(不得出现 strs[)在 tests/codegen_check/
C assumed_size_character_elements_keep_fortran_form.f; 本文件证明它跑得对。
      PROGRAM SCP
      CHARACTER*4 STRS2(2, 3)
      INTEGER J, I
      DO J = 1, 3
         DO I = 1, 2
            STRS2(I, J) = '----'
         END DO
      END DO
      DO J = 1, 3
         CALL FILLC( STRS2(1, J) )
         CALL SHOWC( STRS2(1, J) )
      END DO
      END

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
