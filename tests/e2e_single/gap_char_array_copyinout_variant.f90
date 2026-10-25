! ------------------------------------------------------------------------
! gap_char_array_copyinout_variant — an ALLOCATABLE DEFERRED-length CHARACTER
! array ACTUAL passed to a character(*) assumed-shape dummy that WRITES.
!
! 判别轴 = 「怎么写过去」这一条。同一个失败形态
! (实参 `character(:), allocatable :: c(:)` → 哑元 `character(*) :: x(:)`)
! 有两个互相独立的假设, 而它们只有"写穿哑元再读实参"才能被分开:
!
!   H1 表示不同: 实参是 owned-string 数组 (每个元素一个 std::string),
!      哑元的 ABI 是"打包字符 buffer + 运行期元素宽度"。直接转发的话,
!      被调用方按字节跨步写进 string 的头部 —— 实测是 SIGSEGV/堆损坏,
!      读回来的值也是垃圾。⇒ 必须走 copy-in 临时量 (F2018 15.5.5.2)。
!   H2 即使有了临时量, copy-out 也必须跑在 CALL **之后**。若与 copy-in
!      一起排在被调用之前, 实参收到的是它自己的旧字符, 被调用方写的一切
!      被丢弃 —— 实测读回 'aabbcc'。
!
! 两条假设各自造成的错误值不同 (垃圾 vs 原值), 所以本用例的断言把两者都钉住:
! ①x(2) 整元素写; ②x(3)(1:1) 写一个字符——只有宽度用对、且只回写被
! 调用方改过的那些字符时, c(3) 才会是 'Qc' 而不是 'Qc' 之外的形态。
! 末尾的 INTENT(IN) 调用钉住对照臂: 只读哑元不该产生任何回写。
! ------------------------------------------------------------------------
module gap_caio_m
  implicit none
contains
  subroutine poke(x)
    character(*), intent(inout) :: x(:)
    x(2) = 'ZZ'
    x(3)(1:1) = 'Q'
  end subroutine poke

  subroutine look(x)
    character(*), intent(in) :: x(:)
    if (x(1) /= 'aa') stop 10
    if (x(2) /= 'ZZ') stop 11
    if (x(3) /= 'Qc') stop 12
  end subroutine look
end module gap_caio_m

program gap_char_array_copyinout_variant
  use gap_caio_m
  implicit none
  character(:), allocatable :: c(:)
  allocate(character(2) :: c(3))
  c = ['aa', 'bb', 'cc']

  call poke(c)

  if (c(1) /= 'aa') stop 1
  if (c(2) /= 'ZZ') stop 2
  if (c(3) /= 'Qc') stop 3
  if (len(c) /= 2)  stop 4
  if (size(c) /= 3) stop 5

  call look(c)
  print *, 'PASS'
end program gap_char_array_copyinout_variant
