C gap_open_fortran_read.f — Source: benchmarks/NASTRAN-95/source/mds/nasopn.f
C Prod cycle: mds/nasopn   Failure: DIFF
C
C Gap: deepf2c 生成的 C++ 代码用 f2c::open(unit) 打开文件后,
C     若后续由 Fortran 编译的代码 READ 同一 unit, 会失败。
C     根因: unit_manager.h 的 register_with_fortran_runtime 传给
C     _gfortran_st_open 的 flags 使用了错误的 IOPARM 位定义
C     (C++ 用 1<<7~1<<11, gfortran 13 实际为 1<<8~1<<12),
C     导致 gfortran 运行时忽略 FILE= 参数, unit 未连接,
C     Fortran READ 回退到 fort.<unit> (空文件) -> EOF -> ERR/END 分支。
C
C 复现: opener.f (转 C++) 打开并写入 unit 11 后 REWIND,
C        reader.f (保持 Fortran) 在同一 unit 上 READ。
C   Fortran 全版:   READ-OK
C   混合 (C++ open): READ-FAIL  (READ 走 ERR/END, 读到空 fort.11)
      PROGRAM MAIN
      EXTERNAL OPENER, READER
      INTEGER IFLAG
      CALL OPENER
      CALL READER ( IFLAG )
      IF (IFLAG .EQ. 1) THEN
         PRINT *, 'READ-OK'
      ELSE
         PRINT *, 'READ-FAIL'
      END IF
      END
