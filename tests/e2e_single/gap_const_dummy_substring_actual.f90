! gap_const_dummy_substring_actual.f90
!
! 症状(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran):
!   假定长度 CHARACTER(*) 的 INTENT(IN) 哑元在生成的 C++ 里是
!       f2c::fstring_view path(static_cast<char*>(_p_path), _f2c_len_path_safe);
!   取它的**子串**作实参转发时, lowering 发的是代理的 data():
!       F2C_ABI_PROC(isfirst)(path({1, 1}).data(), _f2c_len_path_safe);
!   substr_proxy 只能从非 const 左值构造, 于是 path 被绑成 const, 选中的是
!       const char* data() const;      // fstring_view / substr_proxy 都是 const 重载
!   结果是 `const void*` 传进被调的 `void*` 形参(Fortran 按引用传参):
!       error: invalid conversion from 'const void*' to 'void*' [-fpermissive]
!
! 来源: benchmark/016-json-fortran/json-fortran/
!   src/json_value_module.F90  json_get_by_path_rfc6901 / json_get_by_path_default
!   的哑元 `character(kind=CK,len=*),intent(in) :: path`, 反复调用
!       call ucs4_comp_default(path(i:i), '/', ...)      (首字符判断)
!       call ucs4_comp_default(path(istart:istart), '"', ...)
!   生成物里全部是 `path({i, i}).data()`:
!     json_value_module.cpp:4886, 5025, 5026, 5057, 5058, 5363, 5233, 8694
!   json_string_utilities.cpp:298 的两条(cstr/str 的子串)同形, 合计
!   baseline 里 18 条 `const void*` 中除 gap_const_dummy_component_actual
!   之外的**全部**。
!
! 根因(语义权威): 哑元的类型与属性。Fortran 的**子串**是一个表达式
!   (F2018 6.4.1 / 8.5.8: 子串不是可定义变量), 它的"地址"只被允许作为
!   按引用传参的实参, 与父对象是不是 INTENT(IN) 无关 —— 形参可否被定义
!   由**被调过程**的声明决定(F2018 15.5.2.4), 调用方这里没有"写"的意图。
!   alforce 的 const 别名把 fstring_view 连带传染成 const, 使子串代理
!   失去非 const 的 data(), 语义上把"实参是子串表达式"降级成了"实参是
!   一个不可写对象"。
!
!   判别轴 = 实参是**const 引用哑元的子串**(`path(i:j)` 这类字符区间)。
!   * 整值转发(`call inner(path)`)不命中 —— 走 f2c_arg 适配器。
!   * 数组元素(`a(2)`)、整数组(`a`)不命中 —— 同样走 f2c_arg。
!   * 普通可变哑元的子串不命中 —— 只有 const 化之后 data() 才只剩 const 版。
!
! 生产周期: sweep round 9(build_jsonfortran baseline, 59 stem 全 C++ 混合构建,
!   HEAD 21a39401)
!   失败: BUILD_FAIL — 6 TU FAILED / 143 error
!     src/json_string_utilities.cpp:298 两条(本案例)
!     src/json_value_module.cpp 8 处 + src/json_file_module.cpp 2 条同形
!   归因: 【不是】reconvert 回归 —— 报错指向 const 传染, 与任何 stem 的
!   转换结果变化无关; 也【不是】跨编译器浮点噪声(编译期失败)。
!
! Fortran: PASS(4 配置编译运行, 自检 PASS)
! alforce: BUILD_FAIL(const void* -> void* 于 path({1,1}).data())
      MODULE GAP_CONST_DUMMY_SUBSTRING_M
      IMPLICIT NONE
      CONTAINS
      LOGICAL FUNCTION IS_FIRST(C)
      IMPLICIT NONE
      CHARACTER(LEN=*), INTENT(IN) :: C
      IS_FIRST = (C == '/')
      END FUNCTION IS_FIRST

      SUBROUTINE SCAN_PATH(PATH, OUT)
      IMPLICIT NONE
      CHARACTER(LEN=*), INTENT(IN) :: PATH
      CHARACTER(LEN=*), INTENT(OUT) :: OUT
      IF (IS_FIRST(PATH(1:1))) THEN
         OUT = 'leading'
      ELSE
         OUT = 'plain'
      END IF
      END SUBROUTINE SCAN_PATH
      END MODULE GAP_CONST_DUMMY_SUBSTRING_M

      PROGRAM GAP_CONST_DUMMY_SUBSTRING
      USE GAP_CONST_DUMMY_SUBSTRING_M
      IMPLICIT NONE
      CHARACTER(LEN=16) :: S
      INTEGER :: OK
      OK = 0
      CALL SCAN_PATH('/abc', S)
      IF (TRIM(S) == 'leading') OK = OK + 1
      CALL SCAN_PATH('abc', S)
      IF (TRIM(S) == 'plain') OK = OK + 1
      IF (OK == 2) THEN
         WRITE(*, '(A)') 'PASS: substring of a by-ref dummy forwarded'
      ELSE
         WRITE(*, '(A)') 'FAIL'
      END IF
      END PROGRAM GAP_CONST_DUMMY_SUBSTRING
