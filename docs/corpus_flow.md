```mermaid
---
title: "语料入库 → 转译 → 验证 —— 总流程"
---
flowchart TB
    corpus(["语料项目"])

    corpus -- "交给" --> build_skill["语料构建skill"]
    corpus -- "交给" --> verify_skill["语料验证skill"]

    build_skill -- "识别原生构建系统" --> native_build["原生构建系统"]
    build_skill --> fsrc["fortran文件集合"]

    native_build -- "用它自己的工具链编译" --> native_bin["原生版二进制"]
    native_build -- "构建树自述:会跑哪些命令" --> read_build["读取语料构建"]
    read_build --> proto_f["纯fortran版构建协议json"]
    native_bin --> golden_std["黄金标准结果"]

    verify_skill -- "识别验收声明" --> read_verify["读取语料验证"]
    read_verify --> vplan["验证协议"]

    proto_f -- "flat_cmake(协议)" --> flat_cmake_f["纯fortran版扁平cmake"]
    flat_cmake_f -- "实现" --> flat_bin["扁平fortran版二进制"]

    flat_bin --> selfcheck1["对比自检验①<br/>协议合法性"]
    golden_std --> selfcheck1
    selfcheck1 -- "不合法 → 修正协议" --> proto_f

    proto_f -- "生成初始状态" --> state_gen(["状态生成器<br/>逐stem策略 / 二分法策略"])
    state_gen -- "还有TODO项,更新状态" --> state["状态表f2c_state.json"]
    state -- "③ 状态表" --> mixcmake["任意状态的混合构建扁平cmake"]
    proto_f -- "① 构建协议 fortran" --> mixcmake
    proto_f -- "查映射表" --> drvmap["编译器驱动映射表"]
    drvmap -- "to_cpp 派生(非文件)" --> proto_cpp["纯cpp版构建协议json"]
    proto_cpp -- "② 构建协议 cpp" --> mixcmake

    fsrc --> transpile["转译器"]
    transpile --> csrc["cpp文件集合"]
    fsrc --> mixbuild["混合状态构建"]
    csrc --> mixbuild
    mixcmake -- "生成 CMakeLists.txt" --> mixbuild
    mixbuild --> bin_in["混合构建二进制"]

    bin_in -- "被测" --> verify["验证测试"]
    vplan --> verify
    golden_std -- "金标准" --> verify
    verify --> result(["是否成功"])

    result -- "成功 → 产生下一个状态" --> state_gen
    result -- "失败" --> extract(["提取最小复现案例skill"])
    extract --> cases["最小复现案例集合"]
    cases --> fixer(["转译器修复skill"])
    fixer -- "改 src/(转译器)" --> transpile
    fixer -- "重跑全回归" --> regress["全回归测试"]
    regress -- "通过 → 提交 fix" --> fixer
    fixer -- "重试出错状态" --> mixbuild

    state_gen -- "全部 PASS" --> done(["全部 stem 转为 cpp,验证完成"])
```
