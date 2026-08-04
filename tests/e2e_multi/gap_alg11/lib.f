C     Defines FUNCTION ALG9 — the external callee (mirrors mis/alg9.f).
C
C     lib.f must be converted alongside caller.f so that the cross-file map
C     (func_def_file) registers 'alg9'.  With the callee defined in-project,
C     the missing #include is the root cause; an implicit external call
C     (callee absent from the project) would instead get a forward
C     declaration and compile fine.
      FUNCTION ALG9 (H,S,V2)
      REAL H,S,V2
      ALG9 = H + S + V2
      RETURN
      END
