C gap_end_var_do_body.f
C 来源: benchmarks/NASTRAN-95/source/mis/piklvl.f (SUBROUTINE PIKLVL)
C 生产周期: piklvl  失败: DIFF (D01-01-1A, BANDWIDTH 16 vs 15, SEQGP 不同)
C
C 根因:
C   变量名 END 是 Fortran 保留字。piklvl.f 声明了 INTEGER END 并在
C   DO 循环体内使用 END=SIZE(I)+J-1 赋值。deepf2c 解析时把这一行
C   当作 END 语句(程序/子程序结束边界), 导致 DO 270 循环体在第一条
C   语句 J=STPT(I) 后即被截断:
C     for (i = 1; i <= xc; ++i) { j = stpt(i); }   ! 只有这一句在循环内
C     end = size_(i) + j - 1;                      ! 其余语句全部落到循环外
C   且循环结束后 i=xc+1, size_(i) 越界读。
C   对照实验: 把 END 改名为 EE 后 4 配置全部 PASS → 触发点就是 END 变量名。
C
C Fortran:   通过 (打印 PASS)
C deepf2c:   失败 (DIFF: 循环体截断 → 结果错误/越界)
      SUBROUTINE GAPDO(XC, SIZE, STPT, NHIGH, NLOW, NACUM, IDPTH)
      INTEGER SIZE(1), STPT(1), NHIGH(1), NLOW(1), NACUM(1)
      INTEGER XC, IDPTH, END
C
      DO 270 I=1,XC
      J  =STPT(I)
      END=SIZE(I)+J-1
      DO 200 K=1,IDPTH
      NHIGH(K)=NACUM(K)
      NLOW(K) =NACUM(K)
  200 CONTINUE
      NHIGH(J)=NHIGH(J)+1
  270 CONTINUE
      RETURN
      END
      PROGRAM GAPMAIN
      INTEGER SIZE(10), STPT(10)
      DIMENSION NHIGH(10), NLOW(10), NACUM(10)
      DATA STPT /1,2,3,4,5,6,7,8,9,10/
      DATA SIZE /1,1,1,1,1,1,1,1,1,1/
      DATA NACUM /5,5,5,5,5,5,5,5,5,5/
      DO 5 K=1,10
      NHIGH(K)=0
      NLOW(K)=0
    5 CONTINUE
      CALL GAPDO(3, SIZE, STPT, NHIGH, NLOW, NACUM, 1)
      WRITE (*,*) 'NHIGH(1)=',NHIGH(1),'NHIGH(2)=',NHIGH(2),
     $            'NHIGH(3)=',NHIGH(3),'NLOW(1)=',NLOW(1)
      IF (NHIGH(1).EQ.5 .AND. NHIGH(2).EQ.1 .AND.
     $    NHIGH(3).EQ.1 .AND. NLOW(1).EQ.5) THEN
          PRINT *, 'PASS'
      ELSE
          PRINT *, 'FAIL'
      END IF
      END
