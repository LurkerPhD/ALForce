# DeepF2C 测试驱动开发计划

> **基线**: 所有非黑名单测试。**黑名单**（`gfortrain`/`convert`/`build`/`diff`）不纳入开发。
> **验证方式**: `python run.py` 全Phase PASS则勾选。**输出特性优先级最高**（PASS依赖输出对比）。

**状态标记**: ⊘ EXCLUDED（黑名单排除） | ⏳ BLOCKED（gfortran黑名单，待ifort验证） | `[ ]` 未通过 | `[x]` 已PASS

---

## 最近更新 (2026-06-10)

### 新增 Runtime 特性
- **`f2c::sprintf(buf, fmt)`** — 内部 WRITE（写入 CHARACTER 变量），链式调用风格：`f2c::sprintf(buf, "(i3)"), num;`
- **`f2c::f2c_string<N>` 空格填充** — 赋值 `operator=` 自动空格填充到容量，内部 `\0` 字节转为空格
- **Fortran 格式字符串反转义** — `generator._fmt_str()` 将 `''` → `'`，消除运行时解析歧义
- **格式化输出 trailing 文字** — `write_builder` 析构函输出最后一个格式说明符之后的文字（如 `)` ）
- **`f2c_string` 格式输出** — 改用 `fwrite(data, 1, capacity, fp)` 输出全部字符（含尾部空格），替代 `fprintf("%s")` 遇 `\0` 截断
- **I/O 格式转换宏适配** — `fortran_format_to_scanf` 中 `I`/`F`/`E`/`D`/`G` 根据 `F2C_INTEGER_IS_I8`/`F2C_REAL_IS_DOUBLE` 输出正确 scanf 格式符（`%lld` / `%lf` 或 `%d` / `%f`）
- **`read_builder` f2c_string 支持** — 格式读取时用 `fread(data, 1, capacity, fp)` 读取精确 N 个字符（含空格），非 `%s` 遇空格截断
- **`F2C_FMT_INTEGER` 平台适配** — Linux LP64 用 `%21ld`，Windows LLP64 用 `%21lld`

### 解析器改进
- **运算符优先级爬升** — `parse_expression` 从平铺式递归改为优先级爬升（Pratt parser），`**` > `* /` > `+ -` > `//` > 比较 > `.NOT.` > `.AND.` > `.OR.` > `.EQV.`，`**` 右结合

### 代码生成改进
- **嵌套 implied-DO 值捕获** — `_ido_expr` 递归传递外层循环变量名，内层 lambda 使用 `[&, j]` 显式值捕获外层变量，消除悬垂引用
- **DIMENSION 隐式类型** — `_emit_declaration` 对无显式类型的 DIMENSION 声明按首字母应用 I-N → INTEGER 规则

### 测试进展
| 测试 | 状态 | 说明 |
|------|------|------|
| write_implied_do_1~5 | ✅ PASS | 嵌套 implied-DO + 数组表达式 |
| open_write_read | ✅ PASS | 文件 I/O 读写（格式 `(i6)`/`(a)`） |
| open_write_read_2 | ✅ PASS | 文件 I/O 读写（List-directed） |
| write_internal_file | ✅ PASS | 内部 WRITE → CHARACTER 变量 |
| write_format_with_colon | ✅ PASS | 冒号格式控制 |
| write_star | ✅ PASS | List-directed WRITE |
| write_star_real_star_4 | ✅ PASS | REAL*4 List-directed |
| write_implied_do_2 | ✅ PASS | 隐含 DO (i,i=2,3) 通过 ido_ref |

---

# Phase 1: 输出特性（最高优先级）

> 测试通过依赖 Fortran vs C++ stdout 对比，输出特性必须最先确保正确。
### 1.1 PRINT 语句

#### PRINT 基本

- [ ] `test/print.f`


### 1.2 WRITE 语句

#### WRITE ADVANCE=

- [ ] `test/write_advance.f`

#### WRITE ERR=

- [ ] `test/write_err.f`

#### WRITE IOSTAT=

- [ ] `test/write_iostat.f`

#### WRITE 格式化

- [x] `test/write_format_with_colon.f`

#### WRITE 列表定向

- [x] `test/write_star.f`
- [x] `test/write_star_real_star_4.f`
- [ ] `test/write_star_real_star_8.f`

#### WRITE 基本

- [ ] `test/write.f`

#### WRITE 格式化

- [ ] `test/write_double.f` (⏳ GFORTRAN)
- [ ] `test/write_fmt_double.f` (⏳ GFORTRAN)

#### WRITE 混合I/O

- [ ] `test/write_read_unformatted.f`

#### WRITE 边缘场景

- [ ] `test/write_cref.f`
- [ ] `test/write_extra_parentheses.f` (⏳ GFORTRAN)
- [ ] `test/write_name.f`
- [ ] `test/write_pow.f`
- [ ] `test/write_stmt_1.f` (⏳ GFORTRAN)


### 1.3 WRITE 隐含DO

#### WRITE 隐含DO

- [x] `test/write_implied_do_1.f`
- [x] `test/write_implied_do_2.f`
- [x] `test/write_implied_do_3.f`
- [x] `test/write_implied_do_4.f`
- [x] `test/write_implied_do_5.f`
- [ ] `test/write_read_end_err_implied_do.f`


### 1.4 内部WRITE

#### 内部WRITE

- [x] `test/write_internal_file.f`
- [ ] `test/write_internal_file_2.f`
- [ ] `test/write_internal_file_3.f`
- [ ] `test/write_internal_file_4.f`


### 1.5 FORMAT 语句

#### FORMAT P/E缩放

- [ ] `test/format_escape.f`
- [ ] `test/format_pe.f` (⏳ GFORTRAN)

#### FORMAT 基本

- [ ] `test/format.f`
- [ ] `test/formats.f`

#### FORMAT 复用

- [ ] `test/format_used_twice.f`

#### FORMAT 字符串空白

- [ ] `test/format_str_blank_str.f`

#### FORMAT 嵌套

- [ ] `test/format_nested.f`

#### FORMAT 引号

- [ ] `test/format_quote_syndrome.f`

#### FORMAT 标签

- [ ] `test/label_format.f`

#### FORMAT 语句

- [ ] `test/format_stmt_1.f`


---

# Phase 2: 输入特性

### 2.1 READ 语句

#### READ END/ERR/IOSTAT

