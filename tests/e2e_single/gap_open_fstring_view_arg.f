C gap_open_fstring_view_arg.f — 来源: benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90
C 生产周期: FILE_OPEN 失败: BUILD_FAIL
C
C 根因: OPEN 语句的 specifier 值来自 CHARACTER(LEN=*) 假参数时, 生成代码
C       以 f2c::fstring_view 调用 open_builder 方法, 但 runtime io.h 的
C       open_builder 只有 const fstring<N>& 与 const char* 两个重载,
C       没有 fstring_view 重载 → 编译失败。
C       涉及行: FILE_OPEN.f90 的
C         OPEN ( UNIT, FILE=FILNAM, STATUS=STATUS, ..., IOSTAT=IOCHK )
C       其中 FILNAM/STATUS 等均为 CHARACTER(LEN=*) 假参数 → 生成
C         f2c::open(unit).file(filnam).status(status)... 编译报错
C         "no matching function for call to 'f2c::open_builder::file(
C          f2c::fstring_view&)'"。
C       对照: 固定长度 CHARACTER 变量生成 fstring<N>, 有重载可匹配。
C
C Fortran:   通过 (编译并运行, 打开文件成功, 输出 iochk= 0)
C deepf2c:   失败 (CPP_BUILD_FAIL, fstring_view 无匹配重载)
      SUBROUTINE OPEN_IT(UNIT, FNAME, FST)
      INTEGER UNIT, IOCHK
      CHARACTER*(*) FNAME, FST
      OPEN(UNIT, FILE=FNAME, STATUS=FST, IOSTAT=IOCHK)
      WRITE(*,*) 'iochk=', IOCHK
      CLOSE(UNIT)
      END

      PROGRAM MAIN
      CALL OPEN_IT(10, 'gap_fsv.txt', 'REPLACE')
      END
