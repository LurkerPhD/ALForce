subroutine u( g, c )
  use MC, only: czero=>zzero
  implicit none
  complex(8) :: g, c
  if( g == czero ) c = czero
end subroutine