- [ ] `test/read_end.f`
- [ ] `test/read_end_empty.f`
- [ ] `test/read_end_err.f`
- [ ] `test/read_end_err_star_double.f`
- [ ] `test/read_err.f`
- [ ] `test/read_fmt_past_end_of_line.f`
- [ ] `test/read_iostat_end_err_1.f`
- [ ] `test/read_iostat_end_err_2.f`
- [ ] `test/read_iostat_from_file.f`
- [ ] `test/read_iostat_from_string.f`
- [ ] `test/read_rec_iostat.f`
- [ ] `test/read_test_1_iostat.f`

#### READ 列表定向

- [ ] `test/read_star.f`
- [ ] `test/read_star_empty.f`
- [ ] `test/read_star_integer.f` (⊘ DIFF)
- [ ] `test/read_star_print_star.f`

#### READ 基本

- [ ] `test/read_format.f` (⊘ DIFF)
- [ ] `test/read_i.f` (⏳ GFORTRAN)
- [ ] `test/read_test_1.f`
- [ ] `test/read_test_2.f`
- [ ] `test/read_test_3.f`

#### READ 多行

- [ ] `test/read_lines.f` (⊘ DIFF)

#### READ 字符转换

- [ ] `test/read_char_to_integer.f`

#### READ 格式化

- [ ] `test/read_fmt_double.f` (⏳ GFORTRAN)
- [ ] `test/read_fmt_real.f` (⊘ DIFF)
- [ ] `test/read_fmt_slash.f` (⊘ DIFF)
- [ ] `test/read_fmt_string.f` (⊘ DIFF)
- [ ] `test/read_fmt_x.f` (⊘ DIFF)

#### READ 隐含DO

- [ ] `test/read_implied_do_1.f`

#### READ 非格式化

- [ ] `test/read_unformatted_str_arr.f` (⏳ GFORTRAN)


---

# Phase 3: I/O 文件操作

### 3.1 文件操作

#### BACKSPACE

- [ ] `test/backspace.f`

#### FLUSH

- [ ] `test/flush.f`
- [ ] `test/flush_external.f`
- [ ] `test/flush_intrinsic.f`

#### INQUIRE

- [ ] `test/inquire.f`
- [ ] `test/inquire_extended.f`
- [ ] `test/inquire_opened.f`

#### NAMELIST

- [ ] `test/namelist.f`
- [ ] `test/namelist_f90.f90`

#### OPEN ACCESS/RECL

- [ ] `test/open_recl_direct.f` (⏳ GFORTRAN)

#### OPEN ACTION

- [ ] `test/open_action.f`
- [ ] `test/open_position_action.f`

#### OPEN BLANK

- [ ] `test/open_blank.f`

#### OPEN DELIM

- [ ] `test/open_delim.f`

#### OPEN PAD

- [ ] `test/open_pad_iostat.f` (⏳ GFORTRAN)

#### OPEN POSITION

- [ ] `test/open_position.f`

#### OPEN REPLACE

- [ ] `test/open_replace.f`

#### OPEN STATUS

- [ ] `test/open_status.f`

#### OPEN 基本

- [ ] `test/openFile.f`

#### OPEN 读写

- [x] `test/open_write_read.f`
- [x] `test/open_write_read_2.f`

#### OPEN 链式

- [ ] `test/open_chain.f`

#### REWIND

- [ ] `test/rewind.f`

#### STREAM I/O

- [ ] `test/stream_io.f90`

#### 直接访问I/O

- [ ] `test/direct_io1.f`
- [ ] `test/direct_io2.f`

#### 非推进I/O

- [ ] `test/non_advancing_io.f90`

#### 非格式化I/O

- [ ] `test/unformatted_experiments.f`


---

# Phase 4: 程序单元

### 4.1 PROGRAM

#### PROGRAM 边缘

- [ ] `test/comment_out_of_function.f`

#### 隐含PROGRAM

- [ ] `test/implied_program.f`
- [ ] `test/implied_trailing_program.f`


### 4.2 SUBROUTINE

#### CALL SUBROUTINE

- [ ] `test/call_subroutine_stmt_2.f`
- [ ] `test/call_subroutine_stmt_3.f`
- [ ] `test/call_subroutine_stmt_4.f`

#### SUBROUTINE

- [ ] `test/subroutine_1.f`
- [ ] `test/subroutine_2.f`
- [ ] `test/subroutine_3.f`
- [ ] `test/subroutine_4.f`
- [ ] `test/subroutine_5.f`
- [ ] `test/subroutine_6.f`
- [ ] `test/subroutine_7.f`
- [ ] `test/subroutine_8.f`
- [ ] `test/subroutine_9.f`
- [ ] `test/subroutine_write_iunit.f`
- [ ] `test/subroutine_zero.f`

#### SUBROUTINE *

- [ ] `test/sub_star.f`

#### SUBROUTINE 数组参数

- [ ] `test/sub_nums_size_capacity.f`

#### SUBROUTINE+FUNCTION

- [ ] `test/sub_fun_1.f`
- [ ] `test/sub_fun_3.f`


### 4.3 FUNCTION

#### FUNCTION 含I/O

- [ ] `test/function_write.f`

#### FUNCTION 复数返回

- [ ] `test/complex_func.f`

#### FUNCTION 多返回

- [ ] `test/function_two_returns_1.f`
- [ ] `test/function_two_returns_2.f`

#### FUNCTION 字符参数

- [ ] `test/char2function.f` (⏳ GFORTRAN)

#### FUNCTION 字符返回

- [ ] `test/character_func.f` (⏳ GFORTRAN)
- [ ] `test/character_function.f`
- [ ] `test/character_function_2.f`
- [ ] `test/character_function_3.f` (⏳ GFORTRAN)

#### FUNCTION 无参

- [ ] `test/function_no_arg.f` (⏳ GFORTRAN)
- [ ] `test/function_no_arg_with_common_in_expression.f`

#### FUNCTION 条件中

- [ ] `test/func_in_if_cond.f`

#### FUNCTION 类型声明

- [ ] `test/function_data_type_in_body.f`

#### FUNCTION 自调用

- [ ] `test/function_calls_with_its_name_as_arg.f`

#### FUNCTION 返回字符

- [ ] `test/return_char.f`


### 4.4 BLOCK DATA

#### BLOCK DATA

- [ ] `test/blockdata_named.f`
- [ ] `test/blockdata_unnamed.f`


