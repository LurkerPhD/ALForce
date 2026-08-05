C gap_equiv_char_multi.f -- source: benchmarks/NASTRAN-95/source/mds/khrbcd.f
C EDD cycle: khrbcd  failure: BUILD_FAIL (bisect 20260805)
C
C EQUIVALENCE of CHARACTER variables of different lengths:
C   CHARACTER*100 K100, CHARACTER*80 K80, CHARACTER*72 K72,
C   CHARACTER*8 K8
C   EQUIVALENCE (K100,K80,K72,K8,B4(1))
C deepf2c emits a binding for every pair inside the function and the
C internal storage symbol names disagree
C (_f2c_equiv_k100_k8 vs _f2c_equiv_k100_k80) → redeclaration of
C 'f2c::fstring<100>& k100' / '_f2c_equiv_k100_k8' was not declared.
C
C Expected (Fortran): prints the overlapping substring.
      PROGRAM GAP_MAIN
      CHARACTER*100 K100
      CHARACTER*80 K80
      CHARACTER*8 K8
      EQUIVALENCE (K100,K80,K8)
      K100 = 'HELLO WORLD'
      PRINT *, K80(1:5)
      PRINT *, K8
      END
