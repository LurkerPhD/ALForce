! CODEGEN_CHECK
! **同名** PROGRAM 放在一起时, kind 必须取自该单元自己的声明。
!
! 语料事实: LAPACK 在 TESTING/EIG/ 下放四个同名程序 ——
! {d,s,c,z}chkdmd.f90 都是 `PROGRAM DMD_TEST`, 各自声明 WP
! (s/c = real32, d/z = real64)。作用域若按**名字**索引, 同名单元就互相覆盖 ——
! dchkdmd 的 REAL(KIND=WP) 会拿到兄弟单元的 real32。单元作用域现按 (file, unit)
! 作键(unit_scope_key), 本检查即钉住这条不回归。
!
! 后果是**堆越界写**: DLATM1 按 DOUBLE PRECISION 往 4 字节分配里写 8 字节。
! valgrind 实测 "Invalid write of size 8 at dlatm1_ -> dlatmr_ -> MAIN__",
! 地址 "0 bytes after a block of size 40 alloc'd at f2c::arr<float,1>::resize(int)"。
! 损坏在之后任意一次 free() 才暴露 —— 表现为 dtrevc3_ 里的
! free(): invalid pointer, 即 ddmd/zdmd 两个 ctest 用例(×2 变体)失败。
!
! 为什么两个源文件必须分开: 合并进一个文件就不是同名单元了, 判别力消失。
! 判别只能靠宽度, 所以单元名与变量名都必须相同 —— 两份都叫 PROGRAM DMD_TEST、
! 都声明 DA, 只有 WP 相反。
!
! 只放**两份、期望宽度相反**的单元(d = real64, s = real32), 而不是语料的四份:
! 四份里 d/z 同为 real64, 于是"d 被污染成 r4"之后 z 仍然提供 f2c_r8, 混合核对
! 的 HAS 断言照旧成立 —— **实测注入 d 时断言没有变红**。两份相反宽度才能让
! 任何一侧被污染都恰好抹掉一条断言。
!
! 断言只用 HAS 不用 NOT, 因为混合文本里两张表都存在(各自来自一份输出),
! 无法表达"这份里没有"。判别力由"相反宽度"保证, 不是由 NOT 保证。
! 断言钉在**当前**发射形状 `f2c::array<f2c_r8, 1, f2c::abi> da = {};` 上:
! ALLOCATABLE 体局部数组走原生描述符镜像(rank 与 f2c::abi 插在 `>` 前),
! 故旧的 `> da(` 相邻关系已死。宽度是该形状里唯一的判别轴。
! CHECK: HAS f2c::array<f2c_r8, 1, f2c::alloc> da = {};
! CHECK: HAS f2c::array<f2c_r4, 1, f2c::alloc> da = {};
      PROGRAM DMD_TEST
      use iso_fortran_env, only: real64
      IMPLICIT NONE
      integer, parameter :: WP = real64
      REAL(KIND=WP), ALLOCATABLE, DIMENSION(:) :: DA
      ALLOCATE(DA(2))
      DA(1) = 1.0_WP
      WRITE(6,*) DA(1)
      END
