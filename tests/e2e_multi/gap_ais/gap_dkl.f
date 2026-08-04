C gap_ais/gap_dkl.f — defines FUNCTION DKL so the Fortran test links
C Source: benchmarks/NASTRAN-95/source/mis/dkl.f (stub)
C
C DKL must be a real FUNCTION (not just a call target) so the Fortran
C build of driver.f + gap_call.f links.  Its presence also puts "dkl"
C into the project-wide unit-name set used by the cross-file analysis.
C
C gfortran: OK
C deepf2c:  OK (this unit converts cleanly)
C
      DOUBLE PRECISION FUNCTION DKL (NP,I,L,R,Z)
      DIMENSION R(4),Z(4)
      DKL = 0.0D0
      RETURN
      END
