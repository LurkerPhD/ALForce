C gap_open_err_no_iostat.f — 来源: benchmarks/NASTRAN-95/source/mis/input4.f
C 生产周期: input  失败: DIFF (T00-00-1A, retried 3x)
C
C 根因: input4.f 的 OPEN 语句只有 ERR= 没有 IOSTAT=:
C         OPEN (UNIT=UNITX,...,STATUS='OLD',FORM=FM,ERR=920,
C      &        FILE=DSNAMES(UNITX))
C       alforce 的 emitter (src/cpp_ir/emitter.py::_emit_open) 只在
C       err_label 与 iostat_var 同时存在时才生成 ERR 跳转
C       (if (iostat_var != 0) goto label_...); 只带 ERR= 时跳转被静默
C       丢弃。同时 runtime open_builder (src/runtime/io.h) 没有
C       ok()/exec() 接口, 失败只在析构时静默发生。
C       结果: OPEN 失败 (文件不存在) 后 C++ 继续执行, READ 未打开文件
C       → 走 ERR=960 "BAD DATA IN HEADER" 分支, 而 Fortran 走
C       ERR=920 "CANNOT OPEN" 分支 → T00-00-1A DIFF。
C       对照: WRITE/READ 的 _emit_write_label_handling 正确处理了
C       无 IOSTAT 的 ERR= (auto&& var = chain; if (!var.ok()) goto ...)。
C
C Fortran:   通过 (编译并运行, OPEN 失败 → 跳转 ERR 标签)
C alforce:   失败 (DIFF, C++ 侧 OPEN 失败被静默忽略, 打印 SUCCEEDED)
      PROGRAM GAP_OPEN_ERR_NO_IOSTAT
C     STATUS='OLD' 打开不存在的文件 → OPEN 失败 → ERR=100 跳转
      OPEN (UNIT=15, FILE='gap_open_err_no_iostat_missing.dat',
     1      STATUS='OLD', ERR=100)
      PRINT *, 'OPEN SUCCEEDED (BUG)'
      GO TO 200
  100 PRINT *, 'OPEN FAILED - CORRECT'
  200 CONTINUE
      END
