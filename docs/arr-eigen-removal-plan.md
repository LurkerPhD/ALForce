# arr 视图访问加速规格 (perf-arr-inline 分支)

> ## ⛔ 2026-09-27：本档已过时，两个中心论断都被实测推翻，勿据其决策
>
> 1. **「不需要去 Eigen」不再成立。** Eigen 已从 `src/runtime/` 完整移除
>    （2026-09-27；`src/runtime/eigen3/` 318 个文件删除，数组存储改为
>    `std::vector<T>`，MATMUL 走 `src/runtime/array_intrinsics_v2.h` 的
>    可移植内核）。
> 2. **「Eigen 保留时 owning 局部 arr 也快（1128 vs 1120ms）」反了。** 更干净
>    的测量给出相反方向：`std::vector` 成员 **4.40ms** vs `Eigen::Matrix` 成员
>    **11.03ms** —— vector 快 **2.5×**。本节下面那句"对象含 Eigen → g++ ..."
>    的机制描述因此是**错的**。
>
> 保留原文仅供追溯当年结论是怎么得出的。

> 2026-09-05。**范围已缩小**：实验证明 `arr.data()` 拷到局部裸指针后访问
> = 137ms(1.40x)，Eigen 无需移除。真正慢的是 operator() 视图路径。
> 本档从"arr 去 Eigen 重构"降级为"codegen 视图访问优化 + 残留项"。

## ⚡ 2026-09-05 关键降级(先读)

`arr.data()` 裸访问实验(exp_dataptr.cpp) = **137ms**，与单指针 arr2/mini_view
相同，**且 Eigen 保留**。owning 局部 arr 热循环也快(1128 vs 1120ms vector)。
→ **不需要去 Eigen**。修复落在 **codegen/emitter**：数组访问 lowering 对
视图(假定形数组参数)在循环内先 `auto* d = x.data();` 再 `d[idx]` 访问，
跳过 operator() 的每访问守卫。见 memory/gmmats-view-eigen-member-poison-experiment.md。

背景:为什么视图慢(实验确证)

## 背景:为什么视图慢(实验确证)

见 `memory/gmmats-view-eigen-member-poison-experiment.md`。核心 A/B(同生成代码,
只换 a/b/c 视图类型, 10M 次 GMMATS 调用):

| 类型 | 时间 | 说明 |
|---|---|---|
| 真实 `f2c::arr<real,1>`(Eigen `_data`) | ~199ms | 2.04x |
| `mini_view<T>`(仅 `T* _p`) | ~136ms | 裸指针速度 |
| `mv2`(+`std::array` 成员) | ~136ms | 纯内联成员不毒 |
| `mv3`(+Eigen 成员) | ~275ms | Eigen 成员+构造 |
| `std::vector` 成员 | ~313ms | 任何堆指针成员都毒 |

**结论**: `-fno-strict-aliasing` 下 g++ 无法证明 `*_view_ptr` 写(数组数据)
不 alias 对象内的堆指针成员(Eigen::Matrix 含内部指针)。对象含 Eigen → g++
每次 `operator()` 重读 `_view_ptr`/`_lb` + 保留守卫测试 → 内层每迭代多 ~9 条
指令, C(ij) 无法寄存器化。**任何堆指针成员都毒, 只有纯内联成员或单裸指针快。**

## 重构目标设计

`f2c::arr<T,N>` 数据成员从:
```cpp
Storage _data;             // Eigen::Matrix<T,Dyn,1> 或 std::vector<T>
T* _view_ptr = nullptr;    // 非空 = 视图
```
改为**单裸指针 + 拥有标志**(已用 `arr2` 实验验证 = 135.7ms):
```cpp
T* _p = nullptr;   // 数据: owning 时指向自分配 new[] 堆; view 时指向外部
bool _owns = false;
```
- owning 构造(现 `_data.resize(s)` 路径) → `_p = new T[s]; _owns = true;`
- 视图构造(现 `_view_ptr = src` 路径) → `_p = src; _owns = false;`
- `operator()` / `operator[]` / `data()` / `fill` / 拷贝统一走 `_p`, 无分支
- 析构: `if (_owns) delete[] _p;`
- 拷贝构造/赋值保留现有语义(owning 深拷贝; view 拷入指向内存)

## 执行步骤(前台, 每步验证)

### Step 1: 数据成员 + 构造/析构 + operator() + data() (核心热路径)
改 `array_v2.h` arr struct 头部(109-121行)+ 所有构造(123-246) + operator()
(279-334) + data()/capacity()/size() (427-435)。验证:
- `python3 scripts_v2/test_perf.py perf_gmmats` → 应 ~1.4x(从 2.04x)
- 编译全 runtime 无错

