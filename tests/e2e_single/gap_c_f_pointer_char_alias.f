C netCDF-Fortran fortran/nf_misc.F90, nf_inq_libvers and nf_strerror.
C Keep the scalar CHARACTER pointer and replace the C string source
C with writable storage so a copy cannot pass the association check.
      program char_alias
      use iso_c_binding
      implicit none
      character(3), target :: buf
      character(3), pointer :: p
      type(c_ptr) :: addr

      buf = 'abc'
      nullify(p)
      addr = c_loc(buf)
      call c_f_pointer(addr, p)
      if (p /= 'abc') stop 1
      p(3:3) = 'X'
      if (buf /= 'abX') stop 2
      print *, 'PASS'
      end
