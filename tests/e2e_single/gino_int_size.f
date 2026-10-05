      program main
      implicit integer (a-z)
      integer arr(5)

c     Test alt-return CALL with trailing label block.
c     CALL TEST_SUB with * alt-return — if the parser splits the
c     label_901 block into an implied_program unit, alforce must
c     merge it back into main() so the alt-return goto targets
c     are in the same C++ function scope.
c
c     Also test CALL EXIT → std::exit mapping via do_exit helper.
      call test_sub(*901, 42, arr)
      write(*,*) 'PASS: alt-return not taken, arr(1)=', arr(1)
      call do_exit(0)

  901 continue
      write(*,*) 'PASS: alt-return taken'

      end

      subroutine test_sub(*, n, a)
      integer n, a(5)
      if (n .lt. 0) return 1
      a(1) = n
      return
      end

      subroutine do_exit(n)
      integer n
      call exit(n)
      end
