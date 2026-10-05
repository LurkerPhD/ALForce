> **STATUS: v1-era reference document.**
> Recovered from branch `module_unify` (it is not on this branch). Written against
> R18 `435bec23`; the code it describes (`src/passes/module_use_pass.py`) is
> byte-identical to this branch's, so its line numbers were **re-verified against
> `module_unify_v2` on 2026-09-12** and still hold.
> Spec for v1's Phase 2 (PARAMETER scope). Partly superseded: this branch
> already emits PARAMETER as a program-unit-scoped constexpr (0c1d72aa),
> without v1's f2c_arg mechanism. Verify against current code before use.

# Phase 2 规格：PARAMETER 语义模型（非 module→单元内 constexpr；module→文件级 constexpr）

> 基于 R18 `all_pass`（435bec23）。目标模型由用户指定；本文件固化**已证实的缺陷**、**参考实现**与**实现路线**。

## 1. 当前行为（R18）与已证实的正确性缺陷

R18 把**所有** PARAMETER 发射为**文件级可变 static**（`_build_param_globals`，`src/passes/lower_to_cppir.py:946`）：

```cpp
static f2c_integer n = 10;
static f2c_real alpha = 2.5;
```

**🔴 真实正确性缺陷（已复现）**：同一文件、两个不同程序单元中的同名 PARAMETER 会**合并**，后者覆盖前者。

```fortran
program param_collide
  call sub_a()   ! K = 5
  call sub_b()   ! K = 99
contains
  subroutine sub_a(); integer, parameter :: K = 5;  write(6,'(a,i3)') 'A=',K; end subroutine
  subroutine sub_b(); integer, parameter :: K = 99; write(6,'(a,i3)') 'B=',K; end subroutine
end program
```
- gfortran：`A=  5` / `B= 99` ✔
- R18 C++：`A=  5` / `B=  5` ❌（只发了一个 `static f2c_integer k = 5;`，sub_b 的 K 被丢弃）

Fortran 中 PARAMETER 是**程序单元作用域**（F2018 19.3.1，无链接符号）；alforce 折叠为文件级 → 静默取错值。
**Phase 2 的单元内 constexpr 模型恰好根治此缺陷**（每个单元内的常量只在其作用域可见，不再碰撞）。

红测试（已备，暂存 `$CLAUDE_JOB_DIR/tmp/phase2_tests/`）：
- `param_collide.f90` —— **行为**红测试（stdout diff，直接抓碰撞 bug）
- `param_constexpr.f90` —— **结构**红测试（`CODEGEN_CHECK` + `CHECK: HAS constexpr` / `NOT static`）

## 2. 目标模型（用户指定）

| PARAMETER 声明位置 | 发射 |
|---|---|
| **非 module**（program / subroutine / function 内） | **该单元内的 `constexpr`** |
| **module** | **文件级 `constexpr`**（module 是编译单元，其实体共享） |

编译期常量、无链接符号、每次读取即折叠。**不需要任何改名机制**（同名各在自己作用域）。

## 3. 参考实现（`906fe54b`，已被 `e96657df` 撤销）

**形式正确、结构错误**：
- constexpr 门控：`_is_literal_constant_text(pinit)`（字面量正则）+ 非 `CppArrayType`/`CppStringType` + 初值为常量表达式。`CppGlobalVar` 增 `is_constexpr_def`。见 diff。
- ABI 取址：`call_hir.py:_build_call_args` 对 `is_parameter and not is_array` 置 `is_const_lvalue=True` → 走 `f2c_arg(name)`（const_cast 取常量自身地址，与 gfortran 传常量实际参数一致，实测 24 指令，与可变形态相同）。

**被撤销原因（务必避免）**：
1. **把单元内 PARAMETER 也提到文件级** → 扰动发射符号集 → 全程序布局位移 → MYSTRAN **+5s**（54.6s vs 47.4s）。正确结构是**单元内**。
2. 继承了 R19-F1 的**按声明者改名** → 改名本身（而非对象形式）挪动了布局。正确模型**无需改名**。
3. 另两个被证伪的做法（勿重蹈）：值处内联字面量（gcc 已折叠/hoist，收益~0，反致全展开）；`f2c_arg(<literal>)`（每次调用物化栈临时，35 指令 vs 24）。

## 4. 实现路线（待做）

1. **贯穿单元作用域**：`ParamCollectPass` 目前产出的 `ctx.param_globals` 条目为 `(name, cpp_type, init_str, source_file, cpp_name)`，**不含声明单元**。需增一列（声明单元名/kind），使 `_build_param_globals` 能区分 module vs 非 module。
2. `_build_param_globals`：**只**发射 module 的 PARAMETER（文件级 constexpr）；非 module 的不再在此发射。
3. **单元体内发射**：在 `_lower_unit_main_body`（2262）/ 相应单元体入口，把该单元的非 module PARAMETER 作为**单元内 `constexpr`** 发射（作用域 = 该单元/其 CONTAINS 子树）。
4. **constexpr 门控**（复用 `906fe54b`）：字面量 + 非数组/CHARACTER/COMPLEX/LOGICAL + 初值为常量表达式；否则保留对象形式。
5. **ABI 取址**（复用 `call_hir` 钩子）：`f2c_arg(name)`。
6. **红测试转绿**：`param_collide`（行为）+ `param_constexpr`（结构）。
7. **验收**：全量 e2e 0 FAIL/0 DIFF；门禁 4/4；MYSTRAN **≤ R18 锚点**（同源重建、交替测量，盯紧布局位移风险）。

## 5. 风险

- **布局位移**：任何改变发射符号集/命名/位置的改动都可能使 MYSTRAN 布局位移、性能回退（历史 3 次）。**必须**同源重建 A/B、交替测量；回退则删 commit。
- **跨文件 ABI**：非 module PARAMETER 从不跨文件，单元内发射安全；module PARAMETER 保持文件级可见（跨 TU 的 USE 走 `external_module_param_literal` 内联）。
- 单元体发射点需覆盖 program / subroutine / function / block-data，且注意 CONTAINS 子程序对宿主单元 PARAMETER 的可见性（host association）。
