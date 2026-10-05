C gap_direct_unformatted_mixed_read — Fortran 写 + C++ 读 的 DIRECT
C UNFORMATTED 混合路径差距 (NASTRAN mds/dsread)
C
C NASTRAN 场景: POOL 文件 (unit 22) 由 C++ DSOPFF 打开, Fortran DSWRIT
C (TODO) 写入, C++ DSREAD 读回. 本案例复现其核心链:
C   - gapopn.f (alforce 转换): OPEN unit 22 DIRECT UNFORMATTED RECL=64
C     (对应 DSOPFF), 不关闭
C   - writ.f  (Fortran 编译): WRITE(22, REC=1..3) (对应 DSWRIT), 不 CLOSE
C   - rdr.f   (alforce 转换): READ(22, REC=2, IOSTAT=IST) (对应 DSREAD)
C
C 纯 Fortran 运行: OPEN/WRITE/READ 都走 libgfortran 同一连接 → PASS
C 混合运行:        GAPOPN 与 RDR 走 C++ UnitManager (独立 FILE*/fd),
C                  WRIT 走 gfortran runtime → C++ 读不到 Fortran 缓冲数据
      PROGRAM DRV
      INTEGER IS
      CALL GAPOPN(IS)
      IF (IS .NE. 0) THEN
          PRINT *, 'OPEN ERR IS=', IS
          GO TO 999
      END IF
      CALL WRIT
      CALL RDR
999   CONTINUE
      END
