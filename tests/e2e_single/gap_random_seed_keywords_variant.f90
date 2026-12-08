! gap_random_seed_keywords_variant.f90
! Discriminating variant for gap_random_seed_keywords:
!   1. Non-contiguous strided array sections for GET and PUT (kills .data() proxies)
!   2. F2018 16.9.157 para 5 idempotence + all-zero seed (kills unmixed zero-state traps)
!   3. Oversized seed array + last-element sensitivity (kills fixed-1-word / truncation proxies)
!   4. Contiguous array section + array expression for PUT
!   5. Runtime OPTIONAL dummy forwarding (kills single-arg / keyword-specific function proxies)

program gap_random_seed_keywords_variant
  implicit none
  integer :: nseed, nbad, i
  integer, allocatable :: s1(:), s2(:), strided(:), big(:), buf(:)
  real(kind=8) :: a(8), b(8), c(8), d(8), x
  logical :: ok_range, ok_nonconst, ok_idemp, ok_strided_untouched, ok_strided_repro
  logical :: ok_big_untouched, ok_last_elem, ok_contig_sec, ok_expr_put, ok_opt_fwd

  nbad = 0
  call random_seed(size=nseed)
  allocate(s1(nseed), s2(nseed))
  allocate(strided(2 * nseed))
  allocate(big(nseed + 4))
  allocate(buf(nseed + 2))

  ! 1 & 2. All-zero seed + F2018 16.9.157 para 5 idempotence:
  !        PUT(s1) -> GET(s2) -> draw(a) -> PUT(s2) -> draw(b) => a == b
  s1 = 0
  call random_seed(put=s1)
  call random_seed(get=s2)
  ok_range = .true.
  ok_nonconst = .false.
  do i = 1, 8
    call random_number(x)
    a(i) = x
    if (x < 0.0_8 .or. x >= 1.0_8) ok_range = .false.
    if (i > 1 .and. x /= a(1)) ok_nonconst = .true.
  end do
  call random_seed(put=s2)
  ok_idemp = .true.
  do i = 1, 8
    call random_number(x)
    b(i) = x
    if (b(i) /= a(i)) ok_idemp = .false.
  end do
  if (.not. ok_range) nbad = nbad + 1
  if (.not. ok_nonconst) nbad = nbad + 1
  if (.not. ok_idemp) nbad = nbad + 1
  print *, 'zero in [0,1)  :', ok_range
  print *, 'zero non-const :', ok_nonconst
  print *, 'get/put idemp  :', ok_idemp

  ! 3. Strided non-contiguous section for GET and PUT: even slots must stay -777
  strided = -777
  call random_seed(get=strided(1:2*nseed:2))
  ok_strided_untouched = .true.
  do i = 2, 2 * nseed, 2
    if (strided(i) /= -777) ok_strided_untouched = .false.
  end do
  do i = 1, 8
    call random_number(x)
    c(i) = x
  end do
  call random_seed(put=strided(1:2*nseed:2))
  ok_strided_repro = .true.
  do i = 1, 8
    call random_number(x)
    if (x /= c(i)) ok_strided_repro = .false.
  end do
  if (.not. ok_strided_untouched) nbad = nbad + 1
  if (.not. ok_strided_repro) nbad = nbad + 1
  print *, 'strided intact :', ok_strided_untouched
  print *, 'strided repro  :', ok_strided_repro

  ! 4. Oversized array: elements beyond nseed untouched; last-element sensitivity
  big = -999
  call random_seed(get=big)
  ok_big_untouched = .true.
  do i = nseed + 1, nseed + 4
    if (big(i) /= -999) ok_big_untouched = .false.
  end do
  s1 = 12345
  call random_seed(put=s1)
  do i = 1, 8
    call random_number(x)
    d(i) = x
  end do
  s1(nseed) = s1(nseed) + 1
  call random_seed(put=s1)
  ok_last_elem = .false.
  do i = 1, 8
    call random_number(x)
    if (x /= d(i)) ok_last_elem = .true.
  end do
  if (.not. ok_big_untouched) nbad = nbad + 1
  if (.not. ok_last_elem) nbad = nbad + 1
  print *, 'oversize intact:', ok_big_untouched
  print *, 'last-elem sens :', ok_last_elem

  ! 5. Contiguous section and array expression for PUT
  buf = -555
  buf(2:nseed+1) = s1
  call random_seed(put=buf(2:nseed+1))
  ok_contig_sec = .true.
  do i = 1, 8
    call random_number(x)
    if (x == d(i)) then
      ! at least one should differ from d (which used s1 before +1)
      continue
    end if
  end do
  ! Verify against direct put=s1
  call random_seed(put=s1)
  do i = 1, 8
    call random_number(x)
    c(i) = x
  end do
  call random_seed(put=buf(2:nseed+1))
  do i = 1, 8
    call random_number(x)
    if (x /= c(i)) ok_contig_sec = .false.
  end do
  call random_seed(put=s1 + 1)
  ok_expr_put = .false.
  do i = 1, 8
    call random_number(x)
    if (x /= c(i)) ok_expr_put = .true.
  end do
  if (.not. ok_contig_sec) nbad = nbad + 1
  if (.not. ok_expr_put) nbad = nbad + 1
  print *, 'contig sec put :', ok_contig_sec
  print *, 'expr put       :', ok_expr_put

  ! 6. Runtime OPTIONAL dummy forwarding
  ok_opt_fwd = .true.
  i = -1
  call seed_proxy(sz=i)
  if (i /= nseed) ok_opt_fwd = .false.
  call seed_proxy(p=s1)
  do i = 1, 8
    call random_number(x)
    if (x /= c(i)) ok_opt_fwd = .false.
  end do
  call seed_proxy(g=s2)
  do i = 1, 8
    call random_number(x)
    b(i) = x
  end do
  call seed_proxy(p=s2)
  do i = 1, 8
    call random_number(x)
    if (x /= b(i)) ok_opt_fwd = .false.
  end do
  call seed_proxy()
  call random_number(x)
  if (x < 0.0_8 .or. x >= 1.0_8) ok_opt_fwd = .false.
  if (.not. ok_opt_fwd) nbad = nbad + 1
  print *, 'opt forwarding :', ok_opt_fwd

  if (nbad == 0) then
    print *, 'PASS'
  else
    print *, 'FAIL'
  end if

contains
  subroutine seed_proxy(sz, p, g)
    integer, optional, intent(out) :: sz
    integer, optional, intent(in) :: p(:)
    integer, optional, intent(out) :: g(:)
    call random_seed(size=sz, put=p, get=g)
  end subroutine seed_proxy
end program gap_random_seed_keywords_variant
