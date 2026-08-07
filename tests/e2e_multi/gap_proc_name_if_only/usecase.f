C gap_proc_name_if_only - local variable CASE collides with SUBROUTINE CASE
C Source: benchmarks/NASTRAN-95/source/mds/dbmmgr.f (lines 67, 96)
C
C Pattern: INTEGER CASE / 4HCASE / is a local variable with a Hollerith
C DATA value, used ONLY in IF conditions (NAME .EQ. CASE).  It is never
C assigned, so collect_hir_var_names (which does not recurse into
C HirIf.condition) never marks it used_as_variable.  With SUBROUTINE CASE
C defined in case.f, the lowering guard "is_procedure(name) and not
C used_as_variable" skips the declaration, but the reference `case_` is
C still emitted -> g++: 'case_' was not declared in this scope.
C
C Fortran:   OK (compiles + runs, prints NO MATCH / MATCH)
C deepf2c:   FAIL (C++ build: 'case_' was not declared in this scope)
      SUBROUTINE USECASE( NAME )
      INTEGER NAME
      INTEGER CASE / 4HCASE /
      INTEGER XYCD / 4HXYCD /
      IF ( NAME .EQ. CASE ) GO TO 50
      IF ( NAME .EQ. XYCD ) GO TO 50
      PRINT *, 'NO MATCH'
      RETURN
50    CONTINUE
      PRINT *, 'MATCH'
      RETURN
      END
