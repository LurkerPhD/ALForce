# Fix: fstring cross-type comparison — CHARACTER string comparison for different lengths

## 问题描述

`test/string_compare.f` 测试 Fortran 中 CHARACTER 变量的比较操作：`.eq.`, `.ne.`, `.lt.`, `.le.`, `.gt.`, `.ge.`。涵盖了不同长度的 CHARACTER 变量之间、以及变量与字符串字面量之间的比较。

Fortran 语义要求：比较不同长度的字符串时，较短的字符串被**尾部补空格**至较长字符串的长度再进行比较。

生成的 C++ 代码使用 `f2c::fstring<N>` 模板类，但比较运算符存在以下问题：

1. **跨类型比较缺失**：`fstring<N>` 与 `fstring<M>`（N ≠ M）没有模板比较运算符。编译时通过隐式 `operator const char*()` 退化到指针比较，结果是未定义行为且错误。
2. **`operator==(const char*)` 截断比较**：只比较前 N 个字符，当 C 字符串比 N 长时，不检查剩余字符（应视为与空格比较），导致错误结果。
3. **缺失关系和反向运算符**：`<`, `<=`, `>`, `>=` 没有 `const char*` 重载；`"literal" == str` 等反向比较缺少自由函数，退化到指针比较。

Fortran 源示例（`test/string_compare.f`）：

```fortran
character str1*1, str2*2
str1 = 'x'
str2 = 'xy'
write(6, '(a,2l1)') 'd', (str1 .eq. str2), (str1 .ne. str2)
```

预期输出 `dFT`（`'x '` vs `'xy'` → 不等）。原 C++ 输出 `dTF`（只比较首字符）。

另一例子程序中的跨类型比较：

```fortran
character ab*2, abc*3
ab = 'ab'
abc = 'abc'
write(6, *) ab .lt. abc
```

Fortran 将 `ab='ab'` 补为 `'ab '`，与 `'abc'` 比较 → `'ab '` < `'abc'` → T。原 C++ 通过指针比较得到未定义结果。

## 修改方案

在 `deepf2c/runtime/fortran_string.h` 的 `fstring<N>` 类中：

1. **添加 `fortran_compare()` 静态辅助函数**：实现按 Fortran 语义的字符比较（短字符串尾部补空格，逐字符比较 ASCII 顺序）。

2. **添加跨类型模板比较运算符**：
   ```cpp
   template<size_t M>
   bool operator<(const fstring<M>& other) const;
   // ... same for <=, >, >=, ==, !=
   ```
   这些模板使用 `fortran_compare()` 比较 `(data_, N)` 和 `(other.data(), M)`。

3. **修复 `operator==(const char*)` 和添加关系运算符**：使用 `fortran_compare()`，正确计算 C 字符串长度并在两侧进行补空格比较。新增 `operator<`, `<=`, `>`, `>=` 的 `const char*` 重载。

4. **添加 `char` 的关系运算符**：新增 `<`, `<=`, `>`, `>=` 的 `char` 重载。

5. **添加自由函数反向运算符**：在命名空间 `f2c` 末尾添加 `const char*` 和 `char` 的反向比较自由函数，处理 `"literal" == str` 等模式。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/runtime/fortran_string.h` | 替换 `fstring<N>` 比较运算符实现（第 257-295 行）；在命名空间末尾添加反向比较自由函数 |

## 测试结果

```text
$ python3 run.py string_compare --fc ifort --int8 --real8 --clean

  Phase                Total    PASS    DIFF    FAIL    SKIP     Time
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  1 Configure              1       1       0       0       0     2.2s
  3 Convert                1       1       0       0       0     0.3s
  4 C++ Build              1       1       0       0       0     0.9s
  5 Compare                1       1       0       0       0     0.0s
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  Overall                  1       1       0       0       0     3.6s
```

回归测试（24 个字符/字符串相关测试）：与基线一致，无新增 FAIL/DIFF。
