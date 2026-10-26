# e2e_single 剩余红测试处置表 (2026-10-26)

基线：1194 条结果，**1152 PASS / 38 DIFF / 4 TIMEOUT**。
本表覆盖 21 个 stem / 41 条非 PASS 结果。
判据：同一配置下 `f2c_<stem>_cpp` 对 `f2c_<stem>_<reference>` 的 stdout + 退出码。

标准原文取自 `刀盾` KB 的 F2018 工作草案 (`J3-18-007r1`, `fortran-standard/`)。

---

## A. 已修复（本轮，8 条转绿）

| stem | 结果 | 机制 |
|---|---|---|
| `dtio_7` | 4/4 PASS | 多态数组元素共享**数组的**动态类型 (F2018 7.3.2.2)。`flat_elem(i)` 返回声明类型的引用，`make_class_desc_tagged` 据此打标；新增 `flat_elem_desc(i)` 用数组的 tag。 |
| `finalize_38` | ifort 2/2 转绿 | 三个独立缺陷：①`proc_rank` 读的是 pass 16/22 才有的表，而 TypeDeclPass 是 pass 14 → 每个 final 都读成 scalar；②`finalize_by_tag` 从不选 rank-N final (7.5.6.2(1)(1) 要求 rank 优先)；③rank 分支 `return true` 跳过父类链 (7.5.6.2(2)(3) 是串联)。 |

---

## B. 我们的缺陷，未修（2 条）

### B1. `finalize_38` [i4_gfortran, i8_gfortran]

卡在 off=160：`MyClassArray = constructor2(...)` 期望 4 次 finalization，实得 1 次。

根因：`src/hir/finalize.py` 的 `finalization_actions` 对 **rank > 0 的实体跳过所有组件**（含父组件）：

```python
if rank:
    continue   # "The element-wise walk such an entity needs is not implemented"
```

这是代码里已有的、明确记载的落地缺口。补齐它需要 lowering 能生成「父组件在整个数组上的视图」并建描述符 —— 改动横跨 `finalize.py` / `final_hir.py` / 描述符构造。

### B2. `gap_dg_whole_file_14` [全 4 配置]

我们打印 `associated(base%this%this)` = `F`，两个参考都打印 `T`。

根因：非标准程序。`check()` 的 `j` 是未保存局部变量，子程序返回后按 **F2018 19.6.6 ¶1(3)(a)** 变为未定义；`base%this` 指向它，按 **13.7.1 ¶1(6)** 其关联状态也随之未定义。对一个关联状态未定义的指针求 `ASSOCIATED` 不是符合标准的程序，任何结果都合法。

**建议**：归 Fortran 侧，不改 src。

---

## C. 参考编译器违反标准（5 个 stem / 12 条）

**这类不改 src**。按 `AGENTS.md`「转译器与权威对齐」，我们已站在标准一侧。

| stem | 配置 | 条款 | 标准要求 | 谁错 |
|---|---|---|---|---|
| `maxloc_with_mask_1` | i4/i8_ifort | **16.9.127 ¶5 Case(ii)**：*"If ARRAY has size zero or every element of MASK has the value false, all elements of the result are zero"* | `mask=.false.` → `(0,0,0)` | ifort（它 `STOP 42`） |
| `associate_67` | i4/i8_ifort | **11.1.3.3 ¶1**：*"The lower bound of each dimension is the result of LBOUND applied to the corresponding dimension of selector"* | 选择子 `p(-3:3)` → `lbound=-3` | ifort（给 `1 7`） |
| `associate_58` | i4/i8_ifort | **11.1.3.2 ¶1**：*"The associating entity assumes the declared type and type parameters of the selector"* | `LEN(z)=3` | ifort（给 `0`） |
| `char_length_23` | i4/i8_ifort | 同上 | `LEN(y)=3` | ifort（给 `0`） |
| `defined_assignment_8` | i4/i8_ifort | **10.2.1.3 ¶13**：*"defined assignment for each nonpointer nonallocatable component of a type that has a type-bound defined assignment consistent with the component"* | `comp2` 继承 `assignment(=)` → `i=20` | ifort（它 rc=1，给 `20`… 见注） |

