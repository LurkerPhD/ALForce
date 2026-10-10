subroutine u( c )
  use MC, only: zzero
  implicit none
  complex(8) :: c
  complex(8), parameter :: zzero = (9.0d0, 9.0d0)
  c = zzero
end subroutine
