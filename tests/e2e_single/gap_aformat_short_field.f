C gap_aformat_short_field.f — 来源: benchmarks/NASTRAN-95/source/mis/input4.f
C   (WRITE (NOUT,10) UIM,UNITX,DSNAMES(UNITX),FM
C    10 FORMAT (A29,'. INPUTT4 MODULE OPENING FORTRAN TAPE',I4,/,' (',
C    1       A44,')',/,' FOR ',A11,' READ.')
C   DSNAMES 是 CHARACTER*80 数组，元素 't00001a.ftn15' + 空格填充)
C 生产周期: input  失败: DIFF (T00-00-1A — A44 打印 CHARACTER*80 文件名字段
C   括号内为空白；golden 是 't00001a.ftn15' + 31 空格)
C 根因(已确认): src/runtime/write.h write_builder 的 A 格式对 fstring 的
C   处理（commit ce2e81f3 引入回归）：当格式宽度 w < 字符串容量 len 时，
C   实现取「最右」w 个字符（fwrite(val.data() + _len - _spec_w, ...)）。
C   Fortran 标准（F90 10.7.2.2）规定 Aw 输出取字符串「最左」w 个字符。
C   CHARACTER*80 + A44 → C++ 取最右 44 字符 = 44 个空格 → 文件名空白。
C   A80 (w==len) 全量输出，行为正确 —— 与生产观察一致
C   （BAD DATA 消息的 A80 打印出正确文件名，OPENING 消息的 A44 空白）。
C   sprintf_builder（内部 WRITE）在同一次 commit 中被同样修改，也有同类问题。
C Fortran:   通过 (编译并运行, A44 输出最左 44 字符)
C alforce:   失败 (DIFF, A44 输出最右 44 字符)
      PROGRAM GAP_AFORMAT_SHORT_FIELD
      CHARACTER*80 STR
      STR = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
      WRITE (*,10) STR
   10 FORMAT ('[',A44,']')
      WRITE (*,20) STR
   20 FORMAT ('[',A80,']')
      END
