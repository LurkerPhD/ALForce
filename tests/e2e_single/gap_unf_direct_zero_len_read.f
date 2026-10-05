C gap_unf_direct_zero_len_read.f — DIRECT UNFORMATTED 零长度数组读取
C 来源: benchmarks/NASTRAN-95/source/mds/dsread.f
C 生产周期: dsread  失败: DIFF (unknown)
C
C DSREAD 语句:
C     SUBROUTINE DSREAD ( IUNIT, BUFF, LEN, IREC )
C     INTEGER BUFF( LEN )
C     READ ( IUNIT, REC=IREC, ERR=702, IOSTAT=ISTAT ) BUFF
C
C 当调用方传入 LEN=0 时 BUFF 是零长度数组。gfortran 对 zero-size
C 数组的 DIRECT UNFORMATTED READ 成功 (IOSTAT=0, 不触发 ERR= 分支)。
C
C 根因假设 (src/runtime/io.h): read_builder::operator,(f2c::arr&) 的
C unformatted direct 分支:
C     size_t _want = static_cast<size_t>(arr.capacity());  // 0
C     size_t _got = fread(arr.data(), sizeof(T), _want, fp); // 0
C     if (_got == 0) _direct_record_oob();  // 误判 OOB!
C fread(..., 0) 恒返回 0 → 被当作"记录不存在" → read_error=true →
C ok()=false → 生成的 C++ 跳 ERR= 分支并设正 IOSTAT; 而 gfortran
C 读 0 个字成功 (IOSTAT=0, NO ERR) → 行为 DIFF。
C
C Fortran:   通过 (编译并运行, 零长读 → NO ERR, IOSTAT=0)
C alforce:   失败 (DIFF, C++ 误跳 ERR 分支)
      PROGRAM GAP_UNF_DIRECT_ZERO_LEN
      INTEGER A(0), IS
      OPEN (10, FILE='gap_unf_zero.dat', ACCESS='DIRECT',
     &      FORM='UNFORMATTED', RECL=32, STATUS='REPLACE')
      WRITE (10, REC=1) 111, 222
      CLOSE (10)
      OPEN (10, FILE='gap_unf_zero.dat', ACCESS='DIRECT',
     &      FORM='UNFORMATTED', RECL=32, STATUS='OLD')
      IS = 0
      READ (10, REC=1, ERR=900, IOSTAT=IS) A
      PRINT *, 'NO ERR; IS=', IS
      GO TO 999
  900 PRINT *, 'ERR branch; IS=', IS
  999 CONTINUE
      CLOSE (10, STATUS='DELETE')
      END
