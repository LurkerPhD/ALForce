C     Test: ENTRY CHARACTER*(*) parameter vs parent local variable
C     The entry's CHARACTER*(*) param must not conflict with parent's
C     CHARACTER*8 local that shares the same name.
C
C     Extracted from: benchmarks/NASTRAN-95/source/mis/a42a8.f
C     Original: ENTRY A4 2 K8 (A,B,KC) where KC is CHARACTER*(*)
C               but parent has CHARACTER*8 KC
      subroutine parent(a, b, kc)
      character*8     kc, d
      real            a, b
      entry child(a, b, kc)
C     (kc is CHARACTER*(*) via entry — types already declared)
      d = 'HELLO   '
      write(kc, '(A8)') d
      return

      entry entry_a(a, b)
      d = 'WORLD   '
      write(kc, '(A8)') d
      return
      end

      program prog
      character*8 buf
      call parent(1.0, 2.0, buf)
      write(6, *) buf
      call child(1.0, 2.0, buf)
      write(6, *) buf
      end
