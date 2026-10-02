program p
  implicit none
  integer, parameter :: sp = kind(1.e0)
  integer, parameter :: dp = kind(1.d0)
  real(sp), parameter :: stsml = real(radix(0._sp), sp)**ceiling( &
      (minexponent(0._sp) - 1) * 0.5_sp)
  real(sp), parameter :: stbig = real(radix(0._sp), sp)**floor( &
      (maxexponent(0._sp) - digits(0._sp) + 1) * 0.5_sp)
  real(sp), parameter :: sssml = real(radix(0._sp), sp)**( - floor( &
      (minexponent(0._sp) - digits(0._sp)) * 0.5_sp))
  real(sp), parameter :: ssbig = real(radix(0._sp), sp)**( - ceiling( &
      (maxexponent(0._sp) + digits(0._sp) - 1) * 0.5_sp))
  real(dp), parameter :: dtsml = real(radix(0._dp), dp)**ceiling( &
      (minexponent(0._dp) - 1) * 0.5_dp)
  real(dp), parameter :: dtbig = real(radix(0._dp), dp)**floor( &
      (maxexponent(0._dp) - digits(0._dp) + 1) * 0.5_dp)
  real(dp), parameter :: dssml = real(radix(0._dp), dp)**( - floor( &
      (minexponent(0._dp) - digits(0._dp)) * 0.5_dp))
  real(dp), parameter :: dsbig = real(radix(0._dp), dp)**( - ceiling( &
      (maxexponent(0._dp) + digits(0._dp) - 1) * 0.5_dp))
  print '(A,ES24.17)', 'stsml ', stsml
  print '(A,ES24.17)', 'stbig ', stbig
  print '(A,ES24.17)', 'sssml ', sssml
  print '(A,ES24.17)', 'ssbig ', ssbig
  print '(A,ES24.17)', 'dtsml ', dtsml
  print '(A,ES24.17)', 'dtbig ', dtbig
  print '(A,ES24.17)', 'dssml ', dssml
  print '(A,ES24.17)', 'dsbig ', dsbig
end program
