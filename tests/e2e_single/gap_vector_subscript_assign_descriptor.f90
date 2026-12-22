! gap_vector_subscript_assign_descriptor.f90 — 来源: 035-dftbplus/src/dftbp/dftbplus/initprogram.F90:2893-2900
! 生产周期: baseline  失败: BUILD_FAIL
! 根因: src/alforce/runtime/array_v2.h:5392 vector_subscript_proxy::operator=
!       对 RHS 调用 v.capacity()，但 f2c::fortran_array<double, 2> 仅提供 size()
!       （同文件已有 _vs_elem_count(v) 辅助函数但未在 operator= 中使用）。
! Fortran:   通过 (4 配置编译并运行，stderr 为空)
! alforce:   失败 (BUILD_FAIL: fortran_array<double, 2> has no member named 'capacity')
program gap_vector_subscript_assign_descriptor
   implicit none
   integer, parameter :: dp = kind(1.0d0)
   type :: t_geom
      real(dp), allocatable :: coord0(:, :)
      integer, allocatable :: ind_moved(:)
   end type t_geom

   type(t_geom) :: geom
   real(dp), allocatable :: tmp3(:, :)
   integer :: i, j

   allocate(geom%coord0(3, 4))
   allocate(geom%ind_moved(2))
   geom%ind_moved = [4, 2]

   do j = 1, 4
      do i = 1, 3
         geom%coord0(i, j) = real(j * 10 + i, dp)
      end do
   end do

   allocate(tmp3(3, size(geom%ind_moved)))
   tmp3 = geom%coord0(:, geom%ind_moved)
   tmp3 = tmp3 + 100.0_dp
   geom%coord0(:, geom%ind_moved) = tmp3
   deallocate(tmp3)

   do j = 1, 4
      write(*, '(A,I1,A,3F7.1)') 'col', j, ':', geom%coord0(:, j)
   end do

   if (abs(geom%coord0(1, 1) - 11.0_dp) > 1.0e-12_dp .or. &
       abs(geom%coord0(3, 1) - 13.0_dp) > 1.0e-12_dp) stop 1
   if (abs(geom%coord0(1, 2) - 121.0_dp) > 1.0e-12_dp .or. &
       abs(geom%coord0(2, 2) - 122.0_dp) > 1.0e-12_dp .or. &
       abs(geom%coord0(3, 2) - 123.0_dp) > 1.0e-12_dp) stop 2
   if (abs(geom%coord0(1, 3) - 31.0_dp) > 1.0e-12_dp .or. &
       abs(geom%coord0(3, 3) - 33.0_dp) > 1.0e-12_dp) stop 3
   if (abs(geom%coord0(1, 4) - 141.0_dp) > 1.0e-12_dp .or. &
       abs(geom%coord0(2, 4) - 142.0_dp) > 1.0e-12_dp .or. &
       abs(geom%coord0(3, 4) - 143.0_dp) > 1.0e-12_dp) stop 4

   write(*, '(A)') 'PASS'
end program gap_vector_subscript_assign_descriptor
