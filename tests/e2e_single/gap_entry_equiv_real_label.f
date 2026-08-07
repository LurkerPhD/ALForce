C gap_entry_equiv_real_label.f
C 来源: benchmarks/NASTRAN-95/source/mis/ofp.f (SUBROUTINE OFP + ENTRY OFPDMP)
C 生产周期: baseline  失败: BUILD_FAIL
C   f2c_log/baseline.log 唯一编译错误:
C     ofp.cpp:3047:14: error: label 'label_1830' used but not defined
C     (ofpdmp 函数体内 goto label_1830 无定义; ofp 主函数内 label_1830 存在,
C      但附着在 REAL 数组元素赋值上, 该赋值被吞掉)
C Fortran:   通过 (gfortran 编译运行 exit 0, stdout 自检 PASS)
C deepf2c:   失败 (生成的 C++ 报 label 'label_1830' used but not defined)
C
C 根因 (src/lowering/entry_hir.py 尾部段复制路径):
C   REAL 数组与内建转换函数 REAL 同名, 数组元素赋值 REAL(K) = IOUT(1)
C   在 lowering 中被静默吞掉。当该语句附着 label 且位于 ENTRY 共享尾部段
C   (label 段首语句被吞) 时, ENTRY 复制路径不生成该 label 定义,
C   而段内其余语句 (IMAG/GO TO) 保留 → 生成函数引用未定义的 label。
C   生产 ofp 中 REAL 经 EQUIVALENCE (FREAL(1), REAL(1)) 与 FREAL 别名,
C   IMPLICIT INTEGER (A-Z) 使 REAL 为 INTEGER 数组。
      PROGRAM GAPMAIN
      CALL GAPENT(0)
      END
      SUBROUTINE GAPSUB
      IMPLICIT INTEGER (A-Z)
      INTEGER REAL(10), IMAG(5), IOUT(10)
      REAL FREAL(10)
      EQUIVALENCE (FREAL(1), REAL(1))
      IOUT(1) = 42
      IOUT(3) = 43
      IOUT(9) = 99
      GO TO 1830
      ENTRY GAPENT(IFLAG)
      IOUT(1) = 42
      IOUT(3) = 43
      IOUT(9) = 99
      GO TO 1830
 1830 REAL(1) = IOUT(1)
      REAL(2) = IOUT(3)
      IMAG(1) = IOUT(9)
      GO TO 1850
 1850 PRINT *, REAL(1), REAL(2), IMAG(1)
      IF (REAL(1) .EQ. 42 .AND. REAL(2) .EQ. 43 .AND. IMAG(1) .EQ. 99)
     1    THEN
          PRINT *, 'PASS'
      ELSE
          PRINT *, 'FAIL'
      END IF
      RETURN
      END
