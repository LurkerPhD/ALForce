```mermaid
flowchart LR
    entry(["test.py run"]) --> config["cmake config 确定 targets"]

    subgraph CPP["C++ 线"]
        direction TB
        cpp_line{"cmake 缓存"}
        f2c{"f2c"}
        cpp_code["cpp 版代码"]
        fingerprint{"指纹比对"}
        build_cpp["构建 cpp 程序"]
        cpp_bin{"cpp 版 bin"}
        cpp_res["cpp 版运行结果"]

        cpp_line -- 未命中 --> f2c
        f2c -- 失败 --> end_f2c(["F2C_FAIL"])
        f2c -- 成功 --> cpp_code
        cpp_line -- 命中 --> cpp_code
        cpp_code --> fingerprint
        fingerprint -- 命中 --> end_pass1(["PASS"])
        fingerprint -- 未命中 --> build_cpp
        build_cpp -- 失败 --> end_cpp(["CPP_FAIL"])
        build_cpp -- 成功 --> cpp_bin
        cpp_bin -- 运行成功 --> cpp_res
        cpp_bin -- 运行失败 --> end_cpp
    end

    subgraph FOR["Fortran 线"]
        direction TB
        for_line{"cmake 缓存"}
        build_for{"构建 fortran 程序"}
        for_bin{"fortran 版 bin"}
        for_res["fortran 版运行结果"]

        for_line -- 未命中 --> build_for
        build_for -- 失败 --> end_for(["FORTRAN_FAIL"])
        build_for -- 成功 --> for_bin
        for_bin -- 运行成功 --> for_res
        for_bin -- 运行失败 --> end_for
        for_line -- 命中 --> for_res
    end

    config -- cpp 线 --> cpp_line
    config -- fortran 线 --> for_line

    cpp_res --> diff{"对比"}
    for_res --> diff

    diff -- match --> end_pass2(["PASS"])
    end_pass2 -- update --> fingerprint
    diff -- mismatch --> end_diff(["DIFF"])

    classDef ok fill:#d4f8d4,stroke:#2e8b57,color:#000
    classDef fail fill:#ffd6d6,stroke:#c0392b,color:#000
    classDef neutral fill:#eef3ff,stroke:#4a6fa5,color:#000
    classDef decide fill:#fff4cc,stroke:#b8860b,color:#000

    class entry,config neutral
    class cpp_code,cpp_res,for_res neutral
    class cpp_line,f2c,fingerprint,cpp_bin,for_line,build_for,for_bin,diff decide
    class build_cpp neutral
    class end_pass1,end_pass2 ok
    class end_f2c,end_cpp,end_for,end_diff fail
```