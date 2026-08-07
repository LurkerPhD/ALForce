---
name: full-cpp-build-sweep
description: '全 cpp 构建排查：把 f2c_state.json 全部 stem 改成 PASS，让 edd baseline 做全 cpp 构建，再依构建日志中的 文件:行:列 错误定位并逐个解决编译问题。触发词：全cpp构建, 全量cpp, build sweep, 全部改PASS, 构建排查, full cpp build。'
argument-hint: '构建日志路径或 stem — 全 cpp 构建后依日志定位并解决编译错误'
user-invocable: true
---

# full-cpp-build-sweep — 全 C++ 构建排查

> 快速排查转译器 build 问题的核心方法：强制所有 stem 用 C++ 构建，
> 让编译器一次性暴露所有编译错误（带 `文件:行:列`），逐个解决。

## 适用场景

- 想快速知道当前 deepf2c 转译的 NASTRAN-95 全量 .cpp 有哪些编译不过
- EDD 逐个替换太慢，需要一次性看到所有构建问题
- 排查"生成代码编译失败"这一类问题（构建问题会定位到文件和行）

## 方法（2步）

### 第 1 步：全 PASS

把 `build_nastran/f2c_state.json` 的 `stem_status` 里所有 stem 改成 `"PASS"`：

```python
import json
st = json.load(open('build_nastran/f2c_state.json'))
st['stem_status'] = {k: 'PASS' for k in st['stem_status']}
json.dump(st, open('build_nastran/f2c_state.json', 'w'), indent=2)
```

> ⚠️ 这会**永久覆盖** f2c_state.json 的真实状态。改前备份：
> `cp build_nastran/f2c_state.json /tmp/f2c_state_backup.json`
>
> 该文件是 EDD 的系统状态，正常流程下只有 edd_loop.py 能写。此方法
> 是**临时排查手段**，排查完应恢复备份或由 edd_loop 重新生成。
> 配合 `--build-dir` 指向独立目录（如 `build_nastran/sweep`），不动
> 正常构建用的 `build_nastran/curr`。

### 第 2 步：全 cpp 构建

用 `build_nastran95.py` 的 mixed 模式（PASS+WIP → .cpp，其余 → .f）。
全 PASS 后所有 stem 都走 .cpp：

```bash
pypy3 scripts_v2/edd_loop.py --fix -k --release
照理说应该会不停的循环，一直到纯cpp版完成构建（DIFF等其他问题不管）
```

## 要点

- **构建日志是定位源**：`make VERBOSE=1` 输出完整编译命令和错误，
  `文件:行:列` 直接指到生成代码，反向定位 Fortran 源和 src/ 逻辑。
- **不改生成代码**：`.cpp` 是临时产物，永久修复在 `src/`（lexer、
  parser、passes、lowering、runtime headers）。
- **f2c_state.json 用完恢复**：排查完 `cp /tmp/f2c_state_backup.json
  build_nastran/f2c_state.json`，或删除让 edd_loop 用 `--reset` 重建。
- **构建错误与 benchmark 错误分开**：本方法只解决"编译不过"；
  编译通过后的数值 DIFF / TIMEOUT 是另一类问题，走 EDD benchmark 流程。
- 一次构建可能暴露几十个错误（同类根因），优先按**根因分组**解决，
  避免逐个打补丁（见 AGENTS.md §5 根因原则）。

## 与其他 skill 的关系

- **nastran95-build** — 底层构建脚本（本方法第 2 步的载体）
- **edd-error-to-test / deepf2c-tdd** — 第 3 步提炼测试案例与修复的正规流程
- **edd-loop** — 正常逐个替换流程；本方法是其"快速全量预检"变体
