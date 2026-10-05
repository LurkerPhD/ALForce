C gap_blockdata_multi_common.f — source: benchmarks/NASTRAN-95/source/bd/semdbd.f
C 生产周期: baseline (full-cpp-sweep 1846 stems)  失败: CRASHED (SIGSEGV in mesage_)
C
C 根因: BlockDataPass 中一个 BLOCK DATA 单元声明多个 COMMON 块时,
C       common_name 被最后一个 COMMON 覆盖, 而 data_inits 累积了全部 COMMON
C       的 DATA 初始化. BlockDataGenPass 于是把 ALL DATA 以最后一个 COMMON
C       的符号为基址写入 (semdbd.f 中即 lhpwx_, 全部 2144 个初始化都写
C       lhpwx_ + offset), 严重越界污染相邻 BSS 符号 (/MSGX/ 的 N/M 被写成
C       0x20202020 空格), 导致 mesage_ 中 msg(1, n) 越界写 SIGSEGV.
C
C 本案例: BLOCK DATA 含两个 COMMON /BLKA/ (IA,JA) 与 /BLKB/ (KB(100)).
C   正确行为: IA/JA 初始化进 BLKA, KB 初始化进 BLKB.
C   当前 alforce 行为: 全部 DATA 以 BLKB 为基址写入 — IA 写 blkb_+0,
C   JA 写 blkb_+4, KB 写 blkb_+8..+404 (越界 4 字节), BLKA 从未被初始化.
C   → Fortran 输出 "1 2 7 7 7", C++ 输出 "0 0 1 2 7" (DIFF) 且越界写.
C
C Fortran:   通过 (编译并运行, 输出 1 2 7 7 7)
C alforce:   失败 (生成的 BLOCK DATA constructor 以错误 COMMON 基址写 DATA)
      BLOCK DATA BLKD
      COMMON /BLKA/ IA, JA
      COMMON /BLKB/ KB(100)
      DATA IA /1/, JA /2/, KB /100*7/
      END
      EXTERNAL BLKD
      COMMON /BLKA/ IA, JA
      COMMON /BLKB/ KB(100)
      WRITE(6,*) IA, JA, KB(1), KB(2), KB(100)
      END
