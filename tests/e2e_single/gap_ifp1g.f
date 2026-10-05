c     gap_ifp1g.f — 来源: benchmarks/NASTRAN-95/source/mis/ifp1g.f × mis/case.f
c     生产周期: baseline (PASS 集合混合构建)   失败: BUILD_FAIL
c     生产错误: ifp1g.cpp: error: 'case_var' was not declared in this scope;
c               did you mean 'case_'?
c
c     根因: dummy 数组参数名为 CASE (C++ 关键字)。项目中存在 SUBROUTINE CASE,
c           ABI 名 "case_" 与 safe_ident("case") = "case_" 冲突。
c           LowerToCppIRPass._survey_units 将符号表 cpp_name 改为 "case_var"
c           (引用处使用它), 但参数 void* deref 处 (lower_to_cppir.py 参数构建
c           用 safe_ident 名查符号表失败, 表 key 是 Fortran 名 "case") 回退到
c           "case_" — 声明 (case_) 与引用 (case_var) 不一致 → 编译失败。
c
c     Fortran: 编译运行通过 (gfortran)
c     alforce: C++ 编译失败 (BUILD_FAIL)

      SUBROUTINE CASE
      RETURN
      END

      SUBROUTINE IFP1G (ITYPE,CASE,ISUB1)
      INTEGER CASE(200,2)
      CASE(1,ISUB1) = 123
      ITYPE = CASE(1,1)
      RETURN
      END

      PROGRAM MAIN
      INTEGER ARR(200,2)
      INTEGER ITYPE, ISUB1
      ITYPE = 0
      ISUB1 = 1
      ARR(1,1) = 0
      CALL IFP1G (ITYPE, ARR, ISUB1)
      PRINT *, 'ITYPE =', ITYPE, ' (expected 123)'
      IF (ITYPE .EQ. 123) THEN
         PRINT *, 'PASS'
      ELSE
         PRINT *, 'FAIL'
      END IF
      END
