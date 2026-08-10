# gap_unf_write_tls_split

跨文件测试：`f2c_write_depth`（`static thread_local`，每编译单元一份）
在 write_builder 构造/析构 COMDAT 被链接器绑定到不同 TU 时发生分裂，
导致后续 unformatted WRITE 被 `_suppressed` 跳过、数据丢失。

来源：`benchmarks/NASTRAN-95/source/mis/dumod5.f`（edd 循环 dumod5 stem，
T01-23-1A DIFF — DUMMOD5 写入 unit 15 的二进制磁带被截断，INPUTT5 读取失败）。

## 文件关系

- `prewrite.f` — 单独的 SUBROUTINE（TU），调用 formatted WRITE，实例化
  write_builder 构造/析构的 COMDAT。**必须排在 f2c_convert.txt 首位**，
  使链接器把该 COMDAT 绑定到 prewrite.o（见下）。
- `main.f` — PROGRAM，`CALL PREWRITE` 后向 unit 15 写两条 unformatted
  记录并读回自检。

## 为什么需要多文件

`f2c_write_depth` 是 header 内的 `static thread_local`（internal linkage），
**每个编译单元一份独立副本**。`write_builder` 的构造函数/析构函数是 inline
函数，其 COMDAT 实例由链接器按对象顺序选取第一个。当 main.cpp 的
`f2c::write(15)` 表达式：

1. 构造函数（COMDAT 绑定到 prewrite.o）→ `prewrite.o` 的 depth `++`
2. 析构函数（内联在 main.cpp）→ `main.o` 的 depth `--`

两者作用在不同副本上 → `prewrite.o` 的 depth 从不归零、持续累积。
第二次 `WRITE(15)` 构造时 depth 已 > 1 → `_suppressed = true` →
`operator,` 链全部提前返回 → 数据字节不写入（析构只补一个 LF）。
最终 unit 15 磁带被截断，与 T01-23-1A 中 INPUTT5 读失败一致。

单文件测试无法复现：单个 TU 内构造/析构落在同一副本，depth 平衡。
