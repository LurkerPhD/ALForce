C gap_integer_array_fmt_trunc.f — INTEGER 数组 Hollerith 动态格式, 格式串 > 64 字符
C 来源: benchmarks/NASTRAN-95/source/mis/gp4prt.f
C   INTEGER IFRMAT(32)
C   DATA IFRMAT / 4H(13X, 4H,I6,, ... 4H  I6, 4H) /      (128 字符格式串)
C   WRITE (NOUT,IFRMAT) KL,IP,DASH,IDOF,UPBIT            (GP4PRT DIAG 21)
C 生产周期: gp4 (mis)  失败: DIFF (D03-08-1A — GP4PRT "SET-DOF VS. DISP
C   SETS" 表格每行被拆成两行, 出现 ****** 宽度溢出与二进制字节垃圾)
C 根因(已确认): src/runtime/write.h write(int, const f2c::arr<f2c_integer,N>&)
C   用 static thread_local char _fmt_buf[65] 解码 Hollerith 格式数组,
C   循环条件 pos < 64 把格式串截断到 64 字符。IFRMAT 拼接后格式串 128
C   字符, 截断后无右括号 → 格式解析错乱 → 输出拆行 / ****** 溢出 /
C   二进制字节。Fortran 参考输出为单行 10 个 I6 值。
C Fortran:   通过 (编译并运行, 单行: 1X + 10 个 I6 值)
C deepf2c:   失败 (DIFF, C++ 截断格式 → 输出错乱)
      PROGRAM GAP_INTEGER_ARRAY_FMT_TRUNC
      INTEGER FMT(21)
      DATA FMT / 4H(1X,, 4H  I6, 4H,1X,, 4H  I6, 4H,1X,, 4H  I6,
     1              4H,1X,, 4H  I6, 4H,1X,, 4H  I6, 4H,1X,, 4H  I6,
     2              4H,1X,, 4H  I6, 4H,1X,, 4H  I6, 4H,1X,, 4H  I6,
     3              4H,1X,, 4H  I6, 4H)   /
      WRITE (*,FMT) 1,2,3,4,5,6,7,8,9,10
      END
