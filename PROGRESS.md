# DeepF2C 测试驱动开发计划
> **基线**: 所有测试（双编译器 gfortran / ifort）
> **验证方式**: `python run.py` 全 Phase PASS 则勾选
> **自动生成**: `python3 gen_progress.py`

**状态标记**: `[ ]` 未通过 | `[x]` 已 PASS

## 统计

| 状态 | 数量 |
|------|------|
| ❌ C++编译失败 (build) | 0 |
| ❌ convert失败 | 0 |
| ⚠ 输出不一致 (DIFF) | 3 |
| ⊘ 黑名单 (blacklist) | 19 |
| ✅ 已完成 (PASS) | 654 |
| **总计** | **676** |

### ❌ C++编译失败

> C++ 编译失败或有链接错误
[x] array_intrinsics
[x] array_slice
[x] equivalence_07
[x] long_lines
[x] module_access
[x] pure_function
[x] slice_open_range
[x] subroutine_6

### ❌ convert失败

> Pipeline 转换（Fortran → C++）失败

[x] power
[x] reshape
[x] subroutine_4
[x] write_iostat

### ⚠ 输出不一致

> C++ 输出与 Fortran 基准对比不一致

[ ] arg_mismatch_fewer
[x] arg_mismatch_string  — CHARACTER*N length mismatch: pad shorter args at call site; fix fmt wrap-around
[x] array_in_common_startwith_0
[x] call_func_var_pointer  — Cray pointer parameter passing: initialize pointee from already-defined pointer in _emit_pointer_stmt
[x] call_matmul_para  — Fixed list-directed double field width from 22 to 24 to match ifort -r8
[x] common_equivalence_5
[x] common_equivalence_simple_3  — COMMON block EQUIVALENCE with non-1 lower bounds (0:1, -1:2) already handled
[x] const_expressions  — PARAMETER constexpr dependency tracking: check for transitive non-constexpr deps via _has_non_constexpr_dep
[x] contains_sub_in_if_loc  — contains function call in IF condition with .not. operator and CYCLE already handled
[x] cray_pointer6  — Cray pointer pointee initialization from COMMON reference: read raw COMMON bits as integer address
[x] data_03  — COMMON DATA one-time init guard in subprograms: wrap subroutine/function COMMON DATA in static bool guard
[x] data_06  — COMMON DATA init uses file_data_map for correct program-over-subroutine priority
[x] data_07  — COMMON DATA one-time init: use file-scope static flag instead of per-function static flag to prevent re-initialization when multiple subroutines DATA-initialize the same COMMON variable
[x] data_double_from_double_and_float  — DATA DOUBLE PRECISION implied-do in BLOCK DATA with mixed float literals and exponent-notation values
[x] data_trans  — Hollerith DATA with multi-target initialization: fix value distribution for array+scalar combined targets; fix HOLLERITH array initializer priority over single-value check in _emit_declaration
[x] entry_fun_3  — ENTRY function with BinaryOp arg in write: add BinaryOp support in _get_arg_temp_decl
[x] entry_have_goto  — ENTRY with GOTO to parent label: use static flag + dispatch approach for entries whose body references labels before the entry point
[x] equivalence_02  — 1D/2D array EQUIVALENCE linear access already handled by previous fixes
[x] equivalence_03  — EQUIVALENCE with subscripted array references starting at element 1, already handled by equivalence_02 fix
[x] equivalence_08  — Scalar-array EQUIVALENCE alias index: fix local-to-local alias mapping to use base variable's Fortran indices
[x] equivalence_10  — Simple EQUIVALENCE (X, Y) without offsets already handled by previous equivalence fixes
[x] equivalence_11  — Local-to-local array EQUIVALENCE with offset: fix pointer offset and group span for offset-based equivalence groups
[x] equivalence_with_common  — EQUIVALENCE with COMMON block: merge multi-mapping alias to minimum COMMON offset; fix f2c_logical size for ifort -i8
[x] f90_array
[x] f90_assign_array_at_decl  — F90 variable declaration with array and scalar initialization at declaration: no code changes needed
[x] f90_line_breaker_and_comment  — DATA statement with PARAMETER references: resolve Identifier nodes via _param_values
[x] goto_forms  — ifort ASSIGN integer encoding: also set integer variable to label/5 in _emit_assignment
[x] hollerith_disruptor  — Hollerith constants in DATA array: 4HEMA and 2H   integer encoding matches ifort -i8, already handled by existing implementation
[x] hollerith_space  — Hollerith constant with trailing space mis-lexed: fix _tokenize_line to use lstrip() instead of strip() preserving trailing whitespace for Hollerith detection
[x] huge  — HUGE intrinsic already supported: template f2c::huge(T) via numeric_limits<T>::max()
[x] if_spaghetti  — Arithmetic IF with label spaghetti (goto chains, forward references) already handled by existing arithmetic-if codegen (spec 322)
[x] include  — INCLUDE directive resolution in preprocessor step
[x] include_test  — INCLUDE directive resolution in preprocessor step (same fix)
[x] inquire_opened  — INQUIRE(FILE=..., OPENED=) with path variants: already supported by existing runtime inquire_file_builder path normalization (realpath)
[x] integer_str  — Hollerith DATA INTEGER init: already supported by existing pipeline
[x] intrinsic_func_iand  — IAND intrinsic: already supported by existing pipeline (bit_iand in common.h)
[x] intrinsic_func_ishft  — ISHFT intrinsic: logical shift via f2c::ishft(i, shift)
[x] intrinsic_func_ishft_2  — ISHFT intrinsic: ishft(-1,-1) and ishft(-1,1) for i8
[x] intrinsics_as_actual_arg  — Intrinsic return (trim/to_string) as actual arg to CHARACTER*(*) param: use .data()/.size() instead of &.data()/.capacity() for the auto temp var
[x] open_recl_direct  — Direct access RECL: fix formatted direct access seek once per WRITE/READ in write_builder
[x] open_status  — OPEN STATUS specifiers: fix close(unit, status='delete') case-sensitive comparison; fix IOSTAT for STATUS='NEW' to match ifort (10)
[x] ops  — already supported by existing pipeline (logical ops, string concat, arithmetic, relational ops)
[x] read_end  — READ with END= specifier formatted read EOF: add format reversion support in io.h read_builder
[x] read_end_empty  — Handle empty-format READ with no data items via read_builder::_consume_record()
[x] read_end_err  — READ with END= and ERR= specifier: handle read-time format/end-of-record errors via err label
[ ] read_fmt_string
[x] read_iostat_from_file  — A-format read field padding: when field width > record length, pad with spaces before applying right-justify rules
[x] read_iostat_from_string  — Internal-file (CHARACTER) READ with IOSTAT= specifier: iostat reports negative on record exhaustion, positive on format mismatch, zero on success; already supported by existing runtime read_builder iostat_ptr in destructor
[x] read_rec_iostat  — READ IOSTAT/ERR/END on unopened units: fixed read_builder to treat unopened units as error conditions (ERR) not EOF (END), with ifort-compatible iostat values (29/37)
[x] read_test_3  — Internal-file CHARACTER READ with A-format and END= specifier combined: already supported by existing pipeline (read_iostat_from_string + read_end fixes)
[x] slice1
[x] sub_fun_3  — External function passed as argument: already supported by existing pipeline via reinterpret_cast<void*> at call site and cast back to function pointer in subroutine
[x] transfer_with_literal — already supported by existing pipeline: f2c::transfer template in common.h handles array-to-character transfer with literal mold
[x] write  — Hollerith constant 4H(a ) in WRITE(NOUT, OPT) assigned-format: already supported by existing pipeline (Hollerith stored in integer array, printed as integer via list-directed format)
[x] write_double  — list-directed double precision output: already supported by existing pipeline (24.15e format for -r8 double values)
[ ] write_format  — Fix format reversion trailing text and repeat-group boundary tracking; remaining nested-group reversion and exercise_complex still DIFF

