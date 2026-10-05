C gap_unf_direct_short_read.f — DIRECT UNFORMATTED 短记录读取（记录存在但短于请求）
C 来源: benchmarks/NASTRAN-95/source/mds/dsread.f
C 生产周期: dsread  失败: DIFF (unknown)
C
C DSREAD 核心语句:
C     READ (IUNIT, REC=IREC, ERR=702, IOSTAT=ISTAT) BUFF
C
C 根因假设 (src/runtime/io.h): read_builder::operator,(f2c::arr&) 的
C unformatted direct 分支只检查 fread(...)==0 —— 那是记录完全越界
C （已由 gap_unf_direct_oob_read 覆盖, fix 398efd07）。当记录存在但
C 比请求的 BUFF 短时（short read）, fread 部分成功（返回 1..cap-1）,
C 不触发 _direct_record_oob() → read_error=false → ok()=true →
C IOSTAT 保持 0 → C++ 打印 NO ERR。而 gfortran 对 unformatted direct
C 的短记录读取触发 ERR= 分支并设置正 IOSTAT → 行为 DIFF。
C
C Fortran:   通过 (编译并运行, 短记录读 → ERR 分支, IOSTAT 非零)
C alforce:   失败 (DIFF, C++ 静默成功打印 NO ERR)
C
C RECL=32 (gfortran 字节单位): -i4 写 4 整数=16 字节 ≤32, 读 BUFF(10)=40
C 字节 >32 → 短记录读; -i8 写 4 整数=32 字节 =32 恰好, 读 80 字节 >32。
C ifort 的 RECL 单位是 4 字节词 → RECL=32=128 字节, 读完整成功 (NO ERR),
C 与 gfortran 参考输出不同, 但缓存按配置分离, 互不干扰。
      PROGRAM GAP_UNF_DIRECT_SHORT_READ
      INTEGER BUFF(10), IST
      OPEN (10, FILE='gap_unf_short.dat', ACCESS='DIRECT',
     &      FORM='UNFORMATTED', RECL=32, STATUS='REPLACE')
      WRITE (10, REC=1) 111, 222, 333, 444
      CLOSE (10)
      OPEN (10, FILE='gap_unf_short.dat', ACCESS='DIRECT',
     &      FORM='UNFORMATTED', RECL=32, STATUS='OLD')
      IST = 0
      READ (10, REC=1, ERR=900, IOSTAT=IST) BUFF
      PRINT *, 'NO ERR; IST=', IST
      GO TO 999
  900 PRINT *, 'ERR branch; IST=', IST
  999 CONTINUE
      CLOSE (10, STATUS='DELETE')
      END
