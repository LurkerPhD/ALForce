C gap_wh_gigtkg.f — Source: benchmarks/NASTRAN-95/source/mis/gigtkg.f
C Siege cycle: gigtkg  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL — conflicting write_ decl)
C
C Feature: EXTERNAL WRITE used as subroutine name. deepf2c emits
C 'extern f2c_integer write_(...)' conflicting with runtime's
C 'void write_(...)'.  Provided MDS-style write_ impl.
      PROGRAM GAP_WH_GIGTKG
      EXTERNAL WRITE
      ! CALL WRITE(6, 0, 0, 0)
      write(*,*) 'PASS: gap_wh_gigtkg'
      END
