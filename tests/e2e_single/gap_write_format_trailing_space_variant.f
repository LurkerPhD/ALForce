C gap_write_format_trailing_space_variant.f — 判别变体
C 来源: 对 gap_write_format_trailing_space 根因修复的判别变体。
C 根因: fortran_fmt_to_cpp 的裸括号分支要求 fmt.endswith(")"),
C       不匹配右括号后带尾随空白的合法格式字面量 '(A,A) ',
C       格式内容被当作裸 C++ 表达式输出 → 编译失败。
C 代理修法 (在 _resolve_fmt 剥离引号时 strip 掉尾随空白) 会修改格式
C       内容, 且 FORMAT 标签路径不经过引号剥离, 无法覆盖全部形态;
C 权威修法: fortran_fmt_to_cpp 裸括号分支容忍右括号后的尾随空白
C       (Fortran 格式中空白被 runtime 解析器忽略), 保留内容原样输出。
C 本变体覆盖多种编辑符 + 右括号后尾随空白 (含多空格), 验证修复
C       的通用性而非单实例特判。
      PROGRAM GAP_FMT_TRAIL_VAR
      CHARACTER*40 S
      S = 'world'
      WRITE(*,'(A,A) ') 'a: ', S
      WRITE(*,'(A,I8) ') 'b: ', 7
      WRITE(*,'(1X,A)  ') 'c'
      WRITE(*,'(A,1X,A) ') 'd', S
      END
