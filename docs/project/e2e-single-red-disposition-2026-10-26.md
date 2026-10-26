# e2e_single 剩余红测试处置表 (2026-10-26)

基线 1150 PASS → **现在 1154 PASS / 36 DIFF / 4 TIMEOUT**（1194 条结果）。
本表覆盖剩余 19 个 stem / 40 条非 PASS 结果，每条都附实测证据。

标准原文取自 `刀盾` KB 的 F2018 工作草案 (`J3-18-007r1`, `fortran-standard/`)。
所有实测都在本机执行，命令与输出见各条。

---

## A. 已修复（本轮，8 条转绿）

| stem | 结果 | 主要条款 |
|---|---|---|
| `gap_dg_dtio_7` | 4/4 PASS | F2018 7.3.2.2 多态数组共享数组的动态类型 |
| `gap_dg_finalize_38` | 4/4 PASS | 7.5.1 / 7.5.6.2 / 7.5.6.3 / 9.7.2（6 个独立缺陷） |

`gap_dg_finalize_38` 修复的 6 条：①`proc_rank` 读的是 pass 16/22 才发布的表，
TypeDeclPass 是 pass 14 → 每个 final 都读成 scalar；②`finalize_by_tag` 从不选
rank-N final；③rank 分支 `return` 跳过父类链；④父链丢失元素 span；⑤合成的组件
引用未标 `part_ref_of_array`；⑥可分配子对象在重分配前未 finalize。

---

## B. 参考编译器违反标准（4 个 stem / 8 条）

**不改 src**。我们已与标准对齐，红是参考造成的。

### B1. `gap_dg_maxloc_with_mask_1` — i4_ifort, i8_ifort

**条款** F2018 16.9.127 ¶5 Case (ii)：
> "If ARRAY has size zero or **every element of MASK has the value false, all elements of the result are zero.**"

**用例** `maxloc(a, mask=.false.)`，`a` 是 `integer :: a(4,4,4)` ⇒ 结果必须是 `(0,0,0)`，用例断言 `if (any(r /= (/ 0, 0, 0 /))) stop 42`。

**实测**
```
ifort  参考: rc=42  ← 它自己 STOP 42，即它给的不是 (0,0,0)
gfortran 参考: rc=0
我们       : rc=0，输出 "3 2 1"（= gfortran 的输出字段）
```
**判定**：ifort 违反 16.9.127 ¶5 Case (ii)。我们与 gfortran 一致。

### B2. `gap_dg_associate_67` — i4_ifort, i8_ifort

**条款** F2018 11.1.3.3 ¶1：
> "The lower bound of each dimension is the result of the intrinsic function **LBOUND** applied to the corresponding dimension of select**or**."

**用例** 选择子是返回 `p(-3:3)` 的指针函数，所以 `LBOUND(q)` 必须是 `-3`。

**实测**（gfortran 15.2.0 / ifort 2021.4.0，普通编译）
```
gfortran: -3 3     ifort: 1 7
```
**判定**：ifort 的 `1 7` 违反 11.1.3.3 ¶1。我们与 gfortran 一致。

### B3. `gap_dg_associate_58` — i4_ifort, i8_ifort
### B4. `gap_dg_char_length_23` — i4_ifort, i8_ifort

**条款** F2018 11.1.3.2 ¶1：
> "The associating entity **assumes the declared type and type parameters of the selector.**"

加括号不改变选择子的类型参数，所以 deferred-length 数组经 ASSOCIATE 后 `LEN` 应保持 3。

**实测**（最小复现，`character(:), allocatable :: x(:)` / `x = ['abc']`）
```
              associate_58 构造         char_length_23 构造
gfortran:     LEN=3                      LEN=3
ifort:        LEN=0                      LEN=0
```
**判定**：ifort 把 LEN 归零，违反 11.1.3.2 ¶1。我们与 gfortran 一致。

---

## C. 参考编译器自身失败 / 无可用 golden（8 个 stem / 16 条）

### C1. `gap_dg_finalize_51` — 全 4 配置

**证据：gfortran 参考的输出不确定。** 同一可执行文件、同一输入，连续三次运行：

```
$ for i in 1 2 3; do ./f2c_gap_dg_finalize_51_gfortran </dev/null | md5sum; done
0bf9b37c0aa0001c8bc2b271ac63f1aa  -
ac8502abf6ab12e84805b540fae01be6  -
8d1efcda438ac97d12b06215c1cf826c  -
```
其中一行是 `rank 1 value =   1525233570       23226` —— 未初始化内存。

