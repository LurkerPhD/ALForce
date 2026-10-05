C gap_use_statement_shadow.f — 来源: benchmarks/NASTRAN-95/source/mis/comb2.f
C 生产周期: comb1 (误判) → comb2  失败: CRASHED (D02-02-4A, SIGFPE)
C
C 根本原因: 局部变量命名为 Fortran 关键字 USE（comb2.f 中
C   USE(2*NMAT-1) = I 与 USE(2*NMAT) = AMCB(2,I)*AMCB(3,I)*DEN 填充
C   /BLANK/ 块的 USE(14) 数组）。alforce parser 把 "USE(...) = ..."
C   赋值语句误判为 USE 模块语句而整行丢弃，导致后续 INUSE=USE(JN)
C   读出垃圾值，越界读取 HMCB，最终在 MPY3DR 中 FILEA(5)=0 除零崩溃。
C
C Fortran:   通过 (编译并运行, 打印 "5 7")
C alforce:   失败 (DIFF — 生成的 C++ 中 USE 赋值语句缺失,
C            打印未初始化值)
      PROGRAM GAP_USE_STATEMENT_SHADOW
      DIMENSION USE(14)
      USE(1) = 5
      USE(2) = 7
      PRINT *, USE(1), USE(2)
      END
