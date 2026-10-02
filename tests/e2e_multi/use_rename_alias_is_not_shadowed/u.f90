subroutine u( f, g, c, s, r )
   use MC, only: wp=>dp, zero=>dzero, one=>done, two=>dtwo, &
                 czero=>zzero, safmin=>dsafmin, safmax=>dsafmax
   implicit none
   complex(wp) :: f, g, c, s, r
   if( g == czero ) then
      c = one
      s = zero
   end if
   r = f + two
   if( abs( f ) < safmin .or. abs( g ) > safmax ) c = s
end subroutine u
