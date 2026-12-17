C     netCDF-Fortran fortran/nf_misc.F90 (nf_strerror) and
C     nf_test/test_read.F (test_nf_strerror). A NUL is a one-byte
C     SCAN set. Bytes after it must not enter the padded message.
      program check_message
      use iso_c_binding, only: c_null_char
      implicit none
      character(5) buffer
      character(4) message
      integer pos, n
      buffer = 'OK!xy'
      buffer(3:3) = achar(0)
      pos = scan(buffer, c_null_char)
      n = min(len_trim(buffer), len(message))
      if (pos .ne. 0) n = pos - 1
      message = ' '
      message(1:n) = buffer(1:n)
      if (pos .eq. 3 .and. message .eq. 'OK') then
         print *, 'PASS'
      else
         print *, 'FAIL: NUL position', pos, 'expected 3'
      endif
      end
