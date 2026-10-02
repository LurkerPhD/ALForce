module MC
   integer, parameter :: sp = kind(1.0e0)
   integer, parameter :: dp = kind(1.0d0)
   real(sp),    parameter :: rzero = 0.0_sp
   real(dp),    parameter :: dzero = 0.0_dp
   real(dp),    parameter :: done  = 1.0_dp
   real(dp),    parameter :: dtwo  = 2.0_dp
   complex(sp), parameter :: czero = (0.0_sp, 0.0_sp)
   complex(dp), parameter :: zzero = (0.0_dp, 0.0_dp)
   real(dp),    parameter :: dsafmin = 2.2250738585072014e-308_dp
   real(dp),    parameter :: dsafmax = 8.988465674311579e+307_dp
end module MC
