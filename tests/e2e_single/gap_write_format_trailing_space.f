C gap_write_format_trailing_space.f — 来源: benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90
C 生产周期: FILE_OPEN 失败: BUILD_FAIL
C
C 根因: WRITE 语句的格式字符串 '(A,A) ' (格式描述符右括号后带尾随空格)被
C       emitter 错误生成: 格式内容被当作裸 C++ 表达式输出 `(A,A)` (无引号),
C       → 编译错误 "'A' was not declared in this scope"。
C       对照: 无尾随空格的 '(A,I8)' 正确生成 "(A,I8)" (带引号的字符串)。
C       涉及行: FILE_OPEN.f90 中 DEB_FILE_OPEN 内多处
C         WRITE(F06,'(A,A) ') '...', xxx
C       而 '(A,I8)'、'(/,1X,A,...)' 等均正确。
C
C Fortran:   通过 (编译并运行, 输出 prefix: hello / unit = 42)
C deepf2c:   失败 (BUILD_FAIL, 生成的 C++ 中 (A,A) 为未声明标识符)
      PROGRAM GAP_FMT_TRAIL
      CHARACTER*40 S
      S = 'hello'
      WRITE(*,'(A,A) ') 'prefix: ', S
      WRITE(*,'(A,I8)') 'unit = ', 42
      END