### ⊘ 黑名单

> 编译器限制或底层ABI差异导致无法编译/输出不可比，不纳入开发

[x] addIntSize  — Fortran 源码语法错误（未声明变量 nvertex，数组切片与标量运算 rank 不匹配），gfortran/ifort 均无法编译
[x] arg_mismatch_external — 底层ABI类型双关(INTEGER↔REAL位重新解释)无法在C++中复现，属于不可解决的ABI差异
[ ] arg_mismatch_kind
[x] char2function  — 使用非标准 DEC 逗号子串语法 chrx(2,4)，gfortran/ifort 均无法编译；代码生成器已支持将 CHARACTER 标量变量的 FunctionCall 转译为子串访问
[x] character_assign_star1  — CHARACTER*(*) 假设长度形参 + CHARACTER*N 赋值，ifort PASS，gfortran 编译器限制留黑名单
[x] character_assign_star1_f90  — CHARACTER(LEN=*) 自由格式 LEN=* 解析修复，ifort PASS，gfortran 编译器限制留黑名单
[x] character_function_3  — CHARACTER*1 函数内部子串赋值 fun(1:1) = 'y' codegen 修复：函数返回值变量重定向到 _result_val；ifort 参考二进制 SIGSEGV 崩溃（主程序未声明 character fun*1 导致接口不匹配）
[x] data_implied_do  — DATA语句混合显式元素与隐含DO（如 data a(1), (a(i),i=2,3), a(4) /1,2,3,4/），在_emit_data的混排分支中补发非ImpliedDo目标的显式赋值；ifort PASS，gfortran编译器限制留黑名单
[x] data_str_arr  — CHARACTER EQUIVALENCE with DATA initialization: fix equiv buffer size for array vars, preserve alias array dims in buf_entries, emit simple DATA for buffer-backed equiv vars; ifort PASS, gfortran compiler limitation留黑名单
[x] dimag  — DIMAG intrinsic: add DIMAG to FORTRAN_INTRINSIC_TO_C mapping; ifort PASS, gfortran compiler limitation留黑名单
[x] dint  — DINT intrinsic: add DINT to FORTRAN_INTRINSIC_TO_C mapping; ifort PASS, gfortran compiler limitation留黑名单
[x] dreal  — DREAL/DBLE complex-to-real intrinsic: add DREAL to intrinsic table, add overloaded f2c::dble() dispatcher, fix .r extraction guard in codegen; ifort PASS, gfortran compiler limitation留黑名单
[x] intrinsics_legacy  — Added SNGL to FORTRAN_INTRINSIC_TO_C mapping; fixed bool→T/F formatting in write_default_fp write_one_default; ifort PASS
[x] param_mismatch  — 函数mchar()被CALL调用（返回值被忽略），ifort允许函数→子例程调用，gfortran报错Interface mismatch；Hollerith常数4h****作为实参正确处理；ifort PASS，gfortran编译器限制留黑名单
[ ] pause
[ ] pause_demo
[ ] point_chage
[ ] pointer_with_double_precision
[x] random_number  — Non-deterministic output: random_number intrinsic produces unpredictable values
[ ] read_fmt_double
[x] read_fmt_real  — Interactive I/O: reads from unit 5 (stdin), test runner cannot provide piped input
[x] read_fmt_slash  — Interactive I/O: reads from unit 5 (stdin) with slash format, test runner cannot provide piped input
[x] read_fmt_x  — Interactive I/O: reads from unit 5 (stdin), test runner cannot provide piped input
[x] read_format  — Interactive I/O: reads from unit 5 (stdin), test runner cannot provide piped input
[x] read_implied_do_1  — Interactive I/O: reads from unit 5 (stdin) with implied DO, test runner cannot provide piped input
[ ] read_star  — Interactive I/O: reads from unit 5 (stdin) via list-directed READ(*), test runner cannot provide piped input
[x] read_star_empty  — Interactive I/O: reads from unit 5 (stdin) via list-directed READ with empty input, test runner cannot provide piped input
[x] read_star_integer  — Interactive I/O: reads integer from unit 5 (stdin) via list-directed READ, test runner cannot provide piped input
[x] read_star_print_star  — Interactive I/O: reads from unit 5 (stdin) via list-directed READ with PRINT, test runner cannot provide piped input
[ ] read_unformatted_str_arr
[ ] real_hollerith
[ ] sbut11
[ ] sizeRev
[ ] statement_function
[ ] string_array_declarations
[ ] string_sub_array_passing
[ ] strings_size_dim
[ ] strings_size_dim_data
[ ] wall_time
[ ] write_extra_parentheses
[ ] write_stmt_1

