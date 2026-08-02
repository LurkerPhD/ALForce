C     Test: ENTRY CHARACTER*(*) param used in internal file WRITE
C     The CHARACTER*(*) parameter must be usable as an fstring target
C     in sprintf (internal file I/O).
C
C     Extracted from: benchmarks/NASTRAN-95/source/mis/a42a8.f
C     Original: ENTRY A4 2 K8 (A,B,KC) does WRITE(KC,10) A,B
C               where KC is CHARACTER*(*)
      subroutine main(a, kc)
      character*8     kc
      real            a
      entry write_it(a, kc)
C     (kc is CHARACTER*(*) via entry)
      write(kc, '(F6.2)') a
      return
      end

      program prog
      character*8 buf
      buf = '        '
      call write_it(3.14, buf)
      write(6, *) buf
      end
