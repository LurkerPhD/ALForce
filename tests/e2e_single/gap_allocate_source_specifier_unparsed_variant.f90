! gap_allocate_source_specifier_unparsed_variant.f90
!   判别性变体:让"按关键字名字取舍"或"只看分配对象本身"的代理修法当场失败。
!
! 七条判别轴,每一条都让一种显然的代理做法给出错误结果 —— 值域上失败或编译
! 失败,而不是"看起来差不多":
!
!   * 分配对象【就叫 source】(`allocate(source, source=b)`),且它在同一条语句
!     之前刚被 deallocate 过。
!     代理 ①「ALLOCATE 项以 `source` 开头就当 alloc-opt」:这条语句被读成两个
!     选项、一个分配对象都不剩,source 停在未分配状态,自检里
!     `size(source)` 报 0 而不是 n。
!     代理 ②「先按名字收下,再在 lowering 里跳过名为 source 的项」:同一后果,
!     并且把真正叫 source 的变量从本次分配里删掉。
!
!   * 分配对象是【成员链】`holder%data`,同时带 SOURCE=。代理 ③「把扁平名
!     base%member 当标识符登记」会造出 `f2c_r4 holder%data = {0};` 这种写不出来
!     的名字(原案例 site 1 的形状)。
!
!   * 数组 SOURCE= 配【没有写 bounds】的目标:`allocate(c, source=b)`。
!     代理 ④「SOURCE= 只做拷贝、形状仍取语句自己写的 bounds」——c 没有任何
!     bounds,bounds 路径 resize 不出维度:要么保持 size 0(自检报 size 不对),
!     要么按 1 个元素分配,`c(2)` 越界。
!
!   * 标量 SOURCE= 配【写了 extent】的目标:`allocate(e(1:n), source=2.0)`。
!     代理 ⑤「SOURCE= 一律拿去 reshape」——把标量 2.0 当形状,e 要么编译不过
!     (标量没有形状),要么被按 1 个元素分配,`size(e)` 报 1 而不是 n。
!
!   * SOURCE= 的操作数是【段】(section)`b(2:n)`。代理 ⑥「只给整数组名接形状」
!     会在段视图上找不到形状访问器而编译失败 —— 段是合法 source-expr,它的
!     形状同样是运行期属性。
!
!   * SOURCE= 里用到的名字【与同项目的一个过程同名】(`bsrc` 既是本程序的局部
!     数组,又是文件里的一个外部子程序)。代理 ⑦「名字只出现在 SOURCE= 里就
!     当它是过程、不声明」会生成 `f2c::resize_like(dsrc, bsrc)` 却没有任何
!     bsrc 声明 —— 只用分配对象与 shape 收集变量引用的修法看不到这里。
!
! 语义(F2018 9.7.1.2):带 SOURCE= 的分配,分配对象取 source-expr 的形状并以
!   其值初始化;source-expr 是标量时不决定形状(形状来自 allocation 自己的
!   allocate-shape-spec-list);分配对象可以已经分配过(以 source-expr 为准重新
!   分配),也可以刚被释放。
!
! Fortran:   通过(gfortran 编译 + 运行,打印 SELF-CHECK PASS)
! alforce:   修复前 —— CPP_BUILD_FAIL(关键字被当成名字:
!             `f2c_r4 source = {0};` / `f2c_r4 holder%data = {0};`)

module gasv_mod
  implicit none

  type :: holder_t
     real, allocatable :: data(:)
  end type holder_t

contains

  subroutine clone_arrays(n, out, ok)
    integer, intent(in)  :: n
    real,    intent(out) :: out
    logical, intent(out) :: ok
    real,    allocatable :: source(:), b(:), c(:), e(:)
    type(holder_t) :: holder, sec

    ok = .false.

    allocate(b(n))
    b = 2.5

    ! 分配对象的名字就是关键字本身;先释放,再带着同名 SOURCE= 重新分配。
    allocate(source(n))
    source = 1.5
    deallocate(source)
    allocate(source, source=b)

    ! 分配对象是成员链,同时带 SOURCE=。
    allocate(holder%data, source=b)

    ! 数组 SOURCE=,目标没有写 bounds —— 形状只能来自 source-expr。
    allocate(c, source=b)

    ! 标量 SOURCE=,目标写了 extent —— 形状来自 extent,值来自标量。
    allocate(e(1:n), source=2.0)

    ! SOURCE= 的操作数是一段:b(2:n) 有 n-1 个元素。
    allocate(sec%data, source=b(2:n))

    ok = (size(source) == n) .and. (size(c) == n) .and. (size(e) == n) &
         .and. (size(sec%data) == n - 1)
    if (.not. ok) return

    out = source(2) + holder%data(3) + c(1) + e(n) + sec%data(n - 1)
  end subroutine clone_arrays

end module gasv_mod

program gap_allocate_source_specifier_unparsed_variant
  use gasv_mod
  implicit none

  type(holder_t) :: which
  logical :: ok
  real    :: val
  real    :: bsrc(3)
  real, allocatable :: dsrc(:)
  integer :: nfail

  nfail = 0
  call clone_arrays(3, val, ok)

  ! source(2)=2.5, holder%data(3)=2.5, c(1)=2.5, e(n)=2.0, sec%data(2)=2.5 → 12.0
  if (.not. ok) then
     print *, 'FAIL: size(source)/size(c)/size(e)/size(sec%data) wrong'
     nfail = nfail + 1
  else if (abs(val - 12.0) > 1.0e-6) then
     print *, 'FAIL: val =', val
     nfail = nfail + 1
  end if

  ! `bsrc` 同时是一个外部子程序名:它出现在 SOURCE= 里,就必须被当成变量。
  bsrc = [2.0, 3.0, 4.0]
  allocate(dsrc, source=bsrc)
  if (size(dsrc) /= 3) then
     print *, 'FAIL: size(dsrc) =', size(dsrc)
     nfail = nfail + 1
  else if (abs(dsrc(3) - 4.0) > 1.0e-6) then
     print *, 'FAIL: dsrc(3) =', dsrc(3)
     nfail = nfail + 1
  end if

  if (nfail == 0) then
     print *, 'SELF-CHECK PASS'
  else
     print *, 'SELF-CHECK FAIL:', nfail
  end if
end program gap_allocate_source_specifier_unparsed_variant

! 与程序里的局部数组 `bsrc` 同名 —— 名字出现在 SOURCE= 里仍然是变量引用。
subroutine bsrc
end subroutine bsrc
