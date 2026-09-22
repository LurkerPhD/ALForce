# 语料入库与 benchmark 流程

本文件是 [`test_flow.md`](test_flow.md)(测试线)的伴图,画另外两条线:
**① 语料项目入库** —— 把一个已经能构建的语料项目读成数据,并证明这份数据;
**② benchmark 侧** —— 用验收入库时产出的验收计划去跑、去判一次构建。

两个图放在同一个文件里。

## ① 语料项目入库流程

一个项目接入,只产出一个东西:**私有协议**(以及配套的验收计划)。
下游只读这个文件、不问项目本身,所以整件事的成本就是"把这个文件做对"。

```mermaid
flowchart LR
    corpus(["语料项目"])
    native_build["原生构建系统"]
    native_bin["原生版二进制"]
    read_build["读取语料构建"]
    read_verify["读取语料验证"]
    skill["语料构建skill"]
    proto_json["纯fortran版协议json"]
    flat_cmake["纯fortran版扁平cmake"]
    flat_bin["扁平fortran版二进制"]
    selfcheck["对比自检验"]

    corpus -- "自带构建" --> native_build
    native_build -- "编译" --> native_bin
    native_build -- "留下的构建树能自述:会跑哪些命令" --> read_build

    skill -- "① 先用它自己的工具链构建" --> native_build
    read_build -- "编译命令 / 单元 / 产物 / 模块图" --> skill
    corpus -- "验收声明:怎么算跑对了" --> read_verify
    read_verify -- "用例来源 / 判定规则" --> skill

    skill -- "产出" --> proto_json
    proto_json -- "flat_cmake(协议)" --> flat_cmake
    flat_cmake -- "编译(纯 fortran 重放)" --> flat_bin

    native_bin -- "金标准" --> selfcheck
    flat_bin -- "被测" --> selfcheck
    selfcheck -- "定义符号不一致 → 改协议,不改对比" --> proto_json
    selfcheck -- "符号一致 → 交付" --> skill

    classDef ok fill:#d4f8d4,stroke:#2e8b57,color:#000
    classDef fail fill:#ffd6d6,stroke:#c0392b,color:#000
    classDef neutral fill:#eef3ff,stroke:#4a6fa5,color:#000
    classDef decide fill:#fff4cc,stroke:#b8860b,color:#000

    class corpus,proto_json,flat_cmake neutral
    class native_build,skill decide
    class native_bin,flat_bin neutral
    class read_build,read_verify decide
    class selfcheck decide
```

> 关键点:**自检验不是可选项**。`extract_protocol()` 在证明通过前
> **拒绝返回**协议 —— 未重放过的协议不算产物。对比按**定义符号**
> (`nm -g --defined-only`,排除版本化符号)而不是字节,因为 Fortran
> 目标文件把源路径按命令行原样编进去,make(相对)与 CMake(绝对)永不
> 可能字节相同。

## ② benchmark 侧流程

一次 benchmark 读的是**验收入库**产出的计划(`verification_plan.json`),
把**同一个计划**分别套在**参考实例**(origin,原生版)和**被测实例**
(curr,混合构建)上,用参考的输出去判被测。

```mermaid
flowchart LR
    entry(["bench_cli &lt;build_dir&gt;<br/>[--case ID] [-x EXE] [-b ORIGIN]"]) --> plan
    plan["verification_plan.json<br/>(验收入库的产物)"]

    plan -- "发现用例" --> discover["用例来源<br/>one_per_dir | case_list | build_system_tests"]
    plan -- "重启链<br/>chains.order 前置 + carry 交接" --> stage
    discover --> stage["按 staging / inputs.from<br/>暂存到 {work}"]

    subgraph REF["参考线 origin"]
        direction TB
        o_bin{"origin_release<br/>原生版(参考)"}
        o_run["以同一计划跑参考实例"]
        o_bin --> o_run
    end

    subgraph CAND["被测线 curr"]
        direction TB
        c_bin{"curr/bin/&lt;product&gt;<br/>混合构建(被测)"}
        c_run["以同一计划跑候选实例"]
        c_bin --> c_run
    end

    mixed["混合构建<br/>协议 + 状态表 → flat_cmake"] --> c_bin
    stage -- "每例:输入 + argv 模板" --> o_run
    stage -- "每例:输入 + argv 模板" --> c_run

    o_run -- "产出即金标准" --> golden{"golden<br/>reference_run | none(stamp)"}
    c_run -- "产出 produced" --> judge
    golden --> judge

    judge["逐例判定<br/>artifact | text_lockstep<br/>field_assertion | metric<br/>self_report"] --> per_case["逐例裁决<br/>PASS / FAIL(diff)<br/>CRASHED / TIMEOUT"]
    per_case --> summary["汇总门禁<br/>require_min / require_zero"]
    summary -- "达标" --> exit_ok(["退出码 0<br/>PASS: n, FAIL: m, TOTAL: t"])
    summary -- "未达标" --> bad(["退出码 1"])
    per_case -- "有崩溃" --> crashed(["退出码 2"])

    classDef ok fill:#d4f8d4,stroke:#2e8b57,color:#000
    classDef fail fill:#ffd6d6,stroke:#c0392b,color:#000
    classDef neutral fill:#eef3ff,stroke:#4a6fa5,color:#000
    classDef decide fill:#fff4cc,stroke:#b8860b,color:#000

    class entry,plan neutral
    class discover,stage,o_bin,c_bin,mixed neutral
    class o_run,c_run,per_case neutral
    class golden,judge,summary decide
    class exit_ok ok
    class bad,crashed fail
```

> 关键点:**origin 走的是同一份计划、同一条运行路径** —— 只丢掉"跟金标准比"
> 那几类断言(因为它就是金标准),`summary` 放宽成"至少跑通一例";暂存、
> 接受退出码、单例超时、重启链都照旧。于是**失败的参考运行不产出金标准**
> 是由结构保证的,而不是每个项目各记一遍。判定用的是语料**自己**的声明
> (`self_report` / `metric` / `text_lockstep`),不是另一套写死的规则。
> 计划的终局门禁是 `summary`:`require_min` 缺失的计划会被**拒绝** ——
> 没有检查项支撑的"干净"不是通过。
>
> 逐例裁决是封闭集合 `pass | diff | timeout | crashed`(**缺产物、缺金标准
> 都归 `diff`,并写明是缺了什么**,没有单独的 MISSING/SKIP);`slow` 虽能渲染、
> 能入门禁,当前机制从不产生它。末行 `PASS: n, FAIL: m, TOTAL: t` 是可机读的
> 接口,项目不变量是 `FAIL: 0` 且 `TOTAL == 计划发现数`。