### 4.5 ENTRY

#### ENTRY

- [ ] `test/entry_and_format_label.f`
- [ ] `test/entry_and_stmt.f`
- [ ] `test/entry_data_hollerith_bug.f`
- [ ] `test/entry_fun_1.f` (⏳ GFORTRAN)
- [ ] `test/entry_fun_2.f`
- [ ] `test/entry_fun_3.f`
- [ ] `test/entry_have_goto.f`
- [ ] `test/entry_sub_1.f`
- [ ] `test/entry_sub_2.f`
- [ ] `test/entry_sub_3.f`


### 4.6 EXTERNAL

#### EXTERNAL 实参

- [ ] `test/external_arg_function.f`
- [ ] `test/external_arg_layers.f`
- [ ] `test/external_arg_non_const.f`
- [ ] `test/external_arg_pass_call.f`
- [ ] `test/external_arg_simple.f`
- [ ] `test/external_arg_subroutine.f`

#### 隐含EXTERNAL

- [ ] `test/implied_external_arg_sub.f`
- [ ] `test/implied_external_arg_sub_2.f`


### 4.7 INTRINSIC

#### INTRINSIC

- [ ] `test/using_intrinsics.f`

#### 内建 AINT/ANINT

- [ ] `test/intrinsics_anint.f`

#### 内建 IARGC

- [ ] `test/intrinsics_iargc_getarg.f` (⏳ GFORTRAN)

#### 内建 LOG10

- [ ] `test/intrinsics_dlog10.f`

#### 内建 扩展

- [ ] `test/intrinsics_extra.f` (⏳ GFORTRAN)

#### 内建 遗留

- [ ] `test/intrinsics_legacy.f` (⏳ GFORTRAN)

#### 内建作实参

- [ ] `test/intrinsics_as_actual_arg.f`

#### 内建函数调用

- [ ] `test/intrinsic_func_iand.f`
- [ ] `test/intrinsic_func_ishft.f`
- [ ] `test/intrinsic_func_ishft_2.f`
- [ ] `test/intrinsic_with_data_type.f`


---

# Phase 5: 数据类型与声明

### 5.1 INTEGER

#### INTEGER 基本

- [ ] `test/integer.f`

#### INTEGER 字符串

- [ ] `test/integer_str.f`

#### INTEGER*2

- [ ] `test/integer_star_2_array.f`

#### INTEGER*8

- [ ] `test/addIntSize.f` (⏳ GFORTRAN)

#### INTEGER↔CHARACTER

- [ ] `test/integer_character.f`
- [ ] `test/integer_eq_character.f` (⏳ GFORTRAN)


### 5.2 REAL

#### REAL

- [ ] `test/real_array_example.f`
- [ ] `test/real_array_sum.f`
- [ ] `test/real_hollerith.f` (⏳ GFORTRAN)


### 5.3 DOUBLE PRECISION

#### DFLOAT

- [ ] `test/dfloat.f`

#### DOUBLE PRECISION

- [ ] `test/double_literal.f`
- [ ] `test/dp_example.f`


### 5.4 COMPLEX

#### COMPLEX

- [ ] `test/complex1.f`
- [ ] `test/complex2.f`
- [ ] `test/complex3.f`

#### COMPLEX bug

- [ ] `test/complex_bug.f`

#### COMPLEX 参数

- [ ] `test/complex_arg_demo.f`

#### COMPLEX 基本

- [ ] `test/complex.f`
- [ ] `test/complex_basic.f90`

#### COMPLEX 比较

- [ ] `test/complex_compare_integer.f`

#### COMPLEX 示例

- [ ] `test/complex_example.f`

#### COMPLEX 表达式

- [ ] `test/compex2realdouble.f`
- [ ] `test/compexOP.f`
- [ ] `test/compexREAL.f`

#### COMPLEX 调用

- [ ] `test/complex_called.f`

#### COMPLEX→标量

- [ ] `test/complex_to_scalar.f`


### 5.5 LOGICAL

#### LOGICAL EQV/NEQV

- [ ] `test/logical_eqv_neqv.f90`

#### LOGICAL 优先级

- [ ] `test/neqv_priority.f`

#### LOGICAL 基本

- [ ] `test/logical_ops.f`

#### LOGICAL 运算

- [ ] `test/logical_a_or_b.f`

#### LOGICAL*4

- [ ] `test/logical_star_4.f`


### 5.6 CHARACTER

#### CHARACTER 基本

- [ ] `test/character_1_f90.f`

#### CHARACTER 常量

- [ ] `test/const_char2char.f` (⏳ GFORTRAN)

#### CHARACTER 数组

- [ ] `test/character_1_array_passing.f`
- [ ] `test/character_array_in_common.f`

#### CHARACTER 比较

- [ ] `test/char_EQ_long.f` (⏳ GFORTRAN)

#### CHARACTER 赋值

- [ ] `test/character_assign.f`
- [ ] `test/character_assign_star1.f` (⏳ GFORTRAN)
- [ ] `test/character_assign_star1_f90.f` (⏳ GFORTRAN)
- [ ] `test/character_assign_star2.f`

#### CHARACTER↔INTEGER

- [ ] `test/character_integer.f` (⏳ GFORTRAN)

#### 字符串+COMMON

- [ ] `test/string_common_dims.f`

#### 字符串数组

- [ ] `test/string_array.f`
- [ ] `test/string_array_declarations.f` (⏳ GFORTRAN)
- [ ] `test/string_sub_array_passing.f` (⏳ GFORTRAN)

#### 字符串赋值

- [ ] `test/string_assign_to_slice.f`


### 5.7 IMPLICIT

#### IMPLICIT

- [ ] `test/implicit_integer_a.f`
- [ ] `test/implicit_ranges.f`


### 5.8 PARAMETER

#### PARAMETER

- [ ] `test/parameter.f`
- [ ] `test/parameter_0x.f`
- [ ] `test/parameter_for_arg_and_cmn_dim.f`
- [ ] `test/parameter_has_function.f`
- [ ] `test/parameter_n.f`
- [ ] `test/parameter_save.f`
- [ ] `test/parameter_save_common.f`
- [ ] `test/parameters_2.f`
- [ ] `test/parameters_recursive.f`
- [ ] `test/parameters_recursive_2.f`


### 5.9 DIMENSION

#### DIMENSION

- [ ] `test/dimensions.f`


