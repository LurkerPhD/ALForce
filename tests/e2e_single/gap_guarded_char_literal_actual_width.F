! Provenance: benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_write.F
!   (tests.inc defines NDIMS/BAD_NAME macros inside the #ifndef UD_TESTS_INC
!   guard; test_nf_def_dim call nf_def_dim(ncid, 'a/b', 8, dimid) sits next
!   to a macro-expanded guarded actual.)
!
! Failure: nf_test CRASHED (suite exited 8) in the nf_varsio EDD cycle —
!   nf_test reported "bad name: No error" (129 failures in test_nf_def_dim)
!   and nf_get_att_text value failures, because the CHARACTER literal actual
!   next to a guarded-macro argument is lowered with the assumed-length
!   dummy's width: f2c::fstring<1> _f2c_arg_1_value = "a/b" plus hidden
!   length len(fstring<1>) == 1, truncating the name to "a" in the callee.
!
! Fortran reference: PASS under gfortran/ifort x i4/i8.
#ifndef GAP_GUARD_UD
#define GAP_GUARD_UD
#define GAP_NDIMS 5
#endif

      integer function check_name(ncid, name, dlen, dimid)
      implicit none
      integer, intent(in) :: ncid, dlen
      integer, intent(out) :: dimid
      character(len=*), intent(in) :: name
      dimid = 0
      if (len(name) .eq. 3 .and. name .eq. 'a/b') then
        check_name = 0
      else
        check_name = 1
      end if
      end

      program main
      implicit none
      interface
        integer function check_name(ncid, name, dlen, dimid)
          integer, intent(in) :: ncid, dlen
          integer, intent(out) :: dimid
          character(len=*), intent(in) :: name
        end function check_name
      end interface
      integer err, dimid
      err = check_name(GAP_NDIMS, 'a/b', 8, dimid)
      if (err .eq. 0) then
        print *, 'PASS'
      else
        print *, 'FAIL', err
      end if
      end
