# Fix: character_func — CHARACTER*N external function return via void* ABI

## 问题描述

`test/character_func.f` 定义了一个 `CHARACTER*4` 外部函数和一个 `INTEGER` 外部函数，由主程序调用：

```fortran
program main 
integer chrxi
CHARACTER *4   CHRX

print*, chrxi(), chrx()

end

CHARACTER *4 function chrx
chrx = "ABCD" 
end

integer function chrxi
chrxi = 3
end
```

预期输出为 ifort 默认格式的 `3 ABCD`。该案例已在现有代码生成逻辑中自动通过。

## 修改方案

该案例在已有代码生成器和运行时头文件支持下自动通过，无需修改代码。

生成的关键 C++ 结构：

1. `chrx_` 函数以 `void*` 接收 `_result` 和 `_result_len` 参数，内部用 `f2c::fstring<4>` 暂存返回值，最后通过 `_ret = _result_val` 写回
2. `chrxi_` 函数直接返回 `f2c_integer` 值
3. `main` 中调用 `F2C_ABI_PROC(chrx)(&_f2c_ret_1, sizeof(_f2c_ret_1))` 传递 CHARACTER 返回值缓冲区，然后通过 `f2c::write(6), F2C_ABI_PROC(chrxi)(), _f2c_ret_1;` 输出

底层支持：

- 代码生成器中的 `_scan_function_body_return_type` 辅助函数（spec 184）正确识别 `CHARACTER *4 CHRX` 作为外部函数的返回类型声明
- `_expr_str` 中 known_func 代码路径正确为 `chrx()` 调用生成隐藏 result buffer 参数
- `_emit_function` 正确为 `chrx_` 生成 `void* _result, size_t _result_len` 参数签名

## 变更文件

无代码变更，仅文档和进度记录更新。

## 测试结果

```
python3 run.py --fc ifort --int8 --real8 --clean character_func
```

```
Phase 5: Run & compare
  PASS character_func
```