### 5.10 类型声明

#### 类型声明

- [ ] `test/data_type_star.f`
- [ ] `test/data_types.f` (⏳ GFORTRAN)

#### 类型声明 DOC

- [ ] `test/doc_data_type_star.f`


### 5.11 KIND

#### KIND参数

- [ ] `test/kind_parameter.f90`

#### TYPE 关键词

- [ ] `test/type.f`


---

# Phase 6: 存储与内存

### 6.1 COMMON

#### COMMON 变体

- [ ] `test/common_variants.f`

#### COMMON 命名冲突

- [ ] `test/common_name_clash.f`
- [ ] `test/common_name_clash_2.f`
- [ ] `test/common_name_clash_3.f`

#### COMMON 基本

- [ ] `test/common_0.f`
- [ ] `test/common_1.f`
- [ ] `test/common_2.f`
- [ ] `test/common_3.f`
- [ ] `test/common_4.f`
- [ ] `test/common_5.f`
- [ ] `test/commons_in_single_line.f`
- [ ] `test/commonymous.f`

#### COMMON 多文件

- [ ] `test/common_multifile_a.f`
- [ ] `test/common_multifile_b.f` (⏳ GFORTRAN)
- [ ] `test/common_multifile_layouts.f`

#### COMMON 符号名

- [ ] `test/common_symbol_names.f`

#### COMMON 间接

- [ ] `test/main_cmn_indirect.f`

#### COMMON+BLOCKDATA

- [ ] `test/common_blockdata_multifile.f`

#### COMMON+EQUIVALENCE

- [ ] `test/common_equivalence_1.f`
- [ ] `test/common_equivalence_2.f`
- [ ] `test/common_equivalence_3.f`
- [ ] `test/common_equivalence_4.f`
- [ ] `test/common_equivalence_5.f`
- [ ] `test/common_equivalence_simple_1.f`
- [ ] `test/common_equivalence_simple_2.f`
- [ ] `test/common_equivalence_simple_3.f`
- [ ] `test/common_equivalence_simple_4.f`
- [ ] `test/common_equivalence_simple_5.f`
- [ ] `test/common_equivalence_simple_6.f`

#### COMMON+POINTER

- [ ] `test/common_pointer.f` (⏳ GFORTRAN)

#### COMMON+SAVE

- [ ] `test/common_save_members.f`

#### COMMON=EQUIVALENCE名

- [ ] `test/comm_EQ_name.f` (⏳ GFORTRAN)


### 6.2 EQUIVALENCE

#### EQUIVALENCE 基本

- [ ] `test/equivalence.f`
- [ ] `test/equivalence_01.f`
- [ ] `test/equivalence_02.f`
- [ ] `test/equivalence_03.f`
- [ ] `test/equivalence_04.f`
- [ ] `test/equivalence_05.f`
- [ ] `test/equivalence_06.f` (⏳ GFORTRAN)
- [ ] `test/equivalence_07.f`
- [ ] `test/equivalence_08.f`
- [ ] `test/equivalence_09.f`
- [ ] `test/equivalence_10.f`
- [ ] `test/equivalence_11.f`
- [ ] `test/equivalence_12.f`
- [ ] `test/equivalence_13.f` (⏳ GFORTRAN)
- [ ] `test/equivalence_14.f` (⏳ GFORTRAN)

#### EQUIVALENCE 混合类型

- [ ] `test/equivalence_mixed.f`

#### EQUIVALENCE 重复

- [ ] `test/equivalence_repeated.f`

#### EQUIVALENCE+COMMON

- [ ] `test/equivalence_with_common.f`

#### EQUIVALENCE+DATA

- [ ] `test/equivalence_data.f`


### 6.3 SAVE

#### SAVE

- [ ] `test/save_0.f`
- [ ] `test/save_1.f`
- [ ] `test/save_2.f`
- [ ] `test/save_3.f`

#### SAVE+EQUIVALENCE

- [ ] `test/save_equivalence_1.f`


### 6.4 DATA

#### DATA BYTE

- [ ] `test/data_byte.f`

#### DATA 双精度

- [ ] `test/data_double_from_double_and_float.f`

#### DATA 基本

- [ ] `test/data_01.f`
- [ ] `test/data_02.f`
- [ ] `test/data_03.f`
- [ ] `test/data_04.f`
- [ ] `test/data_05.f`
- [ ] `test/data_06.f`
- [ ] `test/data_07.f`
- [ ] `test/data_08.f` (⏳ GFORTRAN)
- [ ] `test/data_09.f` (⏳ GFORTRAN)
- [ ] `test/data_10.f` (⏳ GFORTRAN)
- [ ] `test/data_11.f`
- [ ] `test/data_12.f`
- [ ] `test/data_13.f`
- [ ] `test/data_14.f`
- [ ] `test/data_15.f`
- [ ] `test/data_16.f`
- [ ] `test/data_17.f`
- [ ] `test/data_18.f` (⏳ GFORTRAN)
- [ ] `test/data_19.f`
- [ ] `test/data_20.f`
- [ ] `test/data_21.f`
- [ ] `test/data_22.f`
- [ ] `test/data_23.f`
- [ ] `test/data_24.f`
- [ ] `test/data_25.f`
- [ ] `test/data_26.f`
- [ ] `test/data_27.f` (⏳ GFORTRAN)
- [ ] `test/data_28.f`
- [ ] `test/data_29.f`
- [ ] `test/data_30.f`
- [ ] `test/data_31.f`
- [ ] `test/data_32.f`

#### DATA 字符串

- [ ] `test/data_string.f90`

#### DATA 字符串数组

- [ ] `test/data_str_arr.f` (⏳ GFORTRAN)

#### DATA 类型转换

- [ ] `test/data_trans.f`

#### DATA 隐含DO

- [ ] `test/data_implied_do.f` (⏳ GFORTRAN)

#### 声明+DATA

- [ ] `test/decl_and_data.f`


---

# Phase 7: 控制流

### 7.1 GOTO / ASSIGN

#### ASSIGN语句

- [ ] `test/assign_goto.f`
- [ ] `test/assign_stmt_1.f`
- [ ] `test/assign_stmt_2.f`

#### GOTO 回跳

- [ ] `test/goto_back.f`

#### GOTO 复杂

- [ ] `test/goto_spaghetti.f`

#### GOTO 形式

- [ ] `test/goto_forms.f`

