C gap_char_array_format.f — 来源: benchmarks/NASTRAN-95/source/mis/ofppnt.f
C 生产周期: baseline (混合构建)  失败: BUILD_FAIL
C
C 根因: WRITE 语句使用 CHARACTER*1 数组作为格式说明符。
C       Fortran 允许 WRITE(unit, fmt) 的 fmt 是字符数组。
C       deepf2c lowering 生成 f2c::write(unit, fmt)，其中 fmt 类型为
C       f2c::arr<f2c::fstring<1>, N>，而 runtime write.h 只有
C       const char* / f2c_integer / arr<f2c_integer,N> / arr<f2c_real,N>
C       四种格式重载，缺少字符数组重载 → g++ 编译失败。
C
C Fortran:   通过 (编译并运行，输出 1 2 3 4 5)
C deepf2c:   失败 (生成的 C++ 编译失败: no matching function for call
C            to 'write(...)' with arr<f2c::fstring<1>, 1>)
      PROGRAM GAP_CHAR_ARRAY_FORMAT
      INTEGER OUT(5)
      CHARACTER*1 FMT(10)
      DATA OUT / 1, 2, 3, 4, 5 /
C     构造字符数组格式说明符 '(5I5)'（其余为空格，Fortran 格式忽略空格）
      DATA FMT / '(', '5', 'I', '5', ')', ' ', ' ', ' ', ' ', ' ' /
C     WRITE 的格式参数是字符数组（非标量、非整型变量）
      WRITE (6, FMT) (OUT(K), K=1, 5)
      END
