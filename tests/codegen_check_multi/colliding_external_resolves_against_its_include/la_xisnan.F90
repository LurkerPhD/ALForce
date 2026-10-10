! CODEGEN_CHECK
! The module that supplies the OTHER SISNAN.  Dropping this file makes the
! collision disappear and the caller resolve correctly, which is what
! isolates the defect to the collision rather than to EXTERNAL itself.
module LA_XISNAN
   interface LA_ISNAN
   module procedure SISNAN
   end interface
contains
   logical function SISNAN( x )
   use LA_CONSTANTS, only: wp=>sp
   real(wp) :: x
   sisnan = SLAISNAN(x,x)
   contains
   logical function SLAISNAN( x, y )
   use LA_CONSTANTS, only: wp=>sp
   real(wp) :: x, y
   SLAISNAN = ( x.ne.y )
   end function SLAISNAN
   end function SISNAN
end module LA_XISNAN