#### GOTO 标签位置

- [ ] `test/goto_target_before_else.f`

#### GOTO 跳出DO

- [ ] `test/goto_last_do.f`

#### 计算GOTO

- [ ] `test/goto_computed.f`

#### 语句+GOTO

- [ ] `test/stmt_with_goto.f`

#### 赋值GOTO

- [ ] `test/goto_assigned_1.f`
- [ ] `test/goto_assigned_2.f`


### 7.2 IF

#### IF 单行

- [ ] `test/if_write.f`

#### IF 命名

- [ ] `test/if_name_test.f`

#### IF 复杂

- [ ] `test/if_spaghetti.f`

#### IF-ELSE

- [ ] `test/if_else_endif.f`

#### IF-ELSEIF

- [ ] `test/if_elseif_else_endif.f`

#### IF-ENDIF

- [ ] `test/if_endif.f`

#### 算术IF

- [ ] `test/if_arithmetic.f`
- [ ] `test/if_cond_if_arithmetic.f`


### 7.3 DO 循环

#### CYCLE/EXIT

- [ ] `test/cycle_exit.f`

#### DO STEP

- [ ] `test/dostep.f`

#### DO WHILE

- [ ] `test/do_while.f`

#### DO 变量传递

- [ ] `test/do_variable_passed.f`

#### DO 嵌套

- [ ] `test/loop_do1.f`
- [ ] `test/loop_do2.f`

#### DO 无限

- [ ] `test/do_infinite.f`

#### DO 标签

- [ ] `test/do_label.f`

#### DO 空体

- [ ] `test/do_empty.f90`

#### DO 索引

- [ ] `test/do_ix_num.f`

#### DO-ENDDO

- [ ] `test/do_enddo.f`

#### EXIT/CYCLE 命名

- [ ] `test/exit_cycle_named.f90`


### 7.4 STOP / PAUSE

#### PAUSE

- [ ] `test/pause.f`
- [ ] `test/pause_demo.f`

#### STOP

- [ ] `test/stop_bare.f`
- [ ] `test/stop_integer.f`
- [ ] `test/stop_string.f`


### 7.5 SELECT CASE

#### CASE 变量名

- [ ] `test/case_as_var.f`

#### SELECT CASE

- [ ] `test/select_case.f90`
- [ ] `test/select_case1.f`
- [ ] `test/select_case2.f`
- [ ] `test/select_case_example.f`

#### SELECT 嵌套

- [ ] `test/nested_select_if_demo.f`


### 7.6 交替返回

#### 交替返回

- [ ] `test/alter_return_in_entry.f`
- [ ] `test/alternate_return_3labels.f`
- [ ] `test/alternate_return_mixed.f`
- [ ] `test/alternate_return_save.f`


### 7.7 作用域

#### 作用域

- [ ] `test/scopes_1.f`
- [ ] `test/scopes_2.f`
- [ ] `test/scopes_3.f`
- [ ] `test/scopes_4.f`


### 7.8 递归

#### 递归子程序

- [ ] `test/recursive_subroutine.f`
- [ ] `test/recursive_subroutine_f90.f90` (⏳ GFORTRAN)


---

# Phase 8: 数组操作

### 8.1 F77 数组

#### 3D数组

- [ ] `test/triple_3d.f`
- [ ] `test/triple_3d_common.f`

#### DOT_PRODUCT

- [ ] `test/dot_product.f`

#### MATMUL

- [ ] `test/matmul.f`
- [ ] `test/matmul_complex.f`
- [ ] `test/matmul_real.f`

#### MAXVAL

- [ ] `test/maxval.f`

#### TRANSPOSE

- [ ] `test/transpose.f`

#### 切片

- [ ] `test/slice1.f`
- [ ] `test/slice2.f`

#### 切片 开放范围

- [ ] `test/slice_open_range.f`

#### 数组 假定大小

- [ ] `test/array_origin.f`

#### 数组 浮点

- [ ] `test/arr_float_2.f`

#### 数组+COMMON

- [ ] `test/array_in_common_startwith_0.f`

#### 数组+内建

- [ ] `test/array_in_abs.f`

#### 数组传参

- [ ] `test/passing_arrays.f`
- [ ] `test/passing_arrays_2.f`

#### 数组元素赋值

- [ ] `test/assign_to_array_elements.f`

#### 数组切片传参

- [ ] `test/pass_array_slice.f`

#### 数组声明

- [ ] `test/array_declaration_1.f`
- [ ] `test/array_declaration_2.f`
- [ ] `test/array_declaration_3.f`

#### 数组示例

- [ ] `test/array_example.f`

#### 数组赋值

- [ ] `test/array_assign.f`

#### 数组运算

- [ ] `test/array_operations.f`


### 8.2 F90 数组增强

#### ALLOCATABLE

- [ ] `test/allocatable.f`

#### F90数组声明

- [ ] `test/f90_array.f`

#### FORALL

- [ ] `test/forall_construct.f90` (⏳ GFORTRAN)

#### RESHAPE

- [ ] `test/reshape.f90` (⏳ GFORTRAN)

#### WHERE

- [ ] `test/where_construct.f90`

#### 假定形状数组

- [ ] `test/assumed_shape_array.f90` (⏳ GFORTRAN)

#### 数组内建函数

- [ ] `test/array_intrinsics.f90` (⏳ GFORTRAN)

#### 数组切片

- [ ] `test/array_slice.f90` (⏳ GFORTRAN)

#### 数组整体运算

- [ ] `test/array_ops.f90` (⏳ GFORTRAN)

#### 数组构造器

- [ ] `test/array_constructor.f90` (⏳ GFORTRAN)

#### 自动数组

- [ ] `test/automatic_array.f90`


---

# Phase 9: 表达式与运算符

### 9.1 算术表达式

#### 2整型

- [ ] `test/2int.f`

#### 加法 实型

- [ ] `test/add_reals.f`

#### 双精度+整型

- [ ] `test/add_dp_integer.f`

#### 字符串加数

- [ ] `test/str_addends_begin.f`

#### 字符串拼接

- [ ] `test/add_strings.f`

#### 字符串拼接 //

- [ ] `test/string_concat.f`

#### 字符串比较

- [ ] `test/string_compare.f`

#### 字符串续行

- [ ] `test/string_spanning_continuation_lines.f`

#### 常量表达式

- [ ] `test/const_expressions.f`
- [ ] `test/const_expressions_2.f`

