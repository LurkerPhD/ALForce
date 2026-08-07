C gap_proc_name_if_only - SUBROUTINE CASE
C Source: benchmarks/NASTRAN-95/source/mis/case.f
C
C This project-wide procedure name is what triggers the collision:
C in usecase.f the same name CASE is a LOCAL VARIABLE.  Because
C "case" is registered as a procedure in the global symbol table,
C lowering's declaration guard (is_procedure + not used_as_variable)
C drops the local variable's declaration.
      SUBROUTINE CASE
      PRINT *, 'CASE SUBROUTINE'
      RETURN
      END
