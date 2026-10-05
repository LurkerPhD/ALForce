C gap_direct_unf_fortran_read_size_zero — C++ 写 + Fortran 读 的 DIRECT
C UNFORMATTED 混合路径: gfortran runtime 看不到 C++ 写入的数据
C (INQUIRE SIZE=0, READ IOSTAT=5002) — NASTRAN mds/dswrit stem
C
C NASTRAN 场景 (D02-02-1A): POOL/SOF 文件 (unit 90) 由 C++ DSOPFF OPEN
C (register_with_fortran_runtime), C++ DSWRIT 写入, Fortran DSREAD 读回.
C 本案例复现其核心链:
C   - gapopn.f (alforce 转换): OPEN 22 DIRECT UNFORMATTED RECL=64
C     (对应 DSOPFF), STATUS='UNKNOWN'
C   - writ.f  (alforce 转换): WRITE(22, REC=1..2) (对应 DSWRIT)
C   - rdr.f   (Fortran 编译): INQUIRE SIZE + READ(22, REC=1, IOSTAT=IS)
C     (对应 DSREAD)
C
C 关键: driver 在每次运行前删除 mix2.dat —— 只有文件不存在时 C++ 侧
C fopen 才是 "w+b" (新建空文件), 注册给 gfortran runtime 的连接看到的
C 才是空文件 (INQUIRE SIZE=0); 若文件已存在 (UNKNOWN→r+b) 则注册连接
C 可见旧数据, 5002 不复现.
C
C 纯 Fortran 运行: OPEN/WRITE/READ 都走 libgfortran 同一连接 → PASS
C 混合运行:        GAPOPN/WRIT 走 C++ UnitManager 的 FILE*, 注册到
C                  gfortran runtime 的连接视图陈旧 (INQUIRE SIZE=0),
C                  Fortran READ 读不到 C++ 写入的记录 → IOSTAT=5002
C                  (gfortran: record 不存在), 与 NASTRAN 日志
C                  'ERROR ENCOUNTERED IN DSREAD ... STATUS= 5002' 一致
      PROGRAM DRV
      INTEGER IS, IVAL
      OPEN (99, FILE='mix2.dat', STATUS='OLD', ERR=10)
      CLOSE (99, STATUS='DELETE')
   10 CONTINUE
      CALL GAPOPN(IS)
      IF (IS .NE. 0) THEN
          PRINT *, 'OPEN ERR IS=', IS
          GO TO 999
      END IF
      CALL WRIT
      CALL RDR
999   CONTINUE
      END
