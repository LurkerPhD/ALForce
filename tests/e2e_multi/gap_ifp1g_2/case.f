c     gap_ifp1g_2/case.f — 来源: benchmarks/NASTRAN-95/source/mis/case.f
c     SUBROUTINE CASE 的 ABI 名是 "case_"。它在批量转换(多文件共享
c     符号表)中进入 ifp1g.f 的转换上下文, 与 ifp1g.f 中 dummy 参数
c     CASE 的 safe_ident "case_" 冲突, 触发 LowerToCppIRPass
c     _survey_units 的参数重命名 (cpp_name → case_var)。
c     仅此过程存在即可触发 — 函数体已精简到最小。
      SUBROUTINE CASE
      RETURN
      END
