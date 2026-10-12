! gap_const_dummy_component_actual.f90
!
! 症状(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran):
!   一个 INTENT(IN) 哑元在生成的 C++ 里被还原成 **按值 const 拷贝**:
!       const t p = *static_cast<t*>(_p_p);          // 派生类型
!       const f2c::scalar_ptr<t> p = ...;            // 指针哑元
!   而把**它内部的可分配组件的地址**作为实参转发给另一个过程时, lowering
!   发出的仍然是对这个 const 对象取地址:
!       F2C_ABI_PROC(show)(&p.ival, ...);            // 或 &p->ival
!   g++ 报(与语料 baseline 逐字同形):
!       error: invalid conversion from 'const void*' to 'void*' [-fpermissive]
!
! 来源: benchmark/016-json-fortran/json-fortran/
!   src/json_value_module.F90:6505  call integer_to_string(p%int_value,int_fmt,tmp)
!   src/json_value_module.F90:6515  call real_to_string(p%dbl_value,...)
!   src/json_value_module.F90:6518  call real_to_string(p%dbl_value,...)
!   src/json_value_module.F90:6600+ call integer_to_string(me%int_value,...)
!   json_value_print / json_value_to_string 的哑元是
!       type(json_value),pointer,intent(in) :: p
!   其组件带 allocatable 属性(json_value_module.F90:125/126/129:
!       real(RK),allocatable :: dbl_value / logical(LK),allocatable :: log_value
!       integer(IK),allocatable :: int_value)
!   生成物里这些组件是描述符 f2c::scalar_ptr<json_value 的成员类型>, 且
!   上述 6 处调用点(4215/4223/4226/6689/6705 行)是 baseline 里 14 条
!   `const void*` 中 json_value_module.cpp 的**全部**。
!
! 根因(语义权威): 哑元的类型与属性。按照值的**声明**类型, 该哑元是
!   *不*可定义的("A dummy argument is definable unless it is INTENT(IN)…",
!   F2018 8.5.10 / 15.5.2.4), 所以 `const` 只应挡住**这个哑元本身**的写入。
!   但"取某个对象的地址并交给一个按引用传参的过程"对 Fortran 而言是合法
!   的实参关联 —— 形参是不是可定义由**被调过程**自己的声明决定, 与调用方
!   这个实参所在的对象是不是 const 无关。alforce 的 const 别名按值传播,
!   把"哑元不可定义"错当成了"哑元及其组件的地址不可取"。
!
!   判别轴 = 实参是**该 const 哑元的可分配/指针组件的地址**。
!   * 普通标量哑元转发(`call inner(n)`, n 是 INTENT(IN) 标量)不命中 ——
!     lowering 走 f2c_arg 适配器, 已由 gap_intent_in_call_arg 覆盖。
!   * 数组元素 / 整数组实参(`a(2)`, `a`)不命中 —— 同样走 f2c_arg。
!   * 只有"取组件的地址"这条路径不经过适配器, 直接把 `&p.ival` 写了出去。
!
! 生产周期: sweep round 9(build_jsonfortran baseline, 59 stem 全 C++ 混合构建,
!   HEAD 21a39401)
!   失败: BUILD_FAIL — 6 TU FAILED / 143 error
!     src/json_value_module.cpp  14 条(本案例)
!     src/json_string_utilities.cpp 2 条 + src/json_file_module.cpp 2 条
!       (const 引用哑元的**子串**实参取址, 见 gap_const_dummy_substring_actual)
!   归因: 【不是】reconvert 回归 —— 每一条报错都指向"从未声明"或
!   "const 传染"的局部名字, 与任何 stem 的转换结果变化无关; 也【不是】
!   跨编译器浮点噪声(这是编译期失败, 与 benchmark 容差无关)。
!
! Fortran: PASS(4 配置编译运行, 自检 PASS)
! alforce: BUILD_FAIL(const void* -> void* 于 &p.ival / &t.ival)
      MODULE GAP_CONST_DUMMY_COMPONENT_M
      IMPLICIT NONE
      TYPE :: HOLDER
         INTEGER, ALLOCATABLE :: IVAL
      END TYPE HOLDER
      CONTAINS
      SUBROUTINE SHOW(IVAL, OUT)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: IVAL
      CHARACTER(LEN=*), INTENT(OUT) :: OUT
      WRITE(OUT, '(I0)') IVAL
      END SUBROUTINE SHOW

      SUBROUTINE VIA_POINTER(P, OUT)
      IMPLICIT NONE
      TYPE(HOLDER), POINTER, INTENT(IN) :: P
      CHARACTER(LEN=*), INTENT(OUT) :: OUT
      CALL SHOW(P%IVAL, OUT)
      END SUBROUTINE VIA_POINTER

      SUBROUTINE VIA_VALUE(T, OUT)
      IMPLICIT NONE
      TYPE(HOLDER), INTENT(IN) :: T
      CHARACTER(LEN=*), INTENT(OUT) :: OUT
      CALL SHOW(T%IVAL, OUT)
      END SUBROUTINE VIA_VALUE
      END MODULE GAP_CONST_DUMMY_COMPONENT_M

      PROGRAM GAP_CONST_DUMMY_COMPONENT
      USE GAP_CONST_DUMMY_COMPONENT_M
      IMPLICIT NONE
      TYPE(HOLDER), TARGET :: T
      TYPE(HOLDER), POINTER :: Q
      CHARACTER(LEN=32) :: S
      INTEGER :: OK
      OK = 0
      ALLOCATE(T%IVAL)
      T%IVAL = 42
      Q => T
      CALL VIA_POINTER(Q, S)
      IF (TRIM(S) == '42') OK = OK + 1
      CALL VIA_VALUE(T, S)
      IF (TRIM(S) == '42') OK = OK + 1
      IF (OK == 2) THEN
         WRITE(*, '(A)') 'PASS: allocated component forwarded to a by-ref dummy'
      ELSE
         WRITE(*, '(A)') 'FAIL'
      END IF
      END PROGRAM GAP_CONST_DUMMY_COMPONENT
