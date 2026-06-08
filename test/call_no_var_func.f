      program main
        integer a
        pointer(p, a)
        common/marc/p
        call s
        print *,a
      end

      subroutine s
        integer sa,sb
        save sa
        pointer(p, sb)
        common/marc/p
        sa = 4H1234

        p = loc(sa)
      end

!       调用不传参的函数后，fable不会生成对应的set_ptr
!       问题对应代码:
!        pread.cpp调用函数MARCMD_PREAD();
!        函数会调用到parc/source/lists_pre.f文件中的 
!            call marcfalloc(ndim_ielids_pre*nielids_pre,4,1,pielids_pre,
!      &                      'pielids_pre         ',mem_none,ierror)
!        在调用结束后没有进行ielids_pre.set_ptr(pielids_pre);