C gap_ichar_substring.f — 来源: benchmarks/NASTRAN-95/source/mds/text77.f
C 生产周期: baseline 混合构建 (text77)  失败: BUILD_FAIL
C Fortran:   通过 (编译并运行)
C alforce:   失败 (生成 C++ 编译错误:
C            no matching function for call to 'ichar(std::string)'
C            f2c::ichar(string.substr(a,a)) 无匹配重载,
C            因为 ichar 仅接受 fstring<N> 或 char)
C 根因: ICHAR(string(i:i)) 长度为 1 的子串切片被 lower 为
C       fstring_view::substr(i,i) (返回 std::string), 而 runtime
C       ichar 没有 std::string 重载。
      PROGRAM GAP_ICHAR_SUBSTRING
      CHARACTER*10 STR
      INTEGER BEGPOS
C     text77.begpos 的精简逻辑: 跳过前导空格
      STR = '  abc'
      BEGPOS = 1
      DO WHILE ((ICHAR(STR(BEGPOS:BEGPOS)).EQ.32).AND.(BEGPOS.LT.10))
         BEGPOS = BEGPOS + 1
      END DO
      PRINT *, 'begpos =', BEGPOS
      END
