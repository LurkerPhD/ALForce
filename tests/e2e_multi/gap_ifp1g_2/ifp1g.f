c     gap_ifp1g_2/ifp1g.f — 来源: benchmarks/NASTRAN-95/source/mis/ifp1g.f
c     dummy 数组参数名为 CASE (C++ 关键字)。
c     - 单文件转换: 符号表无 SUBROUTINE CASE, safe_ident("case")="case_"
c       不与任何 ABI 过程名冲突 → 声明/引用一致, 编译通过 (ifp1g 当初
c       PASS 的原因)。
c     - 批量转换(与 case.f 一起, 共享符号表): "case_" 与 SUBROUTINE CASE
c       的 ABI 名冲突 → _survey_units 将符号 cpp_name 改为 "case_var"
c       (引用处使用), 但参数 void* deref 处 (lower_to_cppir.py 参数构建
c       用 safe_ident 名查符号表失败, 表 key 是 Fortran 名 "case") 回退
c       到 "case_" (声明处) → 'case_var' was not declared (BUILD_FAIL)。
      SUBROUTINE IFP1G (ITYPE,CASE,ISUB1)
      INTEGER CASE(200,2)
      CASE(1,ISUB1) = 123
      ITYPE = CASE(1,1)
      RETURN
      END
