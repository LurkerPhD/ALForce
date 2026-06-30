      program main
c     Test: COMMON block size collision with DIMENSION variable.
c     When a variable name is used as scalar in COMMON but also
c     appears as DIMENSION in another function, the COMMON block
c     size must NOT be inflated.
      common /testblk/ a, b, c, d
      integer a, b, c, d
      a = 1
      b = 2
      c = 3
      d = 4
      call setter
      write(6, *) a, b, c, d
      end

c     This subroutine's DIMENSION A(10) must NOT affect
c     COMMON /TESTBLK/'s scalar A.
      subroutine setter
      dimension a(10)
      integer i
      do 10 i = 1, 10
        a(i) = i * 10
   10 continue
      end
