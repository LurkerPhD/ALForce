! 用**显式 kind 字面量**, 不写 kind(1.e0)/kind(1.d0): i8 配置带 --int8 --real8,
! 在那里两者**都等于 8**, 于是 SISNAN/DISNAN 不可区分, ifort 正确地判
! "Ambiguous generic interface"(gfortran 只是宽松放过)。写死 4/8 后本用例
! 才在四个配置下都成立, 而被测性质 (wp=>sp / wp=>dp 各取自己声明) 不受影响。
module KIND_CONSTANTS
   integer, parameter :: sp = 4
   integer, parameter :: dp = 8
end module KIND_CONSTANTS

module XISNAN
   interface LA_ISNAN
      module procedure SISNAN
      module procedure DISNAN
   end interface
contains
   logical function SISNAN( x )
   use KIND_CONSTANTS, only: wp=>sp
   real(wp) :: x
   SISNAN = SLAISNAN(x,x)
   contains
      logical function SLAISNAN( x, y )
      use KIND_CONSTANTS, only: wp=>sp
      real(wp) :: x, y
      SLAISNAN = ( x.ne.y )
      end function SLAISNAN
   end function SISNAN

   logical function DISNAN( x )
   use KIND_CONSTANTS, only: wp=>dp
   real(wp) :: x
   DISNAN = DLAISNAN(x,x)
   contains
      logical function DLAISNAN( x, y )
      use KIND_CONSTANTS, only: wp=>dp
      real(wp) :: x, y
      DLAISNAN = ( x.ne.y )
      end function DLAISNAN
   end function DISNAN
end module XISNAN

PROGRAM P
  use XISNAN
  real :: r
  double precision :: d, nan_d, z0
  logical :: got_s, got_d, got_nan, got_zero
  r = 1.0
  d = 1.0d0
  z0 = 0.0d0
  nan_d = 0.0d0
  nan_d = nan_d / z0              ! NaN
  got_s    = LA_ISNAN( r )
  got_d    = LA_ISNAN( d )
  got_nan  = LA_ISNAN( nan_d )
  got_zero = LA_ISNAN( z0 )
  WRITE(*,'(A,L2)') ' SISNAN(1.0)   = ', got_s
  WRITE(*,'(A,L2)') ' DISNAN(1.0d0) = ', got_d
  WRITE(*,'(A,L2)') ' DISNAN(NaN)   = ', got_nan
  WRITE(*,'(A,L2)') ' DISNAN(0.0d0) = ', got_zero
END PROGRAM P
