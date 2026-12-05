C CODEGEN_CHECK
C 显式 EXTERNAL 必须胜过同名的模块过程, 而 USE 导入的调用仍必须走模块。
C
C 语料事实 (benchmarks/lapack/SRC/sgebal.f 及 cgebal/dgebal/zgebal + ?geev/
C ?gebak 家族):
C
C     LOGICAL            SISNAN, LSAME
C     EXTERNAL           SISNAN, LSAME, ISAMAX, SLAMCH, ...
C     IF( SISNAN( C+CA+RRA ) ) THEN
C
C SISNAN 是独立的 SRC/sisnan.f; LAPACK 还有 SRC/la_xisnan.F90, 同名过程是
C LA_ISNAN 的实现。module_proc_map 只按过程名作键, 于是模块过程在全局抢到了
C 这个名字, 调用方的调用被 mangling 成模块符号:
C   sgebal.cpp:161: error: '__la_xisnan_MOD_sisnan' was not declared in this scope
C 那是一个该调用方从未要过(且在 LAPACK 里模块根本不按那个名字导出)的例程。
C
C 夹具必须同时有两个定义: 只有一个时没有名字可抢, 两种转换都对(实测
C sgebal.f 单独转译时 SISNAN 解析成裸名 —— 这正是单文件探针看不见它的原因)。
C
C 两个 panel 合在一个目录里, 但实参名不同(caller 用 V, user 用 W), 所以每条
C 断言在 --multi 的合并文本里都唯一:
C   * caller 说 EXTERNAL  -> 裸的顶层过程 (F2C_ABI_PROC), 不得是模块 mangled 名;
C   * user USE 了模块     -> 仍是模块 mangled 名 (修复不得顺手吞掉这一半)。
C CHECK: HAS f2c::abi_call(F2C_ABI_PROC(sisnanx), v)
C CHECK: NOT f2c::abi_call(F2C_ABI_MODULE(la_xisnanx, sisnanx), v)
C CHECK: HAS f2c::abi_call(F2C_ABI_MODULE(la_xisnanx, sisnanx), w)
      PROGRAM PCALLER
      LOGICAL SISNANX, R
      EXTERNAL SISNANX
      REAL V
      V = 1.0
      R = SISNANX( V )
      WRITE(*,'(L2)') R
      END
