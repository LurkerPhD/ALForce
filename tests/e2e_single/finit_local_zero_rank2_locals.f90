! finit_local_zero_rank2_locals.f90  —  迁移自
! tests/unit/test_local_array_init_policy.py 的两条**编译**判据 (2026-10-11)。
!
! 发射形态(带填充的 arr 构造函数)由
! tests/codegen_check/finit_local_zero_init_form.f90 钉住:
!
!   f2c::array<f2c_r8, 2> a2({3, 4}, f2c_r8{});          ! rank>=2 数值
!   f2c::array<f2c::fstring<4>, 2> names({3, 2}, ...);   ! rank>=2 CHARACTER
!
! 这里钉的是那些形态**真的编得过、跑得对** —— "填充构造函数对数值元素类型
! 存在、对 CHARACTER 不存在"是一眼看去对、构建才失败的形态(NASTRAN 的
! bulk-data 声明正是撞上它), 而 codegen_check 只比对文本、不建 C++。
!
! 四个配置都要确定: 转换侧只在 gfortran 配置收到 --finit-local-zero
! (alforce_pipeline_cmd 镜像参考构建的同一 flag), ifort 配置两侧都不带它。
! 所以夹具**先给每个元素赋值再读** —— 读未初始化内存会让参考侧(带
! -finit-local-zero / -zero)与转换侧输出不同, 那是夹具的不确定, 不是缺陷。
program finit_rank2_locals
  implicit none
  real*8 :: a(3, 4)
  character*4 :: names(3, 2)
  integer :: i, j
  do j = 1, 4
    do i = 1, 3
      a(i, j) = 0.0d0
    end do
  end do
  do j = 1, 2
    do i = 1, 3
      names(i, j) = 'ab'
    end do
  end do
  a(2, 3) = 2.5d0
  write(*, '(A,F6.2)') 'a23=', a(2, 3)
  write(*, '(A,F6.2)') 'sum=', sum(a)
  write(*, '(A,A)') 'name=', names(2, 2)
end program finit_rank2_locals
