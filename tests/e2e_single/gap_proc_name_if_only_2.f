C gap_proc_name_if_only_2.f - single-file reproduction of a
C procedure-colliding local variable used ONLY in IF conditions.
C Source: benchmarks/NASTRAN-95/source/mds/dbmmgr.f (local
C         INTEGER CASE / 4HCASE / used only in IF (NAME .EQ. CASE))
C         + benchmarks/NASTRAN-95/source/mis/case.f (SUBROUTINE CASE)
C Production cycle: baseline mixed build  failure: BUILD_FAIL
C
C Gap: a local variable whose name collides with a project-wide
C procedure (SUBROUTINE SOLID here) and which is referenced only inside
C IF conditions loses its declaration during lowering:
C   - symbol_collector's usage annotation (collect_hir_var_names) never
C     recurses into HirIf.condition, so used_as_variable stays False;
C   - _lower_hir_decl's guard (is_procedure(vname) and not
C     cur_sym.used_as_variable) then drops the declaration;
C   - lowering still emits the reference -> g++: 'solid' was not
C     declared in this scope.
C
C Discriminator vs gap_proc_name_if_only (multi-file, C++ keyword
C CASE): this test reproduces in a SINGLE .f and uses a NON-keyword
C colliding name (SOLID), so the trigger is purely the IF-condition-only
C usage - no C++ keyword escaping is involved.  After a fix, the
C hoisted `static f2c_integer solid` and the ABI-mangled `solid_()`
C subroutine coexist without a name collision, so the fix must make the
C IF-condition usage count, not rename the variable.
C
C Fortran:   OK (compiles + runs, prints NO MATCH / MATCH)
C deepf2c:   FAIL (C++ build: 'solid' was not declared in this scope)
      SUBROUTINE SOLID
      RETURN
      END

      SUBROUTINE USESOLID ( NAME )
      INTEGER NAME
      INTEGER SOLID / 4HSOLI /
      IF ( NAME .EQ. SOLID ) GO TO 50
      PRINT *, 'NO MATCH'
      RETURN
50    CONTINUE
      PRINT *, 'MATCH'
      RETURN
      END

      PROGRAM GAP_MAIN
      INTEGER NAME
      INTEGER SOLVAL
      SOLVAL = 4HSOLI
      NAME = 1
      CALL USESOLID( NAME )
      NAME = SOLVAL
      CALL USESOLID( NAME )
      END
