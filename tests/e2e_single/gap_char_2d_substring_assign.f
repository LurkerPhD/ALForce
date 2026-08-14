C gap_char_2d_substring_assign.f — 来源: benchmarks/MYSTRAN/Source/ARPACK/ARPACK_INFO_MSG.f90
C 生产周期: ARPACK/ARPACK_INFO_MSG  失败: BUILD_FAIL
C Fortran:   通过 (编译并运行)
C deepf2c:   失败 (生成 C++ 编译错误)
C 根因: 对二维字符数组元素做子串赋值 MSG(I,J)(1:) = ' ' 时,
C       CppSubstringWrite.render() 用链式 operator[] 拼接下标
C       (msg[i-1][j-1]), 但 arr<T,N>::operator[] 只做一维扁平访问;
C       对 N>=2 的 arr<fstring<113>,2>, msg[i-1] 返回 fstring 元素,
C       再 [j-1] 落到 fstring::operator[] 返回 char, 导致对 char 调
C       write_substr 的编译错误。应为 operator() 下标 msg(i,j)。
      PROGRAM GAP_CHAR_2D_SUBSTRING_ASSIGN
      CHARACTER*5 MSG(2,2)
      INTEGER I, J
      DO I=1,2
         DO J=1,2
            MSG(I,J)(1:) = ' '
         ENDDO
      ENDDO
      MSG(1,1) = 'HELLO'
      PRINT *, 'MSG(1,1) = [', MSG(1,1), ']'
      END
