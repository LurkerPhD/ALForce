! gap_internal_io_variable_format — 内部 I/O 的 FORMAT 操作数是一个**字符表达式**
! (F2018 R1209/R1211: ``format`` 是 ``default-char-expr``, 不只是一个字面量或一个
! 名字) 时, 整条语句在**格式表达式内部那个 ')'** 处被截断.
!
! 语料(016-json-fortran, src/json_string_utilities.F90:143, string_to_integer):
!     ndigits = 2*len_trim(str)
!     write(digits,'(I0)') ndigits
!     read(str,'(I'//trim(digits)//')',iostat=ierr) ival   !string to integer
!     status_ok = (ierr==0)
! 生成的 C++(build_jsonfortran/cpp_candidates/src/json_string_utilities.cpp:52):
!     f2c::sscanf(str, digits_);      // 格式表达式退化成裸名字, 输入项 ival 没了
! 后果: ival 从未被写, ierr 从未被写 → status_ok 恒为 .true., 返回未初始化的
! ival —— jf_test_01 打印出 "major": 382773536.
!
! 根因(语义权威 = 语句本身, 不是参数计数): ``read(str,(unit,fmt,spec-list),items)``
! 的 FMT 位是**一个 char-expr**. 现在的说明符循环只认**单个 STRING_LIT token**
!   src/parser/parser.py  _parse_read_write_specifiers:  ``io.fmt = self.advance().value``
! 于是 ``'(I'`` 被当成整个格式, 紧跟的 ``//trim(digits)//')'`` 被当成**后续说明符**
! 逐个吃掉(``trim``/``digits`` 反复覆盖 io.fmt), 而循环的终止判据
! ``while not self.match(DELIMITER, ")")`` 撞上 ``trim(...)`` 的那个 ')' 就退出,
! ``expect(")")`` 把它消费掉 —— 说明符表在此**提前结束**: 其后的 ``,iostat=ierr``
! 和整个输入项表 ``ival`` 再也没被解析(``_parse_io_list`` 从残留的 ``//`` 起
! 解析失败 → 空表). PRINT 的同位格式已有这个处理
! (``_parse_print_stmt`` 用 ``parse_expression`` 存成 ``io.fmt_expr``), READ/WRITE
! 没有.
!
! 判别轴 = **格式操作数的形态**:
!   * 字面量     ``write(s,'(I5)') n``             → 已生成正确调用(对照, 必须继续工作)
!   * 单个变量名 ``write(s,fmt=ifmt) n``           → 已生成正确调用(对照, 必须继续工作)
!   * **字符表达式** ``write(s,'(I'//trim(d)//')') n`` → 语句被截断(坏路径)
!   把同一个格式文本先算进一个变量再交给同一个语句, 就能过 —— 差别只在"解析
!   那一处 token 的方式", 不在运行时.
!
! 本 fixture 让每个输入项先被"下毒"(读写之前置一个不可能的值): 项表一旦丢失,
! 断言必失败.
!
! Fortran: 4 个配置编译+运行, 打印 PASS
! alforce: FAIL (截断形态: 格式表达式丢失 + 输入项丢失 + IOSTAT 丢失)

module gap_iio_vfmt_m
  implicit none
contains

  ! 语料同形: 字段宽度由运行时算出的字符表达式给出
  subroutine str_to_int(str, ival, iostat_ok)
    character(len=*),intent(in)  :: str
    integer,intent(out)          :: ival
    logical,intent(out)          :: iostat_ok
    character(len=8) :: digits
    integer          :: ndigits, ierr
    ndigits = len_trim(str)          ! 字段宽度 = 串长
    digits = ''
    write(digits,'(I0)') ndigits     ! digits == '2'
    ival = -99
    ierr = -9
    ! FMT 是字符表达式: '(I' // trim(digits) // ')'  == '(I2)'
    read(str, '(I'//trim(digits)//')', iostat=ierr) ival
    iostat_ok = (ierr == 0)
  end subroutine str_to_int

end module gap_iio_vfmt_m

program gap_internal_io_variable_format
  use gap_iio_vfmt_m
  implicit none
  character(len=16) :: s
  character(len=8)  :: digits, ifmt
  integer           :: n, a, b, ios, nbad
  logical           :: ok

  nbad = 0
  ifmt = '(I5)'
  digits = ''
  n = 7
  write(digits,'(I0)') n           ! digits == '7'
  if (trim(digits) /= '7') nbad = nbad + 1

  ! ── (1) 内部 WRITE ────────────────────────────────────────────────
  ! 1a 对照: 字面量格式
  s = ''
  write(s,'(I5)') 42
  if (s(1:5) /= '   42') nbad = nbad + 1

  ! 1b 对照: 单个变量名作格式
  s = ''
  write(s, fmt=ifmt) 42
  if (s(1:5) /= '   42') nbad = nbad + 1

  ! 1c 坏路径: 字符表达式作格式 —— '(I' // trim(digits) // ')' == '(I7)'
  s = 'xx'
  write(s, '(I'//trim(digits)//')') 42
  if (s(1:7) /= '     42') nbad = nbad + 1

  ! ── (2) 内部 READ ────────────────────────────────────────────────
  ! 2a 对照: 字面量格式
  s = '  123'
  n = -99
  read(s,'(I5)') n
  if (n /= 123) nbad = nbad + 1

  ! 2b 对照: 单个变量名作格式
  s = '  123'
  n = -99
  read(s, fmt=ifmt) n
  if (n /= 123) nbad = nbad + 1

  ! 2c 坏路径: 字符表达式作格式 + IOSTAT=(项表与 IOSTAT 一起丢时才暴露)
  s = '      7'
  n = -99
  ios = -9
  read(s, '(I'//trim(digits)//')', iostat=ios) n
  if (n /= 7) nbad = nbad + 1
  if (ios /= 0) nbad = nbad + 1

  ! ── (3) 多项目表: 字符表达式格式 + 两个输入项 ────────────────────
  s = '      1      2'
  a = -99
  b = -99
  ios = -9
  read(s, '(2I'//trim(digits)//')', iostat=ios) a, b
  if (a /= 1) nbad = nbad + 1
  if (b /= 2) nbad = nbad + 1
  if (ios /= 0) nbad = nbad + 1

  ! ── (4) 语料同形 ──────────────────────────────────────────────────
  call str_to_int('42', n, ok)
  if (.not. ok) nbad = nbad + 1
  if (n /= 42) nbad = nbad + 1

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_internal_io_variable_format
