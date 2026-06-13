# array_declaration_3: Fix list-directed line wrapping with assumed-size arrays

## 问题描述

测试用例 `test/array_declaration_3.f` 在 diff 模式下输出不一致。Fortran 代码如下：

```fortran
      function func1(a)
        integer a(2, *)
        integer b(2,2)
        func1 = 0
        a(1,1) = -87
        a(1,2) = 98
        b = 27
        a(1,2) = b(1,1)
        do i = 1, 2
            do j = 1, 2
                print*, 'a元素', i,',',j, '的值为：', a(i,j)
            end do
        end do
        do i = 1, 2
            do j = 1, 2
                print*, 'b元素', i,',',j, '的值为：', b(i,j)
            end do
        end do
        return
      end

      program prog
        integer ac(2, 2), bc(2, 8), res
        ac = 45
        bc = -56
        res = func1(ac)
        res = func1(bc)
      end
```

预期输出中，当 `print*,` 语句的字符串+整数序列超过行宽时，最后一个整数值会换行输出。但 C++ 版本将所有内容输出在同一行，导致 **32 处行差异**。

## 问题定位

问题位于 `write.h` 的 `write_one_default()` 函数中，`col_pos` 列位置跟踪逻辑存在两处缺陷：

1. **`col_pos = 0` 重置**（line 1413）：在字符串等变宽类型的 `col_pos` 更新代码块开头，无条件地 `col_pos = 0` 会丢失先前累加的列位置。例如输出 `"a元素"` 后 `col_pos` 为 7，遇到整数 `i` 后 `col_pos` 累加至 28，遇到 `','` 后 `col_pos` 累加至 30，遇到整数 `j` 后 `col_pos` 累加至 51，但遇到 `"的值为："` 时 `col_pos` 被重置为 0 再加 15，导致后续的换行判断失效。

2. **col_pos 未在换行时更新**：当 `col_pos + est > line_width` 触发换行时，`col_pos` 被置 0，但后续内容仍通过 `col_pos += ...` 累加，没有考虑到已换行的新起始位置。

## 修改方案

删除 `write.h` 中 `write_one_default()` 函数内变宽类型 col_pos 更新代码块的开头 `col_pos = 0` 重置语句：

```cpp
// 修改前：
else {
    // For variable-width types (char, string, fstring), compute
    // column position from content rather than absolute ftell.
    col_pos = 0;  // start of line; will be updated by string length
    if constexpr (std::is_same<std::decay_t<T>, const char*>::value ||
                  std::is_same<std::decay_t<T>, char*>::value) {

// 修改后：
else {
    // For variable-width types (char, string, fstring), compute
    // column position from content rather than absolute ftell.
    if constexpr (std::is_same<std::decay_t<T>, const char*>::value ||
                  std::is_same<std::decay_t<T>, char*>::value) {
```

修复原理：
- 当字符串不含换行符时，`col_pos += strlen(s)` 正确定义性地累加到当前位置
- 当字符串含换行符时，`col_pos = strlen(last_nl + 1)` 直接覆盖，正确设置到最后一行末尾
- 去除 `col_pos = 0` 后，两种分支都能得到正确的列位置

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/runtime/write.h` | 删除 line 1413 的 `col_pos = 0;` 重置语句 |

## 测试结果

```text
$ python3 run.py --int8 --real8 --clean array_declaration_3
[...]
Phase 4: Run & compare (1 tests)
    [1/1] PASS array_declaration_3
```

经回归验证，11 个已有 PASS 用例（add_reals, print, write, write_1, add_strings, array_ops, array_declaration_1, array_declaration_2, character_assign, character_function, common_0）仍全部通过。

## 状态

- ✅ `array_declaration_3` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
