! gap_internal_write_variable_format_variant — 判别变体: 修复必须覆盖**所有**
! 接受 FORMAT 操作数的语句形态, 而不是把缺口的那个实例补上。
!
! 与 gap_internal_write_variable_format 同一根因(runtime 的重载集按形状不全:
! 假定长度 CHARACTER 哑元绑定成非 owning 的 `f2c::fstring_view`, 它没有到
! `const char*` 的隐式转换, 而 `sprintf`/`sscanf`/`write`/`read` 的格式形参
! 只认 `const char*`), 但判别轴不同 —— 这里把同一个 FORMAT 操作数放进
! **三种不同的语句形态**, 并且都置于主子程序内部(都在同一个过程的 JIT 里):
!
!   * 写形态 A: 整目标内部 WRITE      `write(str, fmt=int_fmt) ival`
!                → `f2c::sprintf(str, int_fmt)`
!   * 写形态 B: 子串目标内部 WRITE    `write(str(1:5), fmt=int_fmt) ival`
!                → `f2c::sprintf(str, 1, 5, int_fmt)`
!   * 读形态 C: 内部 READ             `read(buf, fmt=int_fmt) ival`
!                → `f2c::sscanf(buf, int_fmt)`
!
! 为什么需要这个变体(它专门让"显然的代理修法"失败):
!   * 代理修法① "在 lowering 里把哑元物化成 NUL 结尾的副本" —— 只改 emitter
!     里那一个发射点(`_emit_internal_write`)就能让原 fixture 通过, 但 B 形态
!     走的是另一条发射点(range 形态, `_emit_internal_write` 的 lo/hi 分支),
!     C 形态走的是 `_emit_internal_read`; 一处特判过不了另外两处。
!   * 代理修法② "只给 sprintf 补一个 fstring_view 重载" —— A 过了, B 与 C 仍
!     编不过(它们是另外两个重载: 带 range 的 sprintf, 与 sscanf)。
!   * 正解是**重载集**本身按形状补齐(write.h 的 sprintf 两种 + io.h 的 sscanf),
!     即"改那个集合", 而不是"改被报出来的那个函数"。
!
! 另外这里让格式串经过的是 `character(len=10) :: ifmt` 再传入 `len=*` 哑元,
! 即实参值是 `'(I5)      '` —— Fortran 取形状操作数的 VALUE(声明长度就是格式
! 文本, 尾部空格由格式处理器忽略), 不是对同一块缓冲做 NUL 扫描; 三种形态里
! 也各含整数/实数两种数据。
!
! Fortran: 4 个配置编译+运行, 打印 PASS
! alforce: 修复前三种形态全部 BUILD_FAIL

module gap_vfmt_variant_m
  implicit none
contains

  ! 形态 A: 整目标内部 WRITE
  subroutine integer_to_string(ival, int_fmt, str)
    integer,intent(in)           :: ival
    character(len=*),intent(in)  :: int_fmt
    character(len=*),intent(out) :: str
    integer                      :: istat
    write(str, fmt=int_fmt, iostat=istat) ival
    if (istat /= 0) str = repeat('*', len(str))
  end subroutine integer_to_string

  ! 形态 A(实数): 同一形状, 另一种数据
  subroutine real_to_string(rval, real_fmt, str)
    real,intent(in)              :: rval
    character(len=*),intent(in)  :: real_fmt
    character(len=*),intent(out) :: str
    integer                      :: istat
    write(str, fmt=real_fmt, iostat=istat) rval
    if (istat /= 0) str = repeat('*', len(str))
  end subroutine real_to_string

  ! 形态 B: 子串目标内部 WRITE(只覆盖 str(1:5), 其余不动)
  subroutine integer_into_field(ival, int_fmt, str)
    integer,intent(in)              :: ival
    character(len=*),intent(in)     :: int_fmt
    character(len=*),intent(inout)  :: str
    write(str(1:5), fmt=int_fmt) ival
  end subroutine integer_into_field

  ! 形态 C: 内部 READ
  subroutine parse_field(buf, int_fmt, ival)
    character(len=*),intent(in)  :: buf
    character(len=*),intent(in)  :: int_fmt
    integer,intent(out)          :: ival
    read(buf, fmt=int_fmt) ival
  end subroutine parse_field

end module gap_vfmt_variant_m

program gap_internal_write_variable_format_variant
  use gap_vfmt_variant_m
  implicit none
  character(len=20) :: s
  character(len=10) :: ifmt     ! '(I5)      ' —— 声明长度即格式文本
  character(len=10) :: rfmt
  integer           :: nbad, iv

  nbad = 0
  ifmt = '(I5)'
  rfmt = '(F6.1)'

  ! 形态 A(整数)
  call integer_to_string(42, ifmt, s)
  if (s(1:5) /= '   42') nbad = nbad + 1

  ! 形态 A(实数): 格式串实参是字面量, 形参仍是 fstring_view
  call real_to_string(1.5, rfmt, s)
  if (s(1:6) /= '   1.5') nbad = nbad + 1

  ! 形态 B: 只有 1:5 被写, 6:12 必须原样保留
  s = 'XXXXXXXXXXXX'
  call integer_into_field(-7, ifmt, s)
  if (s(1:5) /= '   -7') nbad = nbad + 1
  if (s(6:12) /= 'XXXXXXX') nbad = nbad + 1

  ! 形态 C: 格式串来自字面量 / 来自哑元
  call parse_field('  123', '(I5)', iv)
  if (iv /= 123) nbad = nbad + 1
  call parse_field('  123', ifmt, iv)
  if (iv /= 123) nbad = nbad + 1

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_internal_write_variable_format_variant
