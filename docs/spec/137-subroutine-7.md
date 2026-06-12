# 交替返回参数多标签 (subroutine_7)

## 概述

`test/subroutine_7.f` 测试子程序交替返回（alternate return）带多个 `*` 参数的场景。该案例验证了：
- `subroutine sub(num1, *, num2, *)` — 两个交替返回标签 + 普通参数
- `call sub(i, *10, 1, *20)` — 主程序调用指定多个交替返回目标
- `RETURN 1` / `RETURN 2` / `RETURN 3` — 返回到不同标签
- `RETURN 0` / `RETURN` — 正常返回
- 交替返回与普通参数混合使用

## 状态

- Fortran 编译: ✅ PASS
- C++ 转换: ✅ PASS
- C++ 编译: ✅ PASS
- 输出对比: ✅ PASS

## 说明

该案例此前标记为 C++ 编译失败。交替返回功能已在之前处理 `alternate_return_3labels`、`alternate_return_mixed` 和 `alternate_return_save` 等案例时实现。`subroutine_7` 在现有代码基础上可直接通过，无需额外修改。

## 文件变更

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | `subroutine_7` 从 build 移至 PASS，统计表更新 |
