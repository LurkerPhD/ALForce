C gap_inquire_file_array_element_variant.f — 判别变体
C 来源: gap_inquire_file_array_element (MYSTRAN UTIL/FILE_INQUIRE)
C
C 意图: 区分"权威修复"(parser 用 parse_expression 完整解析 INQUIRE
C       spec 值, 通用支持任意表达式) 与"单下标特判"代理修法。若修复
C       只在 _parse_inquire_spec_value 特判 name(I) 单下标形态,
C       本测试的多维数组元素 INQUIRE(FILE=FILNAM(I,1), ...) 仍会
C       丢失下标 → 生成 f2c::inquire_file(filnam) → BUILD_FAIL。
      PROGRAM GAP_INQUIRE_FILE_ARRAY_ELEMENT_VARIANT
      CHARACTER*64 FILNAM(100,5)
      LOGICAL LEXIST
      INTEGER I
      FILNAM(1,1) = 'gap_inquire_file_array_element_variant_tmp.txt'
      FILNAM(2,1) = 'no_such_file_xyz.txt'
      OPEN (UNIT=10,
     1      FILE='gap_inquire_file_array_element_variant_tmp.txt',
     2      STATUS='REPLACE')
      CLOSE (UNIT=10)
      DO I = 1, 2
        INQUIRE (FILE=FILNAM(I,1), EXIST=LEXIST)
        IF (I .EQ. 1 .AND. (.NOT. LEXIST)) THEN
          PRINT *, 'FAIL: LEXIST should be TRUE for existing file'
        ELSE IF (I .EQ. 2 .AND. LEXIST) THEN
          PRINT *, 'FAIL: LEXIST should be FALSE for missing file'
        ELSE
          PRINT *, 'PASS: ', FILNAM(I,1), ' LEXIST=', LEXIST
        END IF
      END DO
      END
