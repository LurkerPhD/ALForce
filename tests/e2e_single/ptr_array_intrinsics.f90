! 数组内建必须接受 POINTER 数组, 不只是 f2c::arr。
!
! Round-26 audit, O2 (红)。POINTER 数组降级成 f2c::ptr_array<T>
! (src/runtime/f2c_ptr_array.h), 它是像 f2c::arr 一样的运行期数组类 —— 而
! common.h 已经把它列在 f2c_has_data_ptr 认得的"暴露 data() 的视图"里。
! 但 array_intrinsics_v2.h 的数组内建只为 arr<T,N> 长过重载, 于是:
!
!     integer, pointer :: a(:)
!     integer, target  :: t(3) = [10, 20, 30]
!     a => t
!     s = sum(a)
!
! 发出看着对的 `f2c::sum(a)`, 然后编译失败:
!     error: no matching function for call to 'sum(f2c::ptr_array<int>&)'
!     candidate: template<class T, int N> T f2c::sum(const arr<T, N>&)
!
! 所以转换器是对的、运行期不完整 —— 与 round-25 F2 同形:
! "权威多了一个 case, 某个消费方没跟上"。
!
! 语料零覆盖(MYSTRAN 与 NASTRAN-95 都没有一个 POINTER), 所以建程序与 gfortran 对拍。
      PROGRAM GAPPTRINTR
      INTEGER, POINTER :: A(:)
      INTEGER, TARGET :: T(3)
      INTEGER S, M, N
      T(1) = 10
      T(2) = 20
      T(3) = 30
      A => T
      S = SUM(A)
      M = MAXVAL(A)
      N = SIZE(A)
      PRINT '(A,I0,1X,A,I0,1X,A,I0)', 'sum=', S, 'max=', M, 'size=', N
      END
