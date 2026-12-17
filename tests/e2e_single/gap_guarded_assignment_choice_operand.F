! Exercise macro-expansion SourceChoice values occupying statement-level
! expression fields directly (Assignment.value, DoLoop.end, IfStmt.condition,
! and SelectCase.expression).

#ifdef USE_ALT
#define MY_VAL 20
#define MY_COND .true.
#else
#define MY_VAL 10
#define MY_COND .false.
#endif

      program main
      implicit none
      integer n, i, s, r
      n = MY_VAL
      s = 0
      do i = 1, MY_VAL
        s = s + i
      end do
      r = 0
      if (MY_COND) then
        r = 100
      else
        r = 1
      end if
      select case (MY_VAL)
      case (10)
        r = r + 10
      case default
        r = r + 20
      end select
      write(*, *) n, s, r
      end
