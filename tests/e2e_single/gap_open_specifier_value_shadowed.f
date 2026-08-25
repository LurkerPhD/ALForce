C gap_open_specifier_value_shadowed.f — 来源: benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90
C 生产周期: FILE_OPEN 失败: BUILD_FAIL
C
C 根因: OPEN 语句中 specifier 值变量名与 builder 方法名相同/前缀冲突时,
C       lowering 把值变量错误替换为关键字名的小写字符串字面量:
C         FORM=FORMAT          → form("format")       (应为 form(format))
C         ACTION=ACTION        → action("action")     (应为 action(action))
C         POSITION=POSITION    → position("position") (应为 position(position))
C       对照: STATUS=STATUS 正确生成 status(status), FILE=FILNAM 正确。
C       涉及行: FILE_OPEN.f90 的
C         OPEN ( UNIT, FILE=FILNAM, STATUS=STATUS, FORM=FORMAT,
C                ACCESS='SEQUENTIAL', ACTION=ACTION, POSITION=POSITION,
C                IOSTAT=IOCHK )
C       后果: 运行时以 "action"/"position" 等非法值调用 open_builder,
C       action 退化为按 STATUS 决定模式, POSITION='APPEND' 的追加语义丢失
C       → 本案例: 第二次打开以 APPEND 追加 'second line' 被写成覆盖,
C       读回第一行与 Fortran 不同 → DIFF。
C
C Fortran:   通过 (编译并运行, 追加写入, LINE1: first line)
C deepf2c:   失败 (DIFF, C++ 覆盖写入, LINE1: second line)
      PROGRAM GAP_OPEN_SPEC_VALUE
      IMPLICIT NONE
      INTEGER UNIT, IOCHK
      CHARACTER*20 FILNAM, FORMAT, ACTION, POSITION
      CHARACTER*40 LINE
      UNIT = 10
      FILNAM = 'gap_open_spec_value.txt'
      FORMAT = 'FORMATTED'
      ACTION = 'READWRITE'
      POSITION = 'APPEND'
      OPEN(UNIT, FILE=FILNAM, STATUS='REPLACE', ACTION='READWRITE',
     *     IOSTAT=IOCHK)
      WRITE(UNIT,*) 'first line'
      CLOSE(UNIT)
      OPEN(UNIT, FILE=FILNAM, STATUS='OLD', FORM=FORMAT,
     *     ACTION=ACTION, POSITION=POSITION, IOSTAT=IOCHK)
      WRITE(UNIT,*) 'second line'
      CLOSE(UNIT)
      OPEN(UNIT, FILE=FILNAM, STATUS='OLD', IOSTAT=IOCHK)
      READ(UNIT,'(A)') LINE
      PRINT *, 'LINE1: ', LINE
      CLOSE(UNIT)
      END
