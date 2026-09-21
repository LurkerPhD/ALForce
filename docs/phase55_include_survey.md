> **STATUS: v1-era reference document.**
> Recovered from branch `module_unify` (it is not on this branch). Written against
> R18 `435bec23`; the code it describes (`src/passes/module_use_pass.py`) is
> byte-identical to this branch's, so its line numbers were **re-verified against
> `module_unify_v2` on 2026-09-12** and still hold.
> Informational (Phase 5.5 include trimming / PCH). Its claim that MYSTRAN
> PCH is a no-op is now out of date: the (since-deleted) MYSTRAN builder did
> emit target_precompile_headers. The protocol-driven builder that replaced
> it does not, so PCH is again unbuilt. Per-i4/i8 PCH configs are still not done.

# Phase 5.5.1 测绘：运行时头使用率（只读）

> 基于 R18 `all_pass`。语料：`build_mystran.09010217/cpp_candidates`（1965 个生成 TU）。

## 事实

1. **生成 TU 只直接 include 两个运行时头**：
   ```
   3928  #include "runtime/common.h"     (== 2 × 1965; 每个 TU 一处 + 头内)
   3928  #include "runtime/abi_mangle.h"
   ```
   其余运行时头**从不被生成代码直接 include**，全靠 `common.h` 传递带入。

2. **`common.h` 强制 include 列表**（唯一载荷源）：
   - 第 382–393：`f2c_implied_do.h`、`f2c_data.h`、`f2c_ptr_array.h`、`f2c_scalar_ptr.h`、`intrinsics.h`、`fortran_descriptor.h`
   - 第 697–705：`array.h`、`array_intrinsics.h`、`unit_manager.h`、`fortran_string.h`、`write.h`、`io.h`、`common_manager.h`、`namelist.h`、`stop.h`
   - 合计 ≈ **15,900 行**，每 TU 预处理展开 **166,977 行**。

3. **符号引用扫描（粗筛，有噪声）**：按"TU 是否提及该头定义的符号"统计，呈长尾——多数头只被少数 TU 用到：

   | 头 | 引用 TU 数 | 占比 |
   |---|---|---|
   | common_manager.h / f2c_data.h | 1 | 0.1% |
   | unit_manager.h | 3 | 0.2% |
   | stop.h | 7 | 0.4% |
   | f2c_implied_do.h | 10 | 0.5% |
   | array_intrinsics_v2.h | 48 | 2.4% |
   | namelist.h | 61 | 3.1% |
   | intrinsics.h | 88 | 4.5% |
   | f2c_ptr_array.h | 178 | 9.1% |
   | io.h | 193 | 9.8% |
   | array_v2.h | 223 | 11.3% |
   | write.h | 515 | 26.2% |
   | common.h / fortran_descriptor.h / fortran_string.h | 603–664 | ~31–34% |

   ⚠️ **噪声警示**：`abi_mangle.h`、`array.h`、`array_intrinsics.h`、`f2c_scalar_ptr.h` 报 0%，但 `abi_mangle.h` 明明被每个 TU include —— 故"0%"是符号抽取遗漏，**不能当作"未使用"**。此表只可用于**排序方向**，不可作为裁剪依据。

4. **裁剪的确切形状**：语料从不直接 include 这些头 → `common.h` 一旦不再强制带入，必须由**发射器按 TU 特性发出对应 `#include`**（改 `src/cpp_ir/emitter.py`），否则编译失败。这正是 5.5.2 的改动面。

## 结论对 5.5 的影响

- 杠杆集中在 `common.h` 一个文件的两个 include 块。
- 但"裁剪"= 让**发射器**按需发 include + `common.h` 保留最小公共集 —— 改动面含 `src/cpp_ir/emitter.py`，非纯 runtime 头手术。
- 真正的"该头是否需要"必须由**实现后编译验证**得出（红测试 = 裁剪后全量 e2e 0 FAIL/0 DIFF），粗筛表不足为凭。
- 属性：**尽力而为**，非验收项（用户：编译时间无所谓）；唯一硬约束是不引入正确性/性能回归。
