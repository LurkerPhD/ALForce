! F2C_EXPECT_EXIT 41 -- `stop 02345` terminates deliberately with status 2345,
! which the process reports as 2345 mod 256 = 41 (same value from gfortran and
! ifort).  Exiting non-zero is what this test asserts, not a crash.
      program prog
      do i=1,2
        if (i .eq. 2) stop 02345
        write(6, '(a,i2)') 'iteration', i
      enddo
      end
