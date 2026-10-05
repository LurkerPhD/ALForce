C gap_inquire_trim.f — 来源: benchmarks/NASTRAN-95/source/mds/nasopn.f
C 生产周期: baseline 混合构建  失败: DIFF (二进制启动即败, NASINFO 打不开)
C
C 根因: nasopn.f 用 CHARACTER*80 IFILE 构造 NASINFO 路径, 随后
C       INQUIRE(FILE=IFILE, EXIST=...) 依赖 Fortran 标准语义:
C       INQUIRE/OPEN 的文件名尾随空格被忽略 (gfortran 自动 trim)。
C       alforce 生成的 C++ 中 f2c::inquire_file(io.h) 只存 fstring.data()
C       指针、不 trim 尾随空格, exec() 里 fopen() 用带 66 个空格且无
C       NUL 的 80 字节路径 → ENOENT → EXIST=.FALSE. → NASINFO 打开失败。
C       对照: open_builder::file(const fstring<N>&) 有 trim_filename(),
C       所以 OPEN 成功而 INQUIRE 失败。
C
C Fortran:   通过 (编译并运行, EXIST=TRUE)
C alforce:   失败 (DIFF, C++ 侧 EXIST=FALSE)
      PROGRAM GAP_INQUIRE_TRIM
      CHARACTER*80 IFILE
      LOGICAL IEXIST
C     IFILE 是 80 字节空格填充 (Fortran 惯用法, 同 nasopn.f 的 IFILE)
      IFILE = 'gap_inquire_trim_tmp.txt'
C     先用 OPEN 创建该文件 (alforce 的 open_builder 会 trim, 能成功)
      OPEN (UNIT=10, FILE=IFILE, STATUS='UNKNOWN')
      CLOSE (UNIT=10)
C     INQUIRE 必须忽略尾随空格 (Fortran 标准)
      INQUIRE (FILE=IFILE, EXIST=IEXIST)
      IF (IEXIST) THEN
        PRINT *, 'PASS: INQUIRE EXIST = TRUE'
      ELSE
        PRINT *, 'FAIL: INQUIRE EXIST = FALSE'
      END IF
      END