#### 整型字面量比较

- [ ] `test/int_literal_eq_int_literal.f`

#### 混合类型+

- [ ] `test/add_real_integer.f`

#### 运算符综合

- [ ] `test/ops.f`


### 9.2 逻辑运算

#### 逻辑运算 .AND./.OR./.NOT.

- [ ] `test/and.f`
- [ ] `test/not.f`
- [ ] `test/or.f`
- [ ] `test/xor.f`


### 9.3 关系运算

#### 关系运算

- [ ] `test/equal_operands.f`


### 9.4 幂运算

#### 幂运算 **

- [ ] `test/power.f`
- [ ] `test/power_2.f`


---

# Phase 10: 内建函数

### 10.1 数学内建

#### ABS/SIGN/DIM/EXP

- [ ] `test/cabs.f` (⏳ GFORTRAN)
- [ ] `test/dim.f`
- [ ] `test/exp.f`
- [ ] `test/sign.f`

#### DIM+PARAMETER

- [ ] `test/dim_with_parameter.f`

#### IDIM/DDIM

- [ ] `test/ddim.f` (⏳ GFORTRAN)
- [ ] `test/idim.f`

#### MAX/MIN 系列

- [ ] `test/dmax1.f`
- [ ] `test/max0.f`
- [ ] `test/max_op.f`
- [ ] `test/min0.f`
- [ ] `test/std_max.f`

#### MOD

- [ ] `test/mod_integers.f`


### 10.2 三角函数

#### 三角函数

- [ ] `test/atan2.f` (⏳ GFORTRAN)
- [ ] `test/atand.f`
- [ ] `test/cosd.f`
- [ ] `test/sind.f`

#### 双曲函数

- [ ] `test/cosh.f`

#### 双精度三角函数

- [ ] `test/dcos.f`
- [ ] `test/dsin_example.f`
- [ ] `test/dtanh.f`

#### 复数数学函数

- [ ] `test/ccos.f`
- [ ] `test/cexp.f`
- [ ] `test/clog.f`
- [ ] `test/csqrt.f`


### 10.3 字符串内建

#### 字符串内建

- [ ] `test/adjustl.f`
- [ ] `test/adjustr.f`
- [ ] `test/len_trim.f`
- [ ] `test/trim.f`


### 10.4 位操作内建

#### IEOR/字符串操作

- [ ] `test/fem_ieor.f`
- [ ] `test/fem_str_operator.f`

#### 位操作内建

- [ ] `test/btest.f`
- [ ] `test/iand.f`
- [ ] `test/ibclr.f`
- [ ] `test/ibset.f`
- [ ] `test/ieor.f`
- [ ] `test/ior.f`


### 10.5 类型转换内建

#### 类型转换内建

- [ ] `test/comp_to_real.f`
- [ ] `test/conjg.f`
- [ ] `test/dcmplx.f` (⏳ GFORTRAN)
- [ ] `test/dimag.f` (⏳ GFORTRAN)
- [ ] `test/dint.f` (⏳ GFORTRAN)
- [ ] `test/dreal.f` (⏳ GFORTRAN)
- [ ] `test/ifix.f`
- [ ] `test/imag.f`
- [ ] `test/toreal.f`


### 10.6 杂项内建

#### TRANSFER

- [ ] `test/transfer1.f`
- [ ] `test/transfer2.f`
- [ ] `test/transfer3.f`
- [ ] `test/transfer_with_literal.f`

#### 杂项内建

- [ ] `test/ceiling.f`
- [ ] `test/erf.f`
- [ ] `test/errno.f`
- [ ] `test/floor.f`
- [ ] `test/huge.f`

#### 特殊内建

- [ ] `test/msig.f`
- [ ] `test/sbut11.f` (⏳ GFORTRAN)
- [ ] `test/sf.f`

#### 系统内建

- [ ] `test/loc.f`
- [ ] `test/random_number.f`
- [ ] `test/sizeof.f`
- [ ] `test/time.f`
- [ ] `test/wall_time.f` (⏳ GFORTRAN)


---

# Phase 11: 特殊语法与非标准扩展

### 11.1 Cray Pointer

#### Cray Pointer

- [ ] `test/cray_f90_pointer_mix.f90`
- [ ] `test/cray_pointer1.f`
- [ ] `test/cray_pointer2.f`
- [ ] `test/cray_pointer3.f`
- [ ] `test/cray_pointer4.f`
- [ ] `test/cray_pointer5.f`
- [ ] `test/cray_pointer6.f`
- [ ] `test/cray_pointer_basic.f`
- [ ] `test/cray_pointer_common.f`
- [ ] `test/cray_pointer_common_equivalence.f`
- [ ] `test/cray_pointer_equivalence.f`

#### Cray Pointer 传参

- [ ] `test/passing_cray.f` (⏳ GFORTRAN)

#### Cray Pointer 修改

- [ ] `test/point_chage.f` (⏳ GFORTRAN)

#### Cray Pointer 双精度

- [ ] `test/pointer_with_double_precision.f` (⏳ GFORTRAN)

#### Pointee 边缘

- [ ] `test/pointee_character.f` (⏳ GFORTRAN)
- [ ] `test/pointee_undeclared.f` (⏳ GFORTRAN)


### 11.2 F90 指针

#### F90 POINTER 操作

- [ ] `test/f90_pointer_allocate.f`
- [ ] `test/f90_pointer_associate.f`
- [ ] `test/f90_pointer_deallocate.f`
- [ ] `test/f90_pointer_nullify.f`
- [ ] `test/f90_pointer_slice.f`

#### F90 POINTER/TARGET

- [ ] `test/pointer_target.f90`


### 11.3 Hollerith / 十六进制 / BOZ

#### BOZ

- [ ] `test/boz.f` (⏳ GFORTRAN)

#### Hollerith

- [ ] `test/hollerith.f` (⏳ GFORTRAN)
- [ ] `test/hollerith_data.f`
- [ ] `test/hollerith_data2.f`
- [ ] `test/hollerith_disruptor.f`
- [ ] `test/hollerith_literal.f` (⏳ GFORTRAN)
- [ ] `test/hollerith_repeat.f`
- [ ] `test/hollerith_space.f`

#### 十六进制

- [ ] `test/hexadecimal.f` (⏳ GFORTRAN)


### 11.4 实参/形参不匹配

#### 参数不匹配 其他

