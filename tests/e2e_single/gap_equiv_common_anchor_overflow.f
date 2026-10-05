C gap_equiv_common_anchor_overflow.f
C 来源: benchmarks/NASTRAN-95/source/mis/kelbow.f
C 生产周期: kelas  失败: DIFF (T01-18-1A, retried 3x)
C
C 根因: kelbow.f 中 EQUIVALENCE (IELID,ECPT(1),IECPT(1)) 把本地数组 ECPT
C       锚定到 COMMON /SMA1ET/ 存储 (IELID 是其成员); 第二个组
C       (ECPT(71),DP(1)) 中 DP(16) 为 DOUBLE PRECISION, 从 ECPT(71)
C       偏移 280 字节延伸到 408 字节, 溢出 ECPT(100) 的"声明大小"
C       400 字节 (但完全落在 800 字节的 COMMON 存储内)。
C       src/lowering/equiv_hir.py 的 _scan_buffer_overflow_redirects
C       只看 ECPT 的声明大小判定溢出 → 把 ECPT 重定向到独立静态缓冲
C       _f2c_equiv_ecpt, 与 COMMON /SMA1ET/ 脱钩。
C       结果: C++ 中写 ECPT(4) 不落到 SMALLV(1) (同一 COMMON 存储),
C       ELBOW 单元读到全零几何 → CALL MESAGE(30,26,...) 触发
C       "ELEMENT 2 GEOMETRY YIELDS UNREASONABLE MATRIX" → 提前终止 →
C       T01-18-1A (CELBOW 弯管) DIFF。
C
C 本案例用最小模式复现: ECPT(100) 通过组1 锚定 COMMON, 组2
C (ECPT(71),DP(1)) 溢出声明大小。Fortran 中 ECPT(4) 与 SMALLV(1)
C (COMMON 成员, 偏移 12) 是同一存储 → 打印 1.0 1.0 2.0;
C alforce 生成的 C++ 中 ecpt 绑定独立缓冲 → smallv(1) 读 COMMON 为 0.
C
C Fortran:   通过 (编译并运行, 输出 1.0 1.0 2.0)
C alforce:   失败 (DIFF, C++ 输出 0.0 1.0 2.0)
      PROGRAM GAP_EQUIV_COMMON_ANCHOR_OVERFLOW
      DIMENSION ECPT(100), IECPT(100)
      DOUBLE PRECISION DP(16)
      COMMON /SMA1ET/ IELID, ISILNO(2), SMALLV(3), ICSSV, IMATID
      EQUIVALENCE (IELID,ECPT(1),IECPT(1))
      EQUIVALENCE (ECPT(71),DP(1))
      ECPT(4) = 1.0
      DP(1) = 2.0D0
      PRINT *, SMALLV(1), ECPT(4), DP(1)
      END
