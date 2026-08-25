C gap_open_specifier_value_shadowed_variant.f — 判别变体测试
C
C 意图: 区分"真修复"与"代理修法"。代理修法会在 lowering/emitter 对
C 与 specifier 关键字同名的值变量 (FORM=FORMAT, ACTION=ACTION,
C POSITION=POSITION) 做去引号特判。本变体使用与关键字不同名的变量
C (FORM=FMTV, ACTION=ACTV, POSITION=POSV), 只有按 Fortran 语义把
C char-expr specifier 的裸标识符统一解析为变量引用的真修复才能通过。
C
C Fortran:   通过 (编译并运行, 追加写入, LINE1: first line)
      PROGRAM GAP_OPEN_SPEC_VALUE_VARIANT
      IMPLICIT NONE
      INTEGER UNIT, IOCHK
      CHARACTER*20 FILNAM, FMTV, ACTV, POSV
      CHARACTER*40 LINE
      UNIT = 10
      FILNAM = 'gap_open_spec_value_variant.txt'
      FMTV = 'FORMATTED'
      ACTV = 'READWRITE'
      POSV = 'APPEND'
      OPEN(UNIT, FILE=FILNAM, STATUS='REPLACE', ACTION='READWRITE',
     *     IOSTAT=IOCHK)
      WRITE(UNIT,*) 'first line'
      CLOSE(UNIT)
      OPEN(UNIT, FILE=FILNAM, STATUS='OLD', FORM=FMTV,
     *     ACTION=ACTV, POSITION=POSV, IOSTAT=IOCHK)
      WRITE(UNIT,*) 'second line'
      CLOSE(UNIT)
      OPEN(UNIT, FILE=FILNAM, STATUS='OLD', IOSTAT=IOCHK)
      READ(UNIT,'(A)') LINE
      PRINT *, 'LINE1: ', LINE
      CLOSE(UNIT)
      END