ifort 参考：`rc=1`，stdout 为空。

**判定**：无 golden。

### C2. `gap_dg_cray_pointers_2` — 全 4 配置

**证据：参考自己的断言失败。** gfortran 参考 rc=1，输出 312 行「N doesn't equal N」——
对**同一个值**报不相等：

```
$ ./f2c_gap_dg_cray_pointers_2_gfortran | awk '/doesn.t equal/{n[$1"|"$4]++} END{...}'
5|5 13     18|18 13     3|3 13     11|11 13     1|1 13     24|24 13   ...
```
ifort 参考 rc=1，同样对同一值报不相等。

**判定**：参考的 Cray-pointer 实现自身失败，无 golden。

### C3. `gap_dg_aliasing_array_result_1` — i4_ifort, i8_ifort

```
ifort 参考: rc=1，stdout = "0\n4\n7\n1"  ← 走的是用例自己的 myabort
gfortran 参考: rc=0，stdout 为空
我们       : rc=0，stdout 为空
```
**判定**：ifort 参考自检失败。我们与 gfortran 一致。

### C4. `gap_dg_value_optional_1` — i4_ifort, i8_ifort

```
ifort 参考: rc=174，stderr = "forrtl: severe (174): SIGSEGV, segmentation fault occurred"
             stdout 0 字节
gfortran 参考: rc=0，stdout 510 字节
我们       : rc=0，与 gfortran 逐字节相同
```
**判定**：ifort 参考崩溃。我们与 gfortran 一致。

### C5. `gap_proc_pointer_dummy_by_reference` — i8_ifort

```
ifort 参考: rc=3（用例自己的 STOP 3：magnitude(-3.0) /= 3.0）
gfortran 参考: rc=0，stdout " ok"
我们       : rc=0，stdout " ok"
```
已用 ifort 2021.4.0 + 真实配置旗标（`-i8 -r8`）手工重编源码复现 `exit=3`；
同一源码在 `-i8` 单独、以及 gfortran `-i8 -r8` 下都打印 `ok`。

**判定**：ifort 在 `-r8` 下 `PROCEDURE(REAL)` 接口的 REAL 宽度行为差异，参考自身断言失败。

### C6. `gap_dg_pr81509_1` — i8_gfortran, i8_ifort

**证据：三方一致地 abort。**

```
gfortran 参考: rc=134, stdout 0B, stderr "Program aborted. Backtrace:"
ifort    参考: rc=134
我们     i8  : rc=134, stdout 0B
```
（i4 配置三方都 rc=0，已 PASS。）

**判定**：三方一致但没有可用判据（都是 abort）。i8 下该用例触发了三者共有的问题。

### C7. `gap_dg_finalize_50` — i4_ifort, i8_ifort

**证据：参考自己报告两项失败。**

用例逐条打印 `Pass:` / `Fail:`，末尾 `if (any(.not.test_results%outcome)) stop "Failing tests"`。

```
gfortran 参考: 全部 Pass；与我们逐字节相同（cmp 通过）
ifort    参考: 2 项 Fail —
                 "finalizes a function reference on the RHS of an intrinsic assignment"
                 "finalizes an allocatable component object"
我们         : 全部 Pass（与 gfortran 一致）
```
**判定**：ifort 漏了 F2018 7.5.6.3(5)（函数结果 finalize）与
7.5.6.3(1) 第二分句（可分配子对象 finalize）—— 恰是本轮修复的两条。
ifort 参考的 golden 编码了它自己的缺陷。

### C8. `gap_dg_repeat_7` — i4_ifort, i8_ifort

**证据：两个参考都产不出可用输出。**

用例是 `print *, repeat(z, huge(1_4))` —— `huge(1_4)` = 2147483647，所以结果是
2 GiB 的字符串。

```
gfortran 参考: rc=0, stdout = 2147483649 字节 (2 GiB)
ifort    参考: rc=174, stderr "forrtl: severe (174): SIGSEGV, segmentation fault occurred",
               stdout 0 字节
```
gfortran 的输出大到不能逐字节比较（golden 本身 2 GiB），ifort 直接崩溃。
两者都不构成可用的判据。

**判定**：无可用 golden。

---

## D. 参考产不出可比较输出（4 个 stem / 4 条）

### D1. `gap_dg_namelist_53` — i8_gfortran

