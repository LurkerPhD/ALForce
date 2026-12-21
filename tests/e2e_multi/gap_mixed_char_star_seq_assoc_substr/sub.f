C Minimal callee distilled from nceplibs-w3emc/src/mkfldsep.f
      subroutine fill_sep(s, iopt, lenin, val)
      implicit none
      character*(*), intent(out) :: s
      integer, intent(in) :: iopt, lenin, val
      character(len=4), parameter :: clb = '####'

      if (iopt .eq. 1) then
         s(1:4) = clb
         s(5:7) = '018'
         write(s(8:13), fmt='(I6.6)') val
         s(14:17) = clb
         s(18:18) = char(10)
      else
         s(1:lenin) = ' '
      endif

      return
      end