- [ ] `test/mismatch_args.f`

#### 参数数量不匹配

- [ ] `test/param_mismatch.f` (⏳ GFORTRAN)

#### 实参/形参不匹配

- [ ] `test/arg_mismatch_external.f` (⏳ GFORTRAN)
- [ ] `test/arg_mismatch_extra.f`
- [ ] `test/arg_mismatch_fewer.f`
- [ ] `test/arg_mismatch_kind.f`
- [ ] `test/arg_mismatch_scalar_array.f`
- [ ] `test/arg_mismatch_string.f`
- [ ] `test/arg_mismatch_type.f`

#### 缺少参数

- [ ] `test/lack_para.f`


### 11.5 动态参数

#### 动态参数

- [ ] `test/dynamic_parameters_1.f`
- [ ] `test/dynamic_parameters_2.f`
- [ ] `test/dynamic_parameters_3.f`
- [ ] `test/dynamic_parameters_4.f`
- [ ] `test/dynamic_parameters_5.f`


---

# Phase 12: F90 模块系统

### 12.1 MODULE / USE

#### F90 多模块

- [ ] `test/f90_module1.f90`
- [ ] `test/f90_module2.f90`
- [ ] `test/f90_module3.f90`
- [ ] `test/f90_module_for_each_entry.f90`

#### MODULE PRIVATE/PUBLIC

- [ ] `test/module_access.f90`

#### MODULE 基本

- [ ] `test/module_simple.f90`

#### MODULE+CONTAINS

- [ ] `test/module_contains.f90`

#### USE

- [ ] `test/use_module.f`

#### USE ONLY

- [ ] `test/module_use_only.f90`

#### USE 重命名

- [ ] `test/module_use_rename.f90`


### 12.2 派生类型

#### F90 STRUCT

- [ ] `test/f90_struct.f`

#### SEQUENCE TYPE

- [ ] `test/sequence_type.f90`

#### STRUCTURE/RECORD

- [ ] `test/structure_record.f90` (⏳ GFORTRAN)

#### 派生类型 基本

- [ ] `test/derived_type.f90` (⏳ GFORTRAN)

#### 派生类型 嵌套

- [ ] `test/derived_type_nested.f90`

#### 派生类型 默认初始化

- [ ] `test/derived_type_default_init.f90`


### 12.3 F90 声明增强

#### F90 CHARACTER

- [ ] `test/f90_character_dim_and_size.f90`

#### F90 初始化数据对象

- [ ] `test/f90_initialized_data_objects.f90`

#### F90 声明初始化

- [ ] `test/f90_assign_at_declare.f`

#### F90 多属性声明

- [ ] `test/f90_multi_attribute.f90`
- [ ] `test/f90_multi_attribute2.f90`

#### F90 字符声明初始化

- [ ] `test/f90_assign_char_at_decl.f90`

#### F90 数组声明初始化

- [ ] `test/f90_assign_array_at_decl.f90`
- [ ] `test/f90_assign_character_array_at_decl.f90`

#### VOLATILE

- [ ] `test/volatile.f90`


### 12.4 F90 自由格式

#### F90 .NE. token

- [ ] `test/f90_ne_token.f`

#### F90 分号

- [ ] `test/f90_semicolon.f90`
- [ ] `test/semicolon.f90`

#### F90 分隔行

- [ ] `test/f90_seperate_line.f90`

#### F90 多行字符串

- [ ] `test/f90_multi_line_string.f90`

#### F90 多行续行

- [ ] `test/f90_multi_lines_sub_name.f90`

#### F90 注释

- [ ] `test/f90_line_breaker_and_comment.f90`

#### F90 自由格式

- [ ] `test/f90_no_head_space.f90`


### 12.5 F90 I/O 增强

#### F90 OPEN

- [ ] `test/f90_open_pad.f90`


### 12.6 F90 过程增强

#### CONTAINS

- [ ] `test/contains_conflict_name.f`
- [ ] `test/contains_func_in_func.f` (⏳ GFORTRAN)
- [ ] `test/contains_func_in_if.f`
- [ ] `test/contains_func_in_sub.f`
- [ ] `test/contains_func_in_sub2.f`
- [ ] `test/contains_sub_in_func.f` (⏳ GFORTRAN)
- [ ] `test/contains_sub_in_if.f`
- [ ] `test/contains_sub_in_if2.f`
- [ ] `test/contains_sub_in_if_loc.f`
- [ ] `test/contains_sub_in_sub.f`
- [ ] `test/contains_sub_in_sub2.f`

#### ELEMENTAL

- [ ] `test/elemental_function.f90`

#### F90 函数含CONTAINS

- [ ] `test/f90_func_contains_func.f90`

#### GENERIC

- [ ] `test/generic_interface.f90`

#### INTENT

- [ ] `test/intent_attribute.f90` (⏳ GFORTRAN)

#### INTERFACE

- [ ] `test/interface.f`

#### INTERFACE块

- [ ] `test/interface_block.f90`

#### OPERATOR重载

- [ ] `test/operator_overload.f90`

#### OPTIONAL

- [ ] `test/optional_arg.f90`

#### PURE

- [ ] `test/pure_function.f90`

#### 内部过程

- [ ] `test/internal_procedure.f90`

#### 重载

- [ ] `test/overload.f`


---

# Phase 13: 杂项

### 13.1 杂项测试

#### CALL AMIN1

- [ ] `test/call_amin1_para.f`

#### CALL Fortran或

- [ ] `test/call_fortran_or_para.f`

#### CALL MATMUL

- [ ] `test/call_matmul_para.f`

#### CALL MOD

- [ ] `test/call_mod.f`

#### CALL 函数指针

- [ ] `test/call_func_var_pointer.f` (⏳ GFORTRAN)

#### CALL 循环

- [ ] `test/call_wloop_para.f`

#### CALL 无返回值函数

- [ ] `test/call_no_var_func.f` (⏳ GFORTRAN)

#### CALL 网格

- [ ] `test/call_grids3_para.f`

#### INCLUDE

- [ ] `test/include.f` (⏳ GFORTRAN)

#### INCLUDE 测试

- [ ] `test/include_test.f`

#### Tab综合征

- [ ] `test/tab_syndrome.f`

#### 传参 字符

- [ ] `test/pass_character.f`

#### 传参 整型→字符

- [ ] `test/pass_int_for_char.f`

#### 依赖环

