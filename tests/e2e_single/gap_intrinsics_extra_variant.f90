! Discriminating variant for intrinsics_extra:
! 1. Undeclared SYSTEM(cmd) under implicit integer*4 (s) + non-zero exit status
!    (defeats %xmm0-zeroing or 0-hardcoding proxies).
! 2. Pre-fork stdout flush ordering before SYSTEM spawns a subshell.
! 3. CHARACTER shapes: assumed-length dummy (fstring_view), substring
!    (substr_proxy), concatenation (std::string), COMMON block
!    (common_ref<fstring<16>>), and string literal (const char*).
! 4. Subroutine form CALL SYSTEM(cmd) in a separate unit.
      subroutine test_undecl()
      implicit integer*4 (s)
      character*24 cmd
      integer r0, r7
      cmd = 'echo undecl_ok   '
      write(6, '(a)') 'pre_undecl'
      r0 = system(cmd)
      r7 = system('sh -c "exit 7"')
      if (r0 .ne. 0 .or. r7 .eq. 0) stop 1
      write(6, '(a,1x,i0,1x,i0)') 'undecl', r0, r7
      end

      subroutine test_view(s)
      implicit none
      character*(*) s
      integer*4 system
      integer rv
      rv = system(s)
      if (rv .ne. 0) stop 2
      write(6, '(a,1x,i0)') 'view', rv
      end

      subroutine test_common()
      implicit none
      integer*4 system
      character*16 ccom
      common /syscom/ ccom
      integer rc
      ccom = 'echo common_ok  '
      rc = system(ccom)
      if (rc .ne. 0) stop 3
      write(6, '(a,1x,i0)') 'common', rc
      end

      subroutine test_call_form()
      implicit none
      call system('echo call_sub_ok')
      end

      program gap_intrinsics_extra_variant
      implicit none
      integer*4 system
      character*20 base
      integer r_cat, r_sub
      call test_undecl()
      call test_view('echo view_arg')
      call test_common()
      base = 'echo substr_ignore'
      r_sub = system(base(1:11))
      r_cat = system(trim(base(1:11)) // '_cat')
      call test_call_form()
      if (r_sub .ne. 0 .or. r_cat .ne. 0) stop 4
      write(6, '(a,1x,i0,1x,i0)') 'done', r_sub, r_cat
      end
