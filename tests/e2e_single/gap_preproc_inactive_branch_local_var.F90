! gap_preproc_inactive_branch_local_var.F90
!   来源: benchmark/016-json-fortran/json-fortran/test/jf_test_11.F90
!         (两处, 同一根因, 不同作用域层级)
!           (a) 过程体内 `# ifdef USE_UCS4` 块里的
!               `type(json_file) :: clone` (第 35-37 行), 与其使用
!               `clone` (第 47-167 行块内);
!           (b) 模块层 `#ifdef USE_UCS4` 里的
!               `character(len=*),parameter :: unicode_file = ...` (第 18-20 行),
!               与其使用 (第 47-167 行块内)。
!
! 生产周期: 016-json-fortran 全量 reconvert (reconcile.ensure_current),
!           当前循环 stem test/jf_test_53.F90, 失败: F2C_FAIL -> HIR gate
!
! 失败现象 (当前 HEAD, 单独转换 jf_test_11 即复现):
!     error[H007]: unit 'TEST_11' references variable 'clone' which resolves
!                  to no symbol in the scoped symbol table
!     error[H007]: unit 'TEST_11' references variable 'unicode_file' ...
!     error[H008]: unit 'TEST_11' contains an untyped expression
!                  (HirMemberAccess)
!     error[H008]: unit 'TEST_11' contains an untyped expression
!                  (HirVariable)
!
! 根因: 预处理器的一个 **非活动** 分支 (#ifdef <未定义宏>) 里的语句, alforce
!       仍然把它们转换进所在单元的程序体, 但该分支里的**声明**没有进入单元的
!       作用域符号表。于是分支内每一次对那个名字的引用都查不到符号 (H007),
!       进而该表达式拿不到类型 (H008), HIR gate 判该单元不完整 -> 不产出
!       .cpp -> 整个文件 F2C_FAIL。
!
!       注意本案例与 gap_preproc_inactive_branch_procedure 的**粒度不同**:
!       后者是"非活动分支里的**过程**被转换", 已被 99393d17 修掉;
!       本案例是"非活动分支里的**语句**(声明+使用)被转换", 且宿主单元
!       (过程/模块) 本身是活动的 —— 当前 HEAD 下依旧失败。
!
! 判别轴: 声明与它的引用必须都落在**非活动**分支里, 且宿主单元是活动代码。
!       - 把 #ifdef 换成一个已定义的宏 (活动分支) -> 转换成功;
!       - 删掉那对预处理指令 (声明与使用都留在活动代码里) -> 转换成功;
!       - 只把声明挪出分支、使用留在分支内 -> 转换成功。
!       三条对照见文件末尾注释。
!
! Fortran:   通过 (4 个配置编译并运行, 打印
!            "gap_preproc_inactive_branch_local_var: ok")
! alforce:   失败 (error[H007] + error[H008], 不产出 .cpp)
!
! 期望修复方向 (仅供参考, 由 alforce-tdd 定夺): 非活动分支里的语句不应被转换
!       (与预处理语义一致, 同 gap_preproc_inactive_branch_procedure 的判据),
!       而不是放宽 H007/H008 去掩盖症状。
module gap_preproc_inactive_branch_local_var_mod
  implicit none
  private
  public :: run_test

  type :: file_handle
     integer :: unit = 0
  end type file_handle

  ! (b) 模块层非活动声明: 只在 USE_UCS4 变体里存在的模块参数。
  !     gfortran 整块丢掉; alforce 转换块内 **使用** 处却在别处。
#ifdef USE_UCS4
  character(len=*), parameter :: unicode_file = 'hello-world-ucs4.json'
#endif

contains

  subroutine run_test(n)
    integer, intent(out) :: n

    type(file_handle) :: fh

    n = 0

    ! 活动路径: 用模块层声明的类型。这部分与缺陷无关, 只为让案例可运行。
    fh%unit = 7
    n = fh%unit

    ! ── (a) 过程体内的非活动声明 + 非活动使用 ───────────────────────
    ! ucs4/real128 的正当用法就是这样: 只有在那个 build 变体里才编译的代码。
    ! gfortran 整块丢掉; alforce 却转换块内语句, 而块内声明的 `clone`
    ! 没有进入单元作用域 -> H007 (clone) + H008 (HirMemberAccess/HirVariable)。
#ifdef USE_UCS4
    type(file_handle) :: clone
    clone%unit = 5
    n = n + clone%unit
#endif

    ! ── (b) 模块层声明的非活动使用 (声明见模块头部) ─────────────────
    ! 对应 jf_test_11 的模块参数 unicode_file: 声明在模块层非活动块内,
    ! 使用在同一非活动块内 -> H007 (unicode_file) + H008 (HirVariable)。
#ifdef USE_UCS4
    n = n + len(unicode_file)
#endif

    ! 自检输出 (Fortran 参考与 C++ 版必须逐字符相同)
    if (n /= 7) then
       write(*, '(A,I0)') &
          'gap_preproc_inactive_branch_local_var: FAILED n=', n
       stop 1
    end if
    write(*, '(A)') 'gap_preproc_inactive_branch_local_var: ok'

  end subroutine run_test

end module gap_preproc_inactive_branch_local_var_mod

program gap_preproc_inactive_branch_local_var
  use gap_preproc_inactive_branch_local_var_mod, only: run_test
  implicit none

  integer :: n

  call run_test(n)
  if (n /= 7) stop 1

end program gap_preproc_inactive_branch_local_var

! ── 判别对照 (提取时逐条实测, 均在 016 真实转换命令下) ─────────────
! (1) 原文 (非活动 #ifdef USE_UCS4 分支)      -> FAIL: H007+H008, 无 .cpp
! (2) 把 #ifdef USE_UCS4 改成 #if 1 (活动)    -> PASS: Generated 1 file, 0 error
! (3) 删掉那两对预处理指令 (声明与使用都在
!     活动代码里)                              -> PASS: Generated 1 file, 0 error
! (4) 只把声明挪到活动代码、使用留在分支内    -> PASS
! ⇒ 失败当且仅当 **声明** 落在非活动分支内。
