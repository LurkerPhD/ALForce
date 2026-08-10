C gap_fmt_long_a1_array.f — 来源: benchmarks/NASTRAN-95/source/mis/ffread.f
C   (WRITE (NOUT,285) A; 285 FORMAT (30X,94A1); A 是 94 元素 INTEGER 数组,
C    INPUT BULK DATA DECK ECHO 打印输入卡片)
C 生产周期: ffhelp  失败: DIFF (D01-01-1C — EIGR 卡片回显被拆成 3 行,
C   每行 32 字符; golden 是一行 94 字符)
C 根因(已确认): src/runtime/write.h write_builder 的 specs 数组只有 32 个
C   槽位 (std::string specs[32]; while (*s && nspec < 32))。94A1 格式经
C   fortran_format_to_printf 生成 94 个 %1s spec, 只解析前 32 个。当数组
C   元素 (operator,(arr) 遍历) 消费到第 33 个时 item_index >= nspec 触发
C   wrap 换行分支: 输出 '\n', item_index 重置为 data_spec_start=0,
C   spec_prefixes[0] 的 30 空格前缀被重新输出 → 一行被拆成
C   32+32+30 三行且每行带 30X 前缀。Fortran 参考输出是单行 94 字符。
C   (CHARACTER*1 数组 + A1 格式同样触发; 这里是数组元素逐个消费 spec)
C Fortran: 通过 (编译并运行, 单行 30X + 94 字符)
C deepf2c: 失败 (DIFF, C++ 拆成 3 行)
      PROGRAM GAP_FMT_LONG_A1_ARRAY
      CHARACTER*1 A(94)
      DATA A /94*'X'/
      WRITE (*,10) A
   10 FORMAT (30X,94A1)
      WRITE (*,*) 'END'
      END