### ✅ 已完成

> 编译 + 运行 + 输出对比全部通过

[x] 2int
[x] add_dp_integer
[x] add_real_integer
[x] add_reals
[x] add_strings
[x] adjustl
[x] adjustr
[x] atan2
[x] allocatable
[x] allocatable_f90
[x] alter_return_in_entry
[x] alternate_return_3labels
[x] alternate_return_mixed
[x] alternate_return_save
[x] and
[x] arg_mismatch_extra
[x] arg_mismatch_scalar_array
[x] arg_mismatch_type  — INTEGER↔REAL type-punning via void* parameter strategy
[x] arr_float_2
[x] array_assign
[x] array_example
[x] array_constructor
[x] array_declaration_1  — DIMENSION redeclares scalar as array; merged via _merge_declarations
[x] array_declaration_2  — DIMENSION redeclares scalar as array; integer list-directed field width fix
[x] array_declaration_3  — Fix list-directed line wrapping: remove spurious col_pos=0 reset for variable-width types
[x] array_in_abs
[x] array_in_common_startwith_0  — COMMON block arrays with non-1 lower bounds (0:2)
[x] array_operations
[x] array_ops
[x] assumed_shape_array
[x] array_origin
[x] automatic_array
[x] array_slice
[x] assign_goto
[x] assign_stmt_1
[x] assign_stmt_2
[x] assign_to_array_elements
[x] atand
[x] backspace
[x] boz
[x] btest
[x] blockdata_named
[x] blockdata_unnamed
[x] call_amin1_para
[x] call_fortran_or_para
[x] call_no_var_func
[x] call_func_var_pointer  — Cray pointer parameter passing: initialize pointee from already-defined pointer in _emit_pointer_stmt
[x] call_grids3_para
[x] call_matmul_para  — Fixed list-directed double field width from 22 to 24 to match ifort -r8
[x] call_mod
[x] call_subroutine_stmt_2  — Alternate return labels: multiple chained alternate return labels in subroutine call
[x] call_subroutine_stmt_3
[x] call_subroutine_stmt_4
[x] call_wloop_para
[x] cabs
[x] case_as_var  — CASE as Fortran variable name; soft keyword handling
[x] ccos
[x] ceiling
[x] cexp
[x] char_EQ_long
[x] cycle_exit
[x] data_byte
[x] data_16
[x] character_1_array_passing
[x] character_1_f90
[x] character_array_in_common
[x] character_assign
[x] character_assign_star2
[x] character_function
[x] character_function_2
[x] character_func  — CHARACTER*N external function return: hidden result buffer via void* ABI, already supported by existing CHARACTER function return type pipeline
[x] character_integer
[x] clog
[x] conjg
[x] combine_decl_1
[x] comment_out_of_function
[x] comments
[x] common_0
[x] common_1
[x] common_2
[x] common_3
[x] common_4
[x] common_5
[x] common_blockdata_multifile  — Fixed-format column-72 truncation of identifiers matches ifort behavior
[x] common_pointer
[x] comm_EQ_name
[x] common_equivalence_1
[x] common_equivalence_2
[x] common_equivalence_3
[x] common_equivalence_4
[x] common_equivalence_5
[x] common_equivalence_simple_1
[x] common_equivalence_simple_2
[x] common_equivalence_simple_3  — COMMON block EQUIVALENCE with non-1 lower bounds (0:1, -1:2) already handled
[x] common_equivalence_simple_4
[x] common_equivalence_simple_5
[x] common_equivalence_simple_6
[x] common_multifile_a
[x] common_multifile_b
[x] common_multifile_layouts
[x] common_name_clash
[x] common_name_clash_2
[x] common_name_clash_3  — Same variable name in different COMMON blocks; already handled by existing code
[x] common_save_members
[x] common_symbol_names
[x] common_variants
[x] commons_in_single_line
[x] commonymous
[x] comp_to_real
[x] compex2realdouble
[x] compexOP
[x] compexREAL
[x] complex
[x] complex1
[x] complex2
[x] complex3
[x] complex_arg_demo
[x] complex_basic
[x] complex_called
[x] complex_compare_integer
[x] complex_bug
[x] complex_example
[x] complex_func
[x] complex_to_scalar
[x] confusing_var_names
[x] const_analysis_1
[x] const_analysis_2
[x] const_char2char  — Hollerith constant: WRITE outputs characters directly; CALL arg uses correct f2c_real type
[x] const_expressions  — PARAMETER constexpr dependency tracking: check for transitive non-constexpr deps via _has_non_constexpr_dep
[x] const_expressions_2
[x] contains_func_in_func  — CONTAINS function with host association: inner function accessing parent scope variables via lambda [&] capture
[x] contains_conflict_name
[x] contains_sub_in_func  — CONTAINS subroutine with host association in function: inner subroutine bar accesses parent function foo's local variable cc via lambda [&] capture; no code changes needed
[x] contains_func_in_if
[x] contains_func_in_sub
[x] contains_func_in_sub2
[x] contains_sub_in_if
[x] contains_sub_in_if2
[x] contains_sub_in_if_loc  — contains function call in IF condition with .not. operator and CYCLE already handled
[x] contains_sub_in_sub
[x] contains_sub_in_sub2
[x] conv_recipe  — DATA .true./.false. parsing for LOGICAL variables; f2c::data_var template constructor fix for f2c_logical struct type
[x] cosd
[x] cosh  — COSH/SINH/TANH complex hyperbolic intrinsics: add f2c::cosh/f2c::sinh/f2c::tanh dispatchers and complex number normalization
[x] cray_f90_pointer_mix
[x] cray_pointer1
[x] cray_pointer2
[x] cray_pointer3
[x] cray_pointer4  — loc() return type fix (spec 157): f2c::loc() returns int64_t so 64-bit pointer addresses aren't truncated
[x] cray_pointer5  — Cray pointer in COMMON block + array write (fix: skip ptr decl if COMMON var; pointee array write via ido; FREE intrinsic)
[x] cray_pointer_common
[x] cray_pointer_common_equivalence
[x] cray_pointer_equivalence
[x] csqrt
[x] data_01
[x] data_02
[x] data_03  — COMMON DATA one-time init guard in subprograms: wrap subroutine/function COMMON DATA in static bool guard
[x] data_04
[x] data_05
[x] data_08  — DATA before DIMENSION statement: already supported by existing parser and codegen
[x] data_09  — DATA before DIMENSION with multiple variables: already supported by existing parser and codegen
[x] data_11
[x] data_12
[x] data_13
[x] data_14
[x] data_15
[x] data_17
[x] data_18  — Negated complex constant `-(1,-2)` in DATA statement: fix parser to apply unary minus to complex literal
[x] data_19
[x] data_20
[x] data_21
[x] data_22
[x] data_23
[x] data_24
[x] data_25
[x] data_26  — COMMON DATA ordering: last DATA init for /cmn/ var wins, file-scope guard ensures one-time init
[x] data_27  — CHARACTER array substring DATA init: fix parser _parse_variable_list for name*len(dim) declaration dims, fix parse_data for arr(idx)(lo:hi) substring ref, fix codegen _emit_data and complex-DATA dispatch for SubstringRef targets
[x] data_28  — Implied DO in DATA statement with multiple arrays: already handled by existing DATA init code
[x] data_29  — DATA implied-DO with step>1: use actual step instead of hardcoded +=1 in _emit_data_single_implied_do
[x] data_30
[x] data_31
[x] data_32
[x] data_string
[x] data_type_star
[x] data_types  — Fix COMPLEX*8 kind mapping (parser: divide N/2 for COMPLEX*N storage→component kind); change f2c_complex always use float components (f2c_r4); fix f2c_complex write format (always single-precision 9 sig digits)
[x] dcmplx
[x] dcos
[x] ddim  — DDIM/DIM positive-difference intrinsic already supported in runtime/intrinsics.h
[x] decl_and_data
[x] decl_before_if
[x] dependency_cycle
[x] derived_type
[x] derived_type_default_init
[x] direct_io1
[x] direct_io2  — Direct-access unformatted I/O: multiple REC writes/reads across the file with mixed types already supported by existing runtime infrastructure
[x] derived_type_nested
[x] dfloat
[x] dim
[x] dim_with_parameter
[x] dimensions
[x] dmax1
[x] dmaxANDdmint
[x] do_enddo
[x] do_empty
[x] do_infinite
[x] do_ix_num
[x] do_label
[x] do_variable_passed  — DO loop modifies passed argument: C++ for-loop correctly leaves DO variable at exit-test-failing value (3) after completion, matching Fortran DO-loop post-completion semantics
[x] dostep  — DO loop with PARAMETER constant expressions as start/end/step bounds; implicit REAL typing for undeclared PARAMETER constants
[x] do_while
[x] dot_product
[x] doc_data_type_star
[x] double2compexdouble
[x] double_literal
[x] dp_example
[x] dsin_example
[x] dtanh
[x] dynamic_parameters_1
[x] dynamic_parameters_2
[x] dynamic_parameters_3
[x] dynamic_parameters_4
[x] dynamic_parameters_5
[x] elemental_function
[x] entry_and_format_label
[x] entry_and_stmt  — ENTRY + 交替返回综合测试已支持
[x] entry_data_hollerith_bug  — ENTRY with HOLLERITH DATA: handle no-param ENTRY body code extraction and Hollerith DATA in alternate entry
[x] entry_fun_1  — ENTRY function with SAVE: existing pipeline handles ENTRY correctly via separate function generation; gfortran compiler limitation
[x] entry_fun_2
[x] entry_fun_3  — ENTRY with BinaryOp arg in write: add BinaryOp support in _get_arg_temp_decl
[x] entry_sub_1
[x] entry_sub_2  — ENTRY with SAVE variables: hoist to file-scope statics so entry and parent share the same storage
[x] entry_sub_3
[x] equal_operands
[x] equivalence
[x] equivalence_01
[x] equivalence_04
[x] equivalence_05
[x] equivalence_07
[x] equivalence_11  — Local-to-local array EQUIVALENCE with offset: fix pointer offset and group span for offset-based equivalence groups
[x] equivalence_12  — Scalar-array EQUIVALENCE starting at index 1: existing C++ reference alias logic handles 1-based array-scalar equivalence correctly
[x] equivalence_13  — Cray POINTER with EQUIVALENCE: use base var type for EQUIVALENCE alias refs, add alias to _emitted_vars to prevent conflicting declarations, init pointees via _equiv_cray_ptr_reverse after base var assignment; ifort PASS
[x] equivalence_14  — Cray POINTER with EQUIVALENCE: POINTER variables aliased via EQUIVALENCE with 2-element INTEGER*8 array, existing C++ reference alias handles EQUIVALENCE+POINTER correctly via loc/f2c::loc intrinsics; ifort PASS
[x] equivalence_data  — DATA init for EQUIVALENCE aliases of COMMON variables: emit DATA through alias pointer after EQUIVALENCE refs, with file-scope one-time guard
[x] equivalence_with_common  — EQUIVALENCE with COMMON block: merge multi-mapping alias to minimum COMMON offset; fix f2c_logical size for ifort -i8
[x] exp
[x] equivalence_mixed
[x] equivalence_09
[x] equivalence_repeated
[x] erf
[x] errno
[x] external_arg_function
[x] external_arg_layers
[x] external_arg_non_const
[x] external_arg_pass_call
[x] external_arg_simple
[x] external_arg_subroutine
[x] exit_cycle_named
[x] format  — ES format (scientific notation) now supported using \x01S marker with scale=1
[x] format_pe  — Fixed bare P scale factor (default to 1 matching ifort) and I0 format (minimum width, no padding) in fortran_format_to_printf
[x] formats  — L format default width: ifort=2, gfortran=1 via compiler-conditional
[x] f90_array
[x] f90_character_dim_and_size  — CHARACTER*N declaration with mixed array and scalar: no code changes needed
[x] f90_assign_at_declare
[x] f90_assign_char_at_decl
[x] f90_assign_array_at_decl  — F90 variable declaration with array and scalar initialization at declaration: no code changes needed
[x] f90_assign_character_array_at_decl
[x] f90_initialized_data_objects
[x] f90_line_breaker_and_comment  — DATA statement with PARAMETER references: resolve Identifier nodes via _param_values
[x] f90_func_contains_func
[x] f90_module1
[x] f90_module2
[x] f90_module3
[x] f90_module_for_each_entry
[x] f90_multi_attribute
[x] f90_multi_attribute2
[x] f90_multi_line_string
[x] f90_multi_lines_sub_name
[x] f90_ne_token
[x] f90_no_head_space
[x] f90_open_pad
[x] f90_pointer_allocate
[x] f90_pointer_associate
[x] f90_pointer_deallocate
[x] f90_pointer_nullify
[x] f90_pointer_slice  — F90 POINTER array section `p => a(2:5)` with full lo:hi bounds already handled by previous array section pointer fixes
[x] f90_semicolon
[x] f90_seperate_line
[x] f90_struct
[x] fem_ieor
[x] fem_str_operator
[x] fem_str_operator1  — CHARACTER*(PARAMETER) length resolution, fstring concatenation operators, I/O separator for std::string, double-escape fix
[x] forall_construct
[x] floor
[x] flush
[x] flush_external
[x] flush_intrinsic
[x] format_escape
[x] format_nested
[x] format_quote_syndrome
[x] format_stmt_1
[x] format_str_blank_str
[x] format_used_twice
[x] function_calls_with_its_name_as_arg
[x] func_in_if_cond
[x] function_data_type_in_body
[x] function_no_arg
[x] function_no_arg_with_common_in_expression
[x] function_two_returns_1
[x] function_two_returns_2
[x] function_write
[x] generic_interface
[x] getfilein
[x] goto_assigned_1
[x] goto_assigned_2
[x] goto_back
[x] goto_computed
[x] goto_forms  — ifort ASSIGN integer encoding: also set integer variable to label/5 in _emit_assignment
[x] goto_last_do
[x] goto_spaghetti
[x] goto_target_before_else
[x] hexadecimal
[x] hollerith  — Hollerith constants in FORMAT and CALL args: fix _convert_hollerith greedy regex, fix CALL HOLLERITH→CHARACTER param, fix runtime $ detection to skip $ inside Hollerith content
[x] hollerith_data
[x] hollerith_data2
[x] hollerith_disruptor  — Hollerith constants in DATA array: 4HEMA and 2H   integer encoding matches ifort -i8, already handled by existing implementation
[x] hollerith_literal
[x] hollerith_repeat
[x] iand
[x] ibclr
[x] ibset
[x] identifier_lack
[x] identifier_prefix
[x] idim
[x] ieor
[x] imag
[x] if_arithmetic  — Arithmetic IF statement codegen support added
[x] if_cond_if_arithmetic  — Arithmetic IF inside logical IF: temp variable + three-branch goto pattern already correctly generated
[x] if_else_endif
[x] if_elseif_else_endif
[x] if_endif
[x] if_write
[x] ifix
[x] inquire
[x] inquire_extended  — INQUIRE with RECL/NEXTREC/direct-access: add .rec(N) to formatted write codegen; fix write builder seek for direct access; fix read builder direct access fread; fix RECL division for ifort; fix read() factory missing unit_num
[x] int_initialized_of_long
[x] init_example  — Variable initialization at declaration with mixed types (INTEGER, REAL, DOUBLE PRECISION, LOGICAL, CHARACTER, array, PARAMETER): already supported in the existing codegen
[x] implied_external_arg_sub
[x] implied_external_arg_sub_2
[x] implied_program
[x] implied_trailing_program
[x] implicit_integer_a
[x] implicit_ranges
[x] int_literal_eq_int_literal
[x] integer
[x] integer_character
[x] integer_eq_character  — Hollerith integer-equality comparison: 4HABCD style Hollerith constants assigned to integer array, .eq. comparison against 4HDEQI; uninitialized CHARACTER*8 variable comparison with 'DEQATN'; no codegen changes needed
[x] integer_star_2_array
[x] intent_attribute
[x] interface
[x] interface_block
[x] internal_procedure
[x] intrinsic_func_ishft  — ISHFT intrinsic: logical shift via f2c::ishft(i, shift)
[x] intrinsic_func_ishft_2  — ISHFT intrinsic: ishft(-1,-1) and ishft(-1,1) for i8
[x] intrinsic_with_data_type
[x] intrinsics_anint
[x] intrinsics_dlog10
[x] intrinsics_extra  — GETENV/SYSTEM intrinsic subroutine/function support: add f2c::getenv() and f2c::fortran_system() wrappers in fortran_string.h, add GETENV handler in _emit_call, add SYSTEM to FORTRAN_INTRINSIC_TO_C; ifort PASS
[x] intrinsics_iargc_getarg  — IARGC/GETARG cmdline arg intrinsics: add f2c::iargc()/f2c::getarg() in runtime, handle GETARG in _emit_call, add init_command_args in _emit_program; ifort PASS
[x] invalidOctalDigit
[x] ior
[x] kind_parameter
[x] label_format
[x] lack_para
[x] len_trim
[x] loc
[x] logical_a_or_b
[x] logical_eqv_neqv
[x] logical_ops
[x] logical_star_4
[x] loop_do1
[x] loop_do2
[x] main_cmn_indirect
[x] matmul
[x] matmul_complex
[x] matmul_real
[x] mismatch_args
[x] max0
[x] max_op
[x] maxval
[x] min0
[x] mod_integers
[x] module_access
[x] multi_common  — Multi-file COMMON block: global pre-scan in codegen resolves cross-file subroutine calls
[x] module_contains
[x] module_simple
[x] module_use_only
[x] module_use_rename
[x] msig
[x] neqv_priority
[x] namelist  — F77 NAMELIST I/O: detect bare group name in write(unit, groupname) / read(unit, groupname) syntax
[x] namelist_f90
[x] nested_select_if_demo
[x] non_advancing_io
[x] not
[x] openFile
[x] open_action
[x] open_blank
[x] open_chain
[x] open_delim
[x] open_pad_iostat  — PAD='NO' short record read error; fix OPEN IOSTAT for missing file to match ifort (29)
[x] open_position
[x] open_position_action
[x] open_write_read
[x] open_write_read_2
[x] operator_overload
[x] optional_arg
[x] overload
[x] or
[x] param_with_bracket
[x] parameter
[x] parameter_0x
[x] parameter_for_arg_and_cmn_dim
[x] parameter_has_function
[x] parameter_n
[x] parameter_save
[x] parameter_save_common
[x] parameters_2
[x] parameters_recursive
[x] parameters_recursive_2
[x] pass_array_slice
[x] pass_character
[x] pass_int_for_char
[x] passing_arrays
[x] passing_arrays_2
[x] passing_strings
[x] passing_const_var
[x] passing_cray  — Cray pointer parameter passing: pointee array passed via void*, already handled by existing pipeline
[x] pointee_character
[x] pointee_undeclared
[x] pointer_target
[x] power
[x] power_2
[x] print
[x] read_end_err_star_double
[x] read_err
[x] read_fmt_past_end_of_line
[x] read_char_to_integer
[x] read_i
[x] read_iostat_end_err_1
[x] read_iostat_end_err_2  — READ IOSTAT/END/ERR with formatted reads from string buffer
[x] read_lines
[x] read_test_1  — Internal-file CHARACTER READ with A-format already supported by existing pipeline
[x] read_test_1_iostat
[x] read_test_2
[x] real_array_example
[x] RealFem
[x] real_array_sum
[x] recursive_subroutine
[x] recursive_subroutine_f90
[x] reshape
[x] return_char
[x] rewind
[x] save_0
[x] save_1
[x] save_2
[x] save_3
[x] save_equivalence_1  — EQUIVALENCE with SAVE: outside(1)=inside(2) pointer offset mapping; static storage with SAVE works correctly via current pipeline (outside + -1 aliasing)
[x] scopes_1
[x] scopes_2
[x] scopes_3
[x] scopes_4
[x] select_case
[x] select_case1
[x] select_case2
[x] select_case_example
[x] semicolon
[x] semicolon_example
[x] seperate_line
[x] sequence_type
[x] sf
[x] sign
[x] SizeAndSize
[x] sizeof
[x] sind
[x] slice_open_range
[x] slice2  — CHARACTER substring assignment via write_substr (spec 131)
[x] std_max
[x] stmt_with_goto
[x] stop_bare
[x] structure_record  — DEC STRUCTURE/RECORD support (fixed-format detection, struct codegen, . member access)
[x] stop_integer
[x] stop_string
[x] str_addends_begin
[x] stream_io
[x] string_array
[x] string_assign_to_slice
[x] string_common_dims
[x] string_compare
[x] string_concat  — Fixed CHARACTER literal concatenation: single-char Fortran literals ('x') were converted to C++ char, causing char+char→int; now wrapped via std::string(1, ...) in the // operator handler
[x] string_spanning_continuation_lines
[x] sub_fun_1  — Function name passed as callback without EXTERNAL: skip implicit var decl for known subroutines/functions in codegen
[x] sub_nums_size_capacity
[x] sub_star
[x] subroutine_1
[x] subroutine_2
[x] subroutine_3
[x] subroutine_5
[x] subroutine_6
[x] subroutine_7
[x] subroutine_8
[x] subroutine_9
[x] subroutine_write_iunit
[x] subroutine_zero
[x] sum  — SUM intrinsic for arrays: already supported by existing pipeline (f2c::sum in runtime)
[x] tab_syndrome
[x] time
[x] toreal
[x] trim
[x] transfer1
[x] transfer2
[x] transfer3
[x] transpose
[x] triple_3d
[x] triple_3d_common
[x] type
[x] unformatted_experiments  — Unformatted sequential I/O record markers: write/read 4-byte length markers around each record for proper boundary tracking; default filename `fort.<N>` when FILE= is omitted
[x] unused_arg_implicit_none
[x] unused_args
[x] use_module
[x] using_intrinsics
[x] vector_difference
[x] volatile
[x] where_construct
[x] write_1
[x] write_advance
[x] write_cref
[x] write_err
[x] write_fmt_double
[x] write_format_with_colon
[x] write_implied_do_1
[x] write_implied_do_2
[x] write_implied_do_3
[x] write_implied_do_4
[x] write_implied_do_5
[x] write_internal_file
[x] write_internal_file_2
[x] write_internal_file_3
[x] write_internal_file_4
[x] write_iostat
[x] write_name  — WRITE as variable name (Fortran keyword shadowing): already supported by existing pipeline via _safe_ident() which only escapes C++ reserved words (WRITE is not a C++ keyword)
[x] write_pow
[x] write_read_end_err_implied_do
[x] write_read_unformatted
[x] write_star
[x] write_star_real_star_4
[x] write_star_real_star_8
[x] xor
[x] cray_pointer_basic
[x] if_name_test
[x] open_recl_direct  — Direct access RECL: fix formatted direct access seek once per WRITE/READ in write_builder
[x] open_replace  — OPEN/CLOSE/WRITE/READ with file status='replace' and 'old': already supported by existing runtime file I/O
[x] open_status  — OPEN STATUS specifiers: fix close(unit, status='delete') case-sensitive comparison; fix IOSTAT for STATUS='NEW' to match ifort (10)
[x] ops  — already supported by existing pipeline (logical ops, string concat, arithmetic, relational ops)
[x] write_real  — List-directed real output: already supported by existing pipeline (handles various magnitudes from 1E-3 to 1E17)
[x] calling_conversion_check  — Cross-file function call resolution: global pre-scan for _func_ret_types, cross-file header includes, CHARACTER*N wrapper fix
[x] data_10  — DATA implied-DO with PARAMETER expression: already supported by existing pipeline
[x] equivalence_06  — CHARACTER EQUIVALENCE with substring refs and transitive groups: fix parser for EQUIVALENCE s1(1)(1:1) syntax, merge transitive char buffer groups, compute byte offsets from substring array+substr positions; ifort PASS
