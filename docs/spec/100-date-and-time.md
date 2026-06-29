# DATE_AND_TIME 内建子程序支持

## 问题描述

NASTRAN-95 的 `mis/conmsg.f` 调用了 Fortran 90/95 内建子程序 `DATE_AND_TIME`，
但 DeepF2C 未将其映射为内建函数，而是生成了外部函数前向声明和调用：

```cpp
void date_and_time_(void*, void*, void*, void*);
date_and_time_(&real_clock(1), &time, &real_clock(3), values.data());
```

这导致链接错误：`undefined reference to date_and_time_`，使得 NASTRAN-95
的 C++ 构建失败（BUILD_FAIL）。

## 修改内容

### `src/codegen/generator.py`
在 `_emit_call` 方法中新增 `DATE_AND_TIME` 内建子程序处理逻辑，
将其映射为 `f2c::date_and_time(...)` 调用，参数传递采用与通用
外部子程序处理器相同的 void* 兼容表达式（scalar 加 `&`，arr 加 `.data()`）。

### `src/runtime/fortran_string.h`
新增 `f2c::date_and_time(void*, void*, void*, void*)` 函数实现，
使用 `<ctime>` 获取当前时间，填充 Fortran `DATE_AND_TIME` 标准输出：
- DATE: CCYYMMDD (8 chars)
- TIME: hhmmss.sss (10 chars, 毫秒固定为 000)
- ZONE: ±hhmm (5 chars, 使用 tm_gmtoff)
- VALUES: 8-integer 数组 (年、月、日、时区分钟、时、分、秒、毫秒)

### `tests/gap_datetime.f90`
新增最小回归测试，验证 `DATE_AND_TIME` 调用编译运行正常。
由于该函数非确定性（时间相关），仅验证调用成功而非输出内容。