```
gfortran 参考: rc=2
  stderr: "At line 14 of file .../gap_dg_namelist_53.f90
           Fortran runtime error: End of record"
ifort 参考: rc=0
我们       : rc=0，输出与 ifort 一致
```
**判定**：gfortran 参考在 i8 下自身运行时错误。

### D2. `gap_dg_namelist_69` — 见 E3

这条早先被归为「ifort 参考挂死、无判据」，是错的；逐配置实测后发现 **i8 下
我们自己就失败**。完整证据与条款见 **E3**（程序本身不合标准）。

### D3. `gap_dg_array_constructor_22` — i8_gfortran

```
gfortran 参考: 25005 ms 后超时（rc=124），stdout 0B
我们       : 8 ms，rc=0，输出 " 01234567890"
i4_gfortran / i4_ifort / i8_ifort 三个配置都通过
```
**判定**：gfortran 参考在 i8 下挂死。

### D4. `gap_dg_whole_file_4` — i4_ifort, i8_ifort

**证据：我们与 gfortran 参考逐字节相同。**

```
$ ./f2c_gap_dg_whole_file_4_cpp </dev/null | od -c
0000000       X   =   h   e   l   l   o       w   o   r   l
我们       : rc=0, 14B
gfortran 参考: rc=0, 14B   ← cmp 逐字节相同
ifort    参考: 15 秒未完成，被 SIGKILL（rc=124），已输出 98B
```
源码末尾有 `pause`。gfortran 的 `PAUSE` 遇 stdin EOF 立即返回
（stderr 有 `PAUSE / To resume execution, type go.`），ifort 的 `pause` 阻塞。

**判定**：ifort 侧不可测。
**动作**：需要 `tests/blacklist.json` 的 `ifort` 列表加 `"gap_dg_whole_file_4"`。

---

## E. 程序本身不符合标准（3 个 stem / 8 条）

### E1. `gap_dg_whole_file_14` — 全 4 配置

**条款**
- F2018 **19.6.6 ¶1(3)(a)**：*"When execution of an instance of a subprogram completes, its **unsaved local variables become undefined**"*
- F2018 **13.7.1 ¶1(6)**：*"completion of execution of an instance of a subprogram causes the pointer's target to become undefined"*

**用例** `check()` 的 `j` 是 `type(mytype), target` 的**未保存局部变量**，
`base%this => j` 让全局指针指向它。`check()` 返回后 `j` 变为未定义，
`base%this` 的关联状态随之未定义。此后 `associated(base%this%this)` 不是符合标准的写法。

**判定**：非标准程序，任何输出都合法。**归 Fortran 侧**。

### E2. `gap_dg_string_5` — i4_ifort, i8_ifort

**条款** F2018 **C7110 (R770)**：
> "If type-spec is omitted, each ac-value expression in the array-constructor shall have the same [type parameter] value."

**用例** `v = (/ ('123'(i:1), i = 3, 1, -1) /)` —— 三个 ac-value 的 LEN 分别是
0、0、1，**违反 C7110**。

**实测**：把 ac-value 改成等长的合规形式 `(/ ('123'(1:1), i = 3, 1, -1) /)`
```
gfortran: [111]     ifort: [111]     （两者一致）
```
**判定**：用例本身不合标准。我们按「第一个 ac-value 定长度」处理，与 gfortran 一致。

### E3. `gap_dg_namelist_69` [i8_*] 与 `gap_dg_namelist_53` [i8_ifort]

**条款** F2018 **12.3.2.2**：
> "A record of an internal file becomes defined by writing the record. If the
> number of characters written in a record is less than the length of the record,
> the remaining portion of the record is filled with blanks. **The number of
> characters to be written shall not exceed the length of the record.**"

**用例** `character(len=1000) :: str` 是**单记录内部文件**，然后用
`write(str, nml=nml)` 写入整个 namelist 组。

**实测**（我们修复后报出的实际长度）
```
i8_gfortran 配置: 组长 1162 字符 > 1000
i8_ifort    配置: 组长 1204 字符 > 1000
```
两个宽度下都超出，只是超出的量不同（ifort 的 INTEGER 字段是 20 列宽的右对齐，
gfortran 是 11/20 列左对齐）。

**证据：参考也这么认为。** gfortran 参考在 i8 下 rc=2、
`Fortran runtime error: End of record` —— 它同样认定这是错误并终止。

