c     Argument mismatch: Type mismatch (ifort common pattern)
c     INTEGER passed where REAL expected (or vice versa)
c     The callee interprets the bits differently.
c     This is used for type-punning, byte manipulation, etc.

      subroutine sub_use_real(r)
      real r
c     Expects a REAL but might get an INTEGER
      write(6, '(f10.2)') r
      end

      subroutine sub_use_int(n)
      integer n
c     Expects an INTEGER but might get a REAL
      write(6, '(i10)') n
      end

      subroutine sub_use_double(d)
      double precision d
      write(6, '(f15.5)') d
      end

      program prog
      integer ival
      real rval
      double precision dval

c     Pass INTEGER where REAL expected
c     The bits of the integer are reinterpreted as float
      ival = 1078530011     ! This is approximately 3.14 in IEEE 754
      write(6, '(a)') 'Pass INTEGER to REAL parameter:'
      call sub_use_real(ival)

c     Pass REAL where INTEGER expected
      rval = 3.14
      write(6, '(a)') 'Pass REAL to INTEGER parameter:'
      call sub_use_int(rval)

c     Pass REAL where DOUBLE PRECISION expected
c     This is dangerous - reads beyond the 4 bytes of REAL
      rval = 1.5
      write(6, '(a)') 'Pass REAL to DOUBLE parameter (UB but common):'
      call sub_use_double(rval)

c     Pass single INTEGER where two INTEGERs expected
c     (not directly testable with type system, but the pattern exists)
      end