> `defined_assignment_8` 注：ifort 输出 `20` 后 `STOP 1` —— 用例自身的断言按 gfortran 的 `42` 写的。按 10.2.1.3 ¶13，**ifort 的 `20` 才是标准的答案**，gfortran 和我们都不对。但 golden 编码的是 `42`。
> 这一条比其它几条更麻烦：要按标准变绿，得同时改 src 和用例的期望值。**需要你定**。

---

## D. 参考编译器自身失败 / 无可用 golden（6 个 stem / 13 条）

| stem | 配置 | 证据 |
|---|---|---|
| `finalize_51` | 全 4 | gfortran 参考**每次运行输出都不同**（三次跑出三组不同的未初始化值：`644064816/24259`、`-1679189603/25591`、`-664275526/23504`）；ifort 参考 rc=1 |
| `cray_pointers_2` | 全 4 | gfortran 参考自检报 **313 行**失败（rc=1）；ifort 参考报 `1 != -1` |
| `aliasing_array_result_1` | i4/i8_ifort | ifort 参考 rc=1，走的是用例自身的 `myabort` |
| `value_optional_1` | i4/i8_ifort | ifort 参考 rc=174 (SIGSEGV)，stdout 为空 |
| `proc_pointer_dummy_by_reference` | i8_ifort | ifort 参考 rc=3。已用 ifort 2021.4.0 + 真实配置旗标 (`-i8 -r8`) 手工重编复现 |
| `pr81509_1` | i8_* | gfortran、ifort、我们**三者都 abort，rc 均 134**，stdout 相同 —— 三者一致，但都是 abort，没有可用判据 |

---

## E. 参考产不出可比较输出（3 个 stem / 5 条）

| stem | 配置 | 证据 |
|---|---|---|
| `namelist_53` | i8_gfortran | gfortran 参考 rc=2，`Fortran runtime error: End of record` |
| `namelist_69` | i8_ifort | ifort 参考超时 (>20s) |
| `array_constructor_22` | i8_gfortran | gfortran 参考超时 (>10s) |

---

## F. 用例程序本身不符合标准（1 个 stem / 2 条）

| stem | 配置 | 条款 |
|---|---|---|
| `string_5` | i4/i8_ifort | **C7110 (R770)**：*"If type-spec is omitted, each ac-value expression in the array-constructor shall have the same [type parameter] value"*。`(/ ('123'(i:1), i=3,1,-1) /)` 的 ac-value 长度分别是 0、0、1 —— 违反 C7110。 |

我们与 gfortran 一致（都按「第一个 ac-value 定长度」处理），符合标准的等价形式：

```fortran
v = (/ ('123'(1:1), i = 3, 1, -1) /)   ! 三个长度都是 1
```
两个编译器都输出 `111`。

---

## G. 需要移出红集（1 个 stem / 2 条）

| stem | 配置 | 原因 |
|---|---|---|
| `whole_file_4` | i4/i8_ifort | 源码末尾有 `pause`。gfortran 的 `PAUSE` 遇 stdin EOF 立即返回（rc=0，stderr 有 `PAUSE / To resume execution, type go.`）；ifort 的 `pause` 阻塞到超时（rc=124）。 |

**要你操作**：`tests/blacklist.json` 的 `ifort` 列表加一行
```json
"gap_dg_whole_file_4",
```
（该文件被 `.claude/settings.json` 的 deny 规则保护，我无法编辑。）

---

## 汇总

| 类别 | stem 数 | 结果数 |
|---|---|---|
| A 已修复 | 2 (dtio_7 + finalize_38 的一半) | 8 |
| B 我们的缺陷，未修 | 2 | 4 |
| C 参考违反标准 | 5 | 12 |
| D 参考自身失败 | 6 | 13 |
| E 参考无输出 | 3 | 5 |
| F 用例不合标准 | 1 | 2 |
| G 待移出 | 1 | 2 |

可动的是 **B1**（`finalize_38` 剩余 2 条）和 **C 里的 `defined_assignment_8`**（需要同时改用例期望值）。