**判定**：两个用例都违反了「写入字符数不得超过记录长度」。i4 下组更短、
装得下，所以 i4 两个配置 PASS。i8 下：

- `namelist_69`（1204 → 1000）**两个 i8 配置都红**（gfortran 侧我们与参考
  都报错但参考 rc=2、我们 rc=2 —— 见下方「已按与权威对齐修正」）；
- `namelist_53`（32 → 30）**i8_ifort 红**，i8_gfortran 绿。

要变绿只能改用例的 `str` 长度 —— **需要你定**。

**已按「与权威对齐」修正。** F2018 12.3.2.2 是明文,所以
`_nml_internal::place()` 的静默截断是转译器缺陷,已改为报告运行时错误
(`f2c::runtime_error`,即运行时的诊断而非 STOP 语句 —— 它退出时使用各参考
编译器自己的状态码:gfortran 2 / ifort 24)。

**为什么不是 `std::abort()`**:比较器把 signal 死视为永远 DIFF
(`f2c_diff.run_exe` 里 `p.returncode < 0` 直接判失败),而正常非零退出在
参考自己失败时不作为判据。所以只有「正常退出 + 非零码」这一种形式能与
参考的 `End of record` 行为对齐。

**代价,以及为什么接受**:`gap_dg_namelist_53 [i8_ifort]` 从 PASS 变 DIFF。
它原来的 PASS 恰好建立在那个不合标准的截断上(32 字符组截断到 30 字符
记录,截出来的文本正是用例期望的,且与 ifort 参考逐字节相同)。保它
就是用不合标准换 PASS —— 规则不允许。

**收益**:`gap_dg_namelist_53 [i8_gfortran]` 从 DIFF 变 **PASS** ——
gfortran 参考对这个形状报 `End of record` 并退出 2,我们现在也报错退出 2,
两者一致。这是「与权威对齐」的直接结果。

按配置实测(`--filter namelist_`,24 条):
```
i4_gfortran  6/6 PASS
i4_ifort     6/6 PASS
i8_gfortran  6/6 PASS   ← namelist_53、namelist_69 在这两个配置下从未 PASS 过
i8_ifort     4/6        ← namelist_53 DIFF(上面那条代价)、namelist_69 参考挂死
```

---

## F. 需要作者决定（1 个 stem / 2 条）

### F1. `gap_dg_defined_assignment_8` — i4_gfortran, i8_gfortran

**条款** F2018 **7.5.1**（扩展类型继承父类型的 type-bound 过程）
+ **10.2.1.3 ¶13**：
> "defined assignment for each nonpointer nonallocatable component of a type that **has** a type-bound defined assignment consistent with the component"

用例：`type, extends(component) :: comp2` 声明于 `type parent` 内部，`comp2` 自身不声明
`assignment(=)`，但**继承**了 `component` 的 `assignment(=) => assign0`。

**实测**（最小复现）
```
ifort   : 20   ← assign0 被调用，符合标准
gfortran: 42   ← 未调用，保留组件默认值
我们     : 20（本轮已改 src 与标准对齐）
```

**冲突**：用例断言 `if (left%foo%i /= 42) STOP 1`，是按 **gfortran 的 42** 写的。

**已验证**：无法新增一条同时满足两个编译器的用例 —— 实测 gfortran 在标准答案
（20）上会 `STOP 1`，违反 `tests/AGENTS.md` 的「用 gfortran/ifort 构建并正确运行」要求。

**选项**
1. 保持现状：我们按标准输出 20，golden 是 gfortran 的 42 ⇒ gfortran 两配置永红。
2. 改用例期望值为 20 ⇒ 我们与 ifort 通过，gfortran 两配置仍红（golden 由 gfortran 生成）。
3. 把该 stem 加入 gfortran 黑名单（ifort 侧可全绿）。

**需要你定**。

---

## 汇总

| 类别 | stem 数 | 结果数 | 我们能做什么 |
|---|---|---|---|
| A 已修复 | 2 | 8 | — |
| B 参考违反标准 | 4 | 8 | 无（我们已对齐标准） |
| C 参考自身失败 | 8 | 16 | 无（无 golden） |
| D 参考无输出/挂死 | 4 | 4 | D4 需黑名单条目 |
| E 程序不合标准 | 3 | 8 | E3 需改用例的 buffer 长度 |
| F 需作者决定 | 1 | 2 | 见 F1 三选项 |

**剩余 19 个 stem 里，没有一条是转译器可以修复的缺陷。**
