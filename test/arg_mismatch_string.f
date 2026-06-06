c     Argument mismatch: Character length mismatch
c     Fortran passes hidden string length arguments.
c     Mismatch in character length between caller and callee
c     is common in ifort legacy code.

      subroutine sub_char(str, n)
c     Expects CHARACTER*10 but caller might pass different length
      character*10 str
      integer n
      write(6, '(a,i2,a,a)') 'strlen=', n, ' str=[', str, ']'
      end

      subroutine sub_char_star(str)
c     Assumed-length character
      character*(*) str
      write(6, '(a,a)') 'star str=[', str, ']'
      end

      subroutine sub_char_fixed(str)
c     Fixed-length character
      character*20 str
      write(6, '(a,a)') 'fixed20 str=[', str, ']'
      end

      program prog
      character*5 short
      character*15 medium
      character*30 long

      short = 'hello'
      medium = 'medium string'
      long = 'this is a very long string here'

c     Pass CHARACTER*5 where CHARACTER*10 expected
c     The hidden length parameter says 5, but subroutine thinks 10
      write(6, '(a)') '--- CHAR*5 passed to CHAR*10 ---'
      call sub_char(short, 5)

c     Pass CHARACTER*30 where CHARACTER*20 expected
      write(6, '(a)') '--- CHAR*30 passed to CHAR*20 ---'
      call sub_char_fixed(long)

c     Pass CHARACTER*5 to assumed-length
      write(6, '(a)') '--- CHAR*5 to CHAR*(*) ---'
      call sub_char_star(short)

c     Pass CHARACTER*30 to assumed-length
      write(6, '(a)') '--- CHAR*30 to CHAR*(*) ---'
      call sub_char_star(long)
      end
