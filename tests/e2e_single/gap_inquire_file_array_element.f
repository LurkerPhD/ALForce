C gap_inquire_file_array_element.f — 来源: benchmarks/MYSTRAN/Source/UTIL/FILE_INQUIRE.f90
C 生产周期: 循环 stem FILE_INQUIRE  失败: BUILD_FAIL (C++ 编译错误)
C
C 根因: FILNAM 是 CHARACTER 数组, 循环内 INQUIRE(FILE=FILNAM(I), EXIST=LEXIST,
C       OPENED=LOPND) 取的是数组的第 I 个元素(标量字符串)。deepf2c 生成的
C       C++ 中数组下标 (I) 被丢失, 变成 f2c::inquire_file(filnam), 传入整个
C       f2c::arr<f2c::fstring<N>> 数组, 而 inquire_file 只接受 fstring<N>
C       或 const char* → 无匹配重载 → C++ 编译失败 (BUILD_FAIL)。
C
C Fortran:   通过 (编译并运行, LEXIST 输出 T/F)
C deepf2c:   失败 (BUILD_FAIL, inquire_file 实参类型不匹配)
      PROGRAM GAP_INQUIRE_FILE_ARRAY_ELEMENT
      CHARACTER*64 FILNAM(100)
      LOGICAL LEXIST, LOPND
      INTEGER I
      OPEN (UNIT=10, FILE='gap_inquire_file_array_element_tmp.txt',
     1      STATUS='REPLACE')
      CLOSE (UNIT=10)
      FILNAM(1) = 'gap_inquire_file_array_element_tmp.txt'
      FILNAM(2) = 'no_such_file_xyz.txt'
      DO I = 1, 2
        INQUIRE (FILE=FILNAM(I), EXIST=LEXIST, OPENED=LOPND)
        IF (I .EQ. 1 .AND. (.NOT. LEXIST)) THEN
          PRINT *, 'FAIL: LEXIST should be TRUE for existing file'
        ELSE IF (I .EQ. 2 .AND. LEXIST) THEN
          PRINT *, 'FAIL: LEXIST should be FALSE for missing file'
        ELSE
          PRINT *, 'PASS: ', FILNAM(I), ' LEXIST=', LEXIST,
     1              ' LOPND=', LOPND
        END IF
      END DO
      END
