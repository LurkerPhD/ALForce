! gap_optional_host_dummy_in_contains
!
! 来源: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
!   subroutine json_string_info(json,p,ilen,max_str_len,found)
!     integer(IK),intent(out),optional :: max_str_len
!     logical(LK),intent(out),optional :: found
!     ...
!     call json_get_array(json,p,get_string_lengths)   ! get_string_lengths 是
!     ...                                              ! json_string_info 的
!   contains                                           ! CONTAINS 内部过程
!     subroutine get_string_lengths(json,element,i,count)
!       ...
!       if (get_max_len) max_str_len = len(p%str_value)
!       ...
!       call json_throw_exception(json,'...',found,0)
!     end subroutine get_string_lengths
!
! 失败模式(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran round 14):
!   CONTAINS 子过程里对**宿主 OPTIONAL 哑元**的裸引用没有被还原, 于是编译不过:
!
!     auto get_string_lengths = [&](void* _p_json, ...) {
!         ...
!         if (len(element->str_value) > max_str_len) {     // 'max_str_len' 未声明
!             max_str_len = len(element->str_value);
!         }
!         ...
!     };
!                  error: 'max_str_len' was not declared in this scope;
!                         did you mean '_p_max_str_len'?
!                  error: 'found' was not declared in this scope;
!                         did you mean 'round'?
!
!   生产原文逐字相同(build_jsonfortran/f2c_log/baseline.log 的
!   cpp_candidates/src/json_value_module.cpp:639/658/668)。
!
! 归因: 【潜伏缺陷逐层解除遮蔽】, 不是回归。
!   round 7(edd_log/edd_20261012_161040_baseline.log)在 `is not captured`
!   这一名下**已经**记载过同一个宿主过程: "get_string_lengths ... 引用宿主
!   locals initialized/get_ilen/ilen/get_max_len/max_str_len/found ⇒ 44 条"。
!   那时 lambda 的捕获被整批清空(capture=""), 报的是 `is not captured`;
!   此后宿主符号的还原逐步补齐(局部量、普通哑元在宿主作用域里都有了具名对象,
!   被 `[&]` 捕获), 而**使用被就地内联、没有具名对象的 OPTIONAL 哑元**还漏着
!   一环 —— 每次都内联成 `present_(_p_x)` / `(*static_cast<T*>(_p_x))`,
!   于是 lambda 里没有可捕获的对象, 裸名直接落进子过程体。同一条缺陷换了个
!   错法又露出来; round 13→14 之间没有任何已 PASS stem 由好变坏。
!
! 根因(语义权威): 宿主过程的一个符号, 其**在 CONTAINS 子过程里的宿主关联
!   引用**(F2018 19.5.4)应当解析到宿主作用域里的那个对象。宿主作用域的
!   权威是**宿主单元的符号表**, 而不是"哪些名字恰好被发成了具名局部对象"。
!   本案例里 OPTIONAL 哑元 `total`/`found` 的使用在宿主内被就地内联
!   (`present_(_p_total)` / `(*static_cast<f2c_l4*>(_p_found))`), 于是既没有
!   声明的具名对象、也没有 CHARACTER 的 `fstring_view` 构造, 子过程里的裸引用
!   就落空了。它们仍是宿主作用域里的符号, 子过程的引用必须还原成它们
!   (与局部量/普通哑元同样处理) —— 判据取自符号表, 不取自"是否已发出具名对象"。
!
! 判别轴(本案例所钉的最小轴, 已实测):
!   被 CONTAINS 子过程裸引用的宿主符号, 是一个**没有具名对象的 OPTIONAL 哑元**。
!   宿主作用域里符号的具名对象来自两类构造 —— 声明的还原(普通哑元/局部量:
!   `f2c_i4 n = ...` / `f2c_i4 acc = {0};`)与 CHARACTER 哑元的 `fstring_view`
!   构造 —— 二者都会被 `[&]` 捕获。**非 CHARACTER 且 OPTIONAL 的哑元两类都不落**:
!   它的每次使用在宿主体内就地内联(`present_(_p_total)`), 于是子过程里没有可
!   捕获的对象, 裸名直接落进 lambda 体。两条臂分别取生产里真实存在的两种类型:
!     * total —— INTEGER, INTENT(OUT), OPTIONAL (↔ max_str_len);
!     * found —— LOGICAL, INTENT(OUT), OPTIONAL (↔ found)。
!   对照臂(同一 lambda 内全部编得过): 普通哑元 `n`/`values`、局部量
!   `i`/`acc`/`want_*` 都有具名对象, 由 `[&]` 捕获。
!   ⚠️ 本案例**不**主张"所有 OPTIONAL 都缺具名对象": 若某个 OPTIONAL 哑元被
!   宿主中的**显式整名引用**(无论是宿主自身语句, 还是该哑元被作为实参转发 ——
!   后者会为它建具名对象), 还原就会发生, 该处也随之可编译。判别最终看
!   **生成文本里有没有那个具名对象**, 不看哑元是否带 OPTIONAL(同族的生产实例
!   `json_check_all_for_duplicate_keys` 的 OPTIONAL `name`/`path` 即因宿主显式
!   整名引用而有了具名对象 `f2c::fortran_char name;`, 故只报 1 条相关错误,
!   比 `json_string_info` 的 `max_str_len`/`found` 少)。
!
! Fortran:  PASS (gfortran 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— 'total' / 'found' was not declared in this scope)

module gap_optional_host_dummy_in_contains_m
  implicit none

contains

  subroutine tally(values, n, total, found)
    integer, intent(in)  :: n
    integer, intent(in)  :: values(n)
    ! 宿主 OPTIONAL 哑元 —— 缺陷轴。它们的使用在宿主体内被就地内联
    ! (`present_(_p_total)`), 没有具名对象; 但仍是宿主作用域里的符号,
    ! 子过程必须能引用到。
    integer, intent(out), optional :: total
    logical, intent(out), optional :: found

    integer :: i
    integer :: acc
    logical :: want_total
    logical :: want_found

    want_total = present(total)
    want_found = present(found)
    acc = 0
    do i = 1, n
      acc = acc + values(i)
    end do

    call emit()

  contains

    ! 内部过程体内对宿主 OPTIONAL 哑元的裸引用 —— 触发点。
    subroutine emit()
      if (want_total) total = acc
      if (want_found) found = (acc == 10)
    end subroutine emit

  end subroutine tally

end module gap_optional_host_dummy_in_contains_m


program gap_optional_host_dummy_in_contains

  use gap_optional_host_dummy_in_contains_m
  implicit none

  integer :: v(4)
  integer :: s, ok
  logical :: f

  v = [1, 2, 3, 4]
  s = -1
  f = .false.

  call tally(v, 4, s, f)

  ok = 0
  if (s == 10) ok = ok + 1
  if (f)       ok = ok + 1

  if (ok == 2) then
    write (*, '(A,I0,A,L1,A,I0,A)') &
        'gap_optional_host_dummy_in_contains: PASS s=', s, ' found=', f, &
        ' (', ok, '/2)'
  else
    write (*, '(A,I0,A)') &
        'gap_optional_host_dummy_in_contains: FAIL (', ok, '/2)'
    stop 1
  end if

end program gap_optional_host_dummy_in_contains
