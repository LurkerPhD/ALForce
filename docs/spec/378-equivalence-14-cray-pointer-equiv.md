# fix: equivalence_14 — Cray POINTER with EQUIVALENCE via INTEGER*8 array

## 问题描述

`test/equivalence_14.f` 混合使用 Cray POINTER 和 EQUIVALENCE：

```fortran
INTEGER*8 XNSTRNPTRS(2)
POINTER ( DYNWORKOFF0PTR, A(*) )
POINTER ( DYNWORKOFF4PTR, B(*) )
POINTER ( DYNWORKOFF4PTR, C(*) )
EQUIVALENCE ( XNSTRNPTRS(1), DYNWORKOFF0PTR )
EQUIVALENCE ( XNSTRNPTRS(2), DYNWORKOFF4PTR )
```

测试通过 `call bar(XNSTRNPTRS(1))` 给指针地址赋值，然后计算各种地址偏移量并用 `LOC` 打印。

生成代码需要正确处理：
- `INTEGER*8` 数组 `XNSTRNPTRS` 与 POINTER 变量 `DYNWORKOFF0PTR`/`DYNWORKOFF4PTR` 的 EQUIVALENCE 别名
- 通过数组元素调用外部子程序传递 Cray 指针值
- `LOC` 内建函数对 POINTER 解引用变量的地址计算

## 修改方案

无需代码修改。现有 pipeline 已经正确处理：
1. `analyzer.py` 正确识别 EQUIVALENCE 别名并生成 C++ 引用变量
2. `generator.py` 通过 `_emit_pointer_stmt` 初始化 pointee 指针
3. 生成的 C++ 引用别名 `f2c_i8& dynworkoff0ptr = xnstrnptrs[0]` 正确工作
4. `LOC` 内建通过 `f2c::loc()` 调用，返回指针地址

## 变更文件

| 文件 | 变更 |
|------|------|
| 无 | 现有 pipeline 已正确处理 |

## 测试结果

```text
$ python3 run.py equivalence_14 --int8 --real8 --fc ifort --run diff --clean

Phase 4: Run & compare (1 tests)
    [1/1] PASS equivalence_14

Overall: 1 PASS, 0 DIFF, 0 FAIL
```