- [ ] `test/dependency_cycle.f`

#### 分号

- [ ] `test/semicolon_example.f`

#### 分隔行

- [ ] `test/seperate_line.f`

#### 初始化示例

- [ ] `test/init_example.f`

#### 合并声明

- [ ] `test/combine_decl_1.f`

#### 向量差

- [ ] `test/vector_difference.f`

#### 声明位置

- [ ] `test/decl_before_if.f`

#### 常量分析

- [ ] `test/const_analysis_1.f`
- [ ] `test/const_analysis_2.f`

#### 整型初始化

- [ ] `test/int_initialized_of_long.f`

#### 文件输入

- [ ] `test/getfilein.f`

#### 未用参数

- [ ] `test/unused_arg_implicit_none.f`
- [ ] `test/unused_args.f`

#### 标识符

- [ ] `test/identifier_lack.f`
- [ ] `test/identifier_prefix.f`

#### 注释

- [ ] `test/comments.f`

#### 混淆变量名

- [ ] `test/confusing_var_names.f`

#### 语句函数

- [ ] `test/statement_function.f` (⏳ GFORTRAN)

#### 转换配方

- [ ] `test/conv_recipe.f`

#### 长行

- [ ] `test/long_lines.f`


### 13.2 未分类

#### 未分类

- [ ] `test/RealFem.f`
- [ ] `test/SizeAndSize.f`
- [ ] `test/dmaxANDdmint.f`
- [ ] `test/double2compexdouble.f`
- [ ] `test/fem_str_operator1.f`
- [ ] `test/invalidOctalDigit.f`
- [ ] `test/param_with_bracket.f`
- [ ] `test/passing_const_var.f`
- [ ] `test/passing_strings.f`
- [ ] `test/sizeRev.f` (⏳ GFORTRAN)
- [ ] `test/strings_size_dim.f` (⏳ GFORTRAN)
- [ ] `test/strings_size_dim_data.f` (⏳ GFORTRAN)


---

# 附录：黑名单排除项（不纳入开发）

## gfortran 黑名单（ifort专有语法，gfortran不支持）

- ⊘ `test/addIntSize.f`
- ⊘ `test/arg_mismatch_external.f`
- ⊘ `test/array_constructor.f90`
- ⊘ `test/array_intrinsics.f90`
- ⊘ `test/array_ops.f90`
- ⊘ `test/array_slice.f90`
- ⊘ `test/assumed_shape_array.f90`
- ⊘ `test/atan2.f`
- ⊘ `test/boz.f`
- ⊘ `test/cabs.f`
- ⊘ `test/call_func_var_pointer.f`
- ⊘ `test/call_no_var_func.f`
- ⊘ `test/char2function.f`
- ⊘ `test/char_EQ_long.f`
- ⊘ `test/character_assign_star1.f`
- ⊘ `test/character_assign_star1_f90.f`
- ⊘ `test/character_func.f`
- ⊘ `test/character_function_3.f`
- ⊘ `test/character_integer.f`
- ⊘ `test/comm_EQ_name.f`
- ⊘ `test/common_multifile_b.f`
- ⊘ `test/common_pointer.f`
- ⊘ `test/const_char2char.f`
- ⊘ `test/contains_func_in_func.f`
- ⊘ `test/contains_sub_in_func.f`
- ⊘ `test/data_08.f`
- ⊘ `test/data_09.f`
- ⊘ `test/data_10.f`
- ⊘ `test/data_18.f`
- ⊘ `test/data_27.f`
- ⊘ `test/data_implied_do.f`
- ⊘ `test/data_str_arr.f`
- ⊘ `test/data_types.f`
- ⊘ `test/dcmplx.f`
- ⊘ `test/ddim.f`
- ⊘ `test/derived_type.f90`
- ⊘ `test/dimag.f`
- ⊘ `test/dint.f`
- ⊘ `test/dreal.f`
- ⊘ `test/entry_fun_1.f`
- ⊘ `test/equivalence_06.f`
- ⊘ `test/equivalence_13.f`
- ⊘ `test/equivalence_14.f`
- ⊘ `test/forall_construct.f90`
- ⊘ `test/format_pe.f`
- ⊘ `test/function_no_arg.f`
- ⊘ `test/hexadecimal.f`
- ⊘ `test/hollerith.f`
- ⊘ `test/hollerith_literal.f`
- ⊘ `test/include.f`
- ⊘ `test/integer_eq_character.f`
- ⊘ `test/intent_attribute.f90`
- ⊘ `test/intrinsics_extra.f`
- ⊘ `test/intrinsics_iargc_getarg.f`
- ⊘ `test/intrinsics_legacy.f`
- ⊘ `test/open_pad_iostat.f`
- ⊘ `test/open_recl_direct.f`
- ⊘ `test/param_mismatch.f`
- ⊘ `test/passing_cray.f`
- ⊘ `test/point_chage.f`
- ⊘ `test/pointee_character.f`
- ⊘ `test/pointee_undeclared.f`
- ⊘ `test/pointer_with_double_precision.f`
- ⊘ `test/read_fmt_double.f`
- ⊘ `test/read_i.f`
- ⊘ `test/read_unformatted_str_arr.f`
- ⊘ `test/real_hollerith.f`
- ⊘ `test/recursive_subroutine_f90.f90`
- ⊘ `test/reshape.f90`
- ⊘ `test/sbut11.f`
- ⊘ `test/sizeRev.f`
- ⊘ `test/statement_function.f`
- ⊘ `test/string_array_declarations.f`
- ⊘ `test/string_sub_array_passing.f`
- ⊘ `test/strings_size_dim.f`
- ⊘ `test/strings_size_dim_data.f`
- ⊘ `test/structure_record.f90`
- ⊘ `test/wall_time.f`
- ⊘ `test/write_double.f`
- ⊘ `test/write_extra_parentheses.f`
- ⊘ `test/write_fmt_double.f`
- ⊘ `test/write_stmt_1.f`

## diff 黑名单（交互式I/O等基本设定差异）

- ⊘ `test/read_fmt_real.f`
- ⊘ `test/read_fmt_slash.f`
- ⊘ `test/read_fmt_string.f`
- ⊘ `test/read_fmt_x.f`
- ⊘ `test/read_format.f`
- ⊘ `test/read_lines.f`
- ⊘ `test/read_star_integer.f`

## convert 黑名单


## build 黑名单
