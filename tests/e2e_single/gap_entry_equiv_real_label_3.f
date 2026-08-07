C gap_entry_equiv_real_label_3.f — 版本 3: 复现生产 BUILD_FAIL
C 来源: benchmarks/NASTRAN-95/source/mis/ofp.f (SUBROUTINE OFP + ENTRY OFPDMP)
C 生产周期: baseline  失败: BUILD_FAIL
C   f2c_log/baseline.log 唯一编译错误:
C     ofp.cpp:3047:14: error: label 'label_1830' used but not defined
C Fortran:   通过 (gfortran 编译运行 exit 0, stdout 自检 PASS)
C deepf2c:   失败 (生成的 C++ 报 label 'label_1830' used but not defined)
C
C 根因链 (两处):
C   1. parser 把 REAL(<expr>) = <expr> 数组元素赋值误解析为 REAL 类型
C      Declaration (REAL 是类型关键字), 赋值语义丢失 (见 parse.json:
C      "label": 1830, "var_type": "REAL", "variables": []);
C   2. ENTRY 尾部复制路径 src/lowering/entry_hir.py 对 HirDeclaration 直接
C      continue (跳过 lowering), 带 label 的 Declaration 的 label 不生成。
C      生产 OFPDMP 的 ENTRY 段内第一个 RETURN (INSUFFICIENT CORE 分支)
C      截断 entry body (end_idx), 使 1830 段落入尾部复制范围 → label_1830
C      丢失 → 1960 段 IF (.NOT. EOR) GO TO 1830 未定义 → BUILD_FAIL。
C 本版本在 ENTRY 段内 1830 段之前放置 RETURN, 复刻该截断结构。
      PROGRAM GAPMAIN
      CALL GAPENT(0)
      END
      SUBROUTINE GAPSUB
      IMPLICIT INTEGER (A-Z)
      INTEGER REAL(10), IMAG(5), IOUT(10)
      LOGICAL EOR
      REAL FREAL(10)
      EQUIVALENCE (FREAL(1), REAL(1))
      OLDHRM = -1
      K = 0
      EOR = .FALSE.
      IOUT(1) = 42
      IOUT(3) = 43
      IOUT(9) = 99
      GO TO 1820
      ENTRY GAPENT(IFLAG)
      OLDHRM = -1
      K = 0
      EOR = .FALSE.
      IOUT(1) = 42
      IOUT(3) = 43
      IOUT(9) = 99
      IF (IFLAG .EQ. 0) GO TO 1820
      RETURN
 1810 FROM = 1810
      EOR = .TRUE.
 1820 ITEMP = MOD(IOUT(1), 500000)
      NHARM = (IOUT(1) - ITEMP) / 500000
      IOUT(1) = ITEMP
      IF (OLDHRM .EQ. -1) OLDHRM = NHARM
      IF (NHARM .NE. OLDHRM .OR. K .GE. 5) GO TO 1850
      K = K + 1
 1830 REAL(2*K-1) = IOUT(1)
      REAL(2*K  ) = IOUT(3)
      IMAG(  K  ) = IOUT(9)
      GO TO 1810
 1840 EOR = .TRUE.
      IF (K .LE. 0) GO TO 60
 1850 FMT = 0
 1960 K = 1
      OLDHRM = NHARM
      IF (.NOT. EOR) GO TO 1830
      GO TO 60
   60 PRINT *, REAL(1), REAL(2), IMAG(1)
      IF (REAL(1) .EQ. 42 .AND. REAL(2) .EQ. 43 .AND. IMAG(1) .EQ. 99)
     1    THEN
          PRINT *, 'PASS'
      ELSE
          PRINT *, 'FAIL'
      END IF
      RETURN
      END