### Step 2: 全部方法适配单指针 (fill/赋值/resize/_bind/proxy/slice)
把 107 处 `_data.xxx` 换成 `_p` 操作。语义对照:
- `_data.resize(s)` → 分配/重分配 `_p`
- `_data.setZero()` / `setConstant(v)` → `std::fill(_p, _p+n, 0/v)`
- `_data.data()` → `_p`
- `_data.size()` → capacity
- `_is_view()` → `!_owns` 或 `_owns == false`(需区分零长 owning)
- 负下标 sink(owning 越界保护)保留: owning 时 `_idx<0 || n==0` → sink
- `_view_ptr` 引用处(set_ptr/_bind/bind_to/bind_slice/nullify) → 改 `_p` + `_owns=false`

### Step 3: Eigen 依赖清理
- 删除 `_data` Eigen 成员后, arr 不再需要 Eigen。
- 逐元素运算 free functions(1161-1368 的 `operator*`/`+` 等)现用
  `_data.cwiseProduct`/`.array()`, 改成普通循环。
- `array_intrinsics_v2.h` 的 matmul(17 处 Eigen) → 调 BLAS `dgemm_`/`sgemm_`
  (用户授权), 或保留 Eigen 仅作 intrinsic 内部实现(不与 arr 对象共存)。
- 清理 `#include runtime/eigen3/Eigen/Dense`(若无别处用)。

### Step 4: 全量回归
`python3 scripts_v2/test.py run` → 0 FAIL/0 DIFF(必需)。
`python3 regression_test.sh` TEST 1/2/3 全绿 + TEST 4(去掉 gmmats XFAIL 标记
当 ratio <= 1.1)。

## 验证基准

- 改前: gmmats 案例 2.04x(XFAIL), NASTRAN 12.4s, e2e 0 FAIL
- Step 1 后: 案例应 ~1.4x(实验上限), 因 C-store 每迭代残留
- 要到 1.1x 还差 C-store: 生成代码/别名语义(见下)

## 已知残留(到 1.1x 需额外工作)

即使 arr 无 Eigen(combofix = mini_view+去memset), 案例仍 1.18x。残留 =
内层每迭代 `movss %xmm1,(%r13)` store C(ij)(g++ 保守, 认为 A/B 读可能 alias
C 写)。Fortran 语义保证 dummy 参数不 alias(gfortran 靠此删 store)。
C++ 侧需: `__restrict` 传播到 operator() 返回(实验未生效), 或生成代码对
"已知不 alias 的视图参数" 声明 restrict 数组指针, 或 O1 pass 做累加器提升。
这是独立的后续工作。

## 相关
- `memory/gmmats-view-eigen-member-poison-experiment.md`
- `memory/perf-min-repro-infra-built.md` / `perf-min-repro-strategy.md`
- `tests/perf/perf_gmmats_smallmatmul.f` (XFAIL 注册)
- 实验产物在 /tmp/perf_analyze2/ (cpp_arr/cpp_miniview/cpp_mv2/exp_combofix.cpp)

## ✅ 2026-09-05 实际落地 (commit 48fef62d)

**arr 统一指针 `_p` + `_owns`** 已实现（非 codegen、非去 Eigen）：
- arr 加 `T* _p`（统一数据指针：owning=_data.data()，视图=_view_ptr）+ `bool _owns`
- operator()/[]/data() 走 `_p`，owning 为罕见分支（保留负下标 sink），视图无分支
- 所有数据位置变更点同步 `_p`（构造/resize/operator=/拷贝移动/set_ptr/_bind/bind/nullify/clear
  + array_v2.h ~21 free-fn + array_intrinsics_v2.h cshift/eoshift/matmul/transpose/abs 结果 arr）
- **gmmats repro 2.04x→1.36x；NASTRAN allcpp 12.4s→9.3s（1.45x）；e2e 0 DIFF**

**验证纪律**（用户指示）：用 regression_test.sh 子命令 —— TEST 2 NASTRAN /
TEST 3 MYSTRAN = `python3 scripts_v2/edd_loop.py allcpp --fresh --mode release
-c <config>.json`，输出含纯 Fortran + 纯 C++ benchmark。不手写计时脚本。

**残余到 1.1x**：gmmats 案例剩 1.36x（每迭代 C(ij) store，g++ 无 Fortran 的
dummy 参数不 alias 假设）；NASTRAN 1.45x 需继续（格式机制等）。arr 还有
e2e 未覆盖的路径风险，改动前删 src/runtime/common.h.gch（PCH 缓存旧头）。
