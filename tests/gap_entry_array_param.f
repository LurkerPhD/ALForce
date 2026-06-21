C     Test: ENTRY with array parameter
C     The entry's array parameter must be emitted as f2c::arr<T>,
C     not as a scalar reference.
C
C     Extracted from: benchmarks/NASTRAN-95/source/mis/a42a8.f
C     Original: ENTRY A8 2 K8 (C,KC,NOTUSE) where C is REAL C(2)
      subroutine parent(a, c)
      real a
      real c(2)
      entry child(a, c)
C     (c is REAL via entry — dimensions inherited from parent)
      c(1) = a
      c(2) = a * 2.0
      return
      end

      program prog
      real result(2)
      call parent(5.0, result)
      write(6, *) result(1), result(2)
      call child(5.0, result)
      write(6, *) result(1), result(2)
      end
