C gap_unf_direct_oob_read.f — DIRECT UNFORMATTED 读取越界记录
C 来源: benchmarks/NASTRAN-95/source/mds/dsread.f
C 生产周期: dsread  失败: DIFF (unknown)
C
C DSREAD 核心语句:
C     READ (IUNIT, REC=IREC, ERR=702, IOSTAT=ISTAT) BUFF
C
C 根因假设 (src/runtime/io.h): read_builder::operator,(f2c::arr&) 的
C unformatted 分支 (`_unformatted_read_marker(); _seek_to_record();
C fread(...)`) 丢弃 fread 返回值, 从不设置 read_error → ok() 恒为
C true。direct-access 读取越界记录 (REC 超出文件末尾) 时 Fortran
C 触发 ERR= 分支并设置非零 IOSTAT, 而 C++ 静默成功 (ISTAT 保持 0)
C → 行为 DIFF。
C
C Fortran:   通过 (编译并运行, 越界读 → ERR 分支, IOSTAT 非零)
C deepf2c:   失败 (DIFF, C++ 静默成功打印 NO ERR)
C
C RECL=64: gfortran 的 UNFORMATTED DIRECT RECL 单位是字节
C (docs/compatibility.md §5), BUFF(8) 在 -i8 下占 64 字节, RECL=32
C 会使 gfortran -i8 的 WRITE 阶段即崩溃 (Write exceeds length of
C DIRECT access record), 参考输出变成崩溃文本导致必然 DIFF。
C RECL=64 恰好容纳 BUFF 数据, 4 配置下均合法, 测试意图 (READ 越界
C → ERR 分支) 才能被真正测到。
      PROGRAM GAP_UNF_DIRECT_OOB
      INTEGER BUFF(8), IST, I
      DO I = 1, 8
          BUFF(I) = I * 100
      END DO
C     写 1 条记录
      OPEN (10, FILE='gap_unf_oob.dat', ACCESS='DIRECT',
     &      FORM='UNFORMATTED', RECL=64, STATUS='NEW')
      WRITE (10, REC=1) BUFF
      CLOSE (10)
C     重新打开, 读取不存在的记录 99 → Fortran 走 ERR 分支
      OPEN (10, FILE='gap_unf_oob.dat', ACCESS='DIRECT',
     &      FORM='UNFORMATTED', RECL=64, STATUS='OLD')
      IST = 0
      READ (10, REC=99, ERR=900, IOSTAT=IST) BUFF
      PRINT *, 'NO ERR; IST=', IST
      GO TO 999
  900 PRINT *, 'ERR branch; IST=', IST
  999 CONTINUE
      CLOSE (10, STATUS='DELETE')
      END
