C     Test: ENTRY referencing COMMON variables
C     Entry function must be able to access COMMON block variables
C     that are declared in the parent subroutine.
C
C     Extracted from: benchmarks/NASTRAN-95/source/mis/a42a8.f
C     Original: ENTRY A8 2 K8 (C,KC,NOTUSE) references NCPW
C               from COMMON /SYSTEM/
      subroutine main
      common /BLOCK/ x, y
      real x, y
      entry show
      x = 10.0
      y = 20.0
      write(6, *) x, y
      return
      end

      program prog
      call show
      call main
      call show
      end
