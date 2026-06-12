# 交替返回子程序参数 `*` 的完整支持 (sub_star)

## 概述

`test/sub_star.f` 测试子程序声明中形参为 `*`（交替返回标签）的完整语法。该测试通过验证了：
- `subroutine sub1(num, *)` — 单个交替返回参数
- `subroutine sub2(num, *, *)` — 多个交替返回参数
- `call sub1(num, *label)` 调用语法
- `return N` 交替返回控制流
- 正常返回路径（不命中任何交替返回）

## 问题

该案例之前标记为 C++ 编译失败，但实际代码生成器已经正确处理了交替返回的所有语法变体。重新测试发现 Fortran 编译、C++ 转换、C++ 编译和输出对比全部通过。

## 转换规则验证

生成代码验证（详见 `codegen/generator.py`）：

| Fortran | → C++ |
|---------|-------|
| `subroutine sub1(num, *)` | `void SUB1(void* _p_num, int* _ret_label_1)` |
| `return 1` (在sub1中) | `*_ret_label_1 = 1; return;` |
| `call sub1(num, *11)` | `int _alt_ret_0_0 = 0; SUB1(&num, &_alt_ret_0_0); if (_alt_ret_0_0) goto label_11;` |
| `return` (普通返回) | `return;`（不设置交替返回标签） |

多条交替返回（sub2）按 `*_ret_label_N` 编号独立管理，`return N` 写入第 N 个标签变量。

## 文件变更

- `PROGRESS.md`: 从 `❌ C++编译失败 (build)` 移至 `✅ 已完成 (PASS)`

## 状态

- Fortran 编译: ✅ PASS
- C++ 转换: ✅ PASS
- C++ 编译: ✅ PASS
- 输出对比: ✅ PASS
- 无需修改任何 Python/C++ 源代码
