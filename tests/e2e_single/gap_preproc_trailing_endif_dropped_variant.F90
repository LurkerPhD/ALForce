! gap_preproc_trailing_endif_dropped_variant.F90
!
! 判别变体 (discriminating variant) for gap_preproc_trailing_endif_dropped.
!
! 基案例只要求"文件末尾的 `#endif` 别丢"。把丢掉的指令补回来有两条看似都能过基案例的
! 代理修法, 本变体让它们**生成错误的 .cpp**:
!
!   代理 A(最省事的一种): EOF 时再调一次 `Parser._flush_directives`。
!     该函数把缓冲的指令插到单元体 **头部** (`body[0:0]`), 而头部已经放着配对的
!     `#ifndef` —— 于是指令流变成 `#else` `#endif` `#ifndef`, `#else` 没有 `#if`,
!     生成的 .cpp **编译不过**。
!
!   代理 B: 只把"最后一行是 `#endif`"补回去 (单条、文本配对)。
!     本变体末尾缓冲里是 **两条** (`#else` + `#endif`), 只补最后一条会丢掉 `#else`;
!     而 `#else` 决定了单元体落在哪一支 —— 丢掉它, 单元体被编进 `#else` 的**空分支**,
!     程序编译通过却**不打印任何东西**, 与 gfortran 的输出 DIFF。
!
! 判别轴 = 尾部指令必须落在**单元体末尾** (与先导的 `#ifndef` 合围, 把单元体包在
! `#ifndef` 的**活动**支里), 而不是头部、也不是只补一条。
!
! Fortran:   通过 (gfortran -cpp: INTEGRATED_TESTS 未定义 -> `#ifndef` 支有效,
!            `#else` 支为空, 打印自检值, exit 0)
! alforce:   通过 (两条尾部指令按序落到单元体末尾, 单元体在活动支内)

#ifndef INTEGRATED_TESTS
program gap_preproc_trailing_endif_dropped_variant
  implicit none
  write(*,'(A)') 'gap_preproc_trailing_endif_dropped_variant: PASS'
end program gap_preproc_trailing_endif_dropped_variant
#else
#endif
