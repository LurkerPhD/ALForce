# arr 去 Eigen 重构规格 (perf-arr-inline 分支)

> 2026-09-05。目标:消除 `f2c::arr` 视图访问慢的根因(Eigen `_data` 成员),
> 使 `tests/perf/perf_gmmats_smallmatmul.f` 从 2.04x 降到 1.1x 以下,
> 同时全 e2e 0 FAIL/0 DIFF。用户已授权去 Eigen(保留 `f2c::arr` 类包装,
> matmul 可转 BLAS/LAPACK)。此文档供前台专注重构会话执行。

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
