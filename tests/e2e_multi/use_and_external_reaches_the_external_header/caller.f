C caller.f 是本测试的判别点: 同一个翻译单元里既 `USE LA_XISNANX`(取了
C 模块里的 LA_ISNAN), 又声明 `EXTERNAL SISNANX` 并调用它。`SISNANX` 有两个
C 定义者: 顶层 `sisnanx_` (sisnanx.f) 与模块内 `__la_xisnanx_MOD_sisnanx`
C (laxisnanx.f90) —— 两个不同的连接名, 在链接期并不冲突。
C
C `EXTERNAL SISNANX` 的调用方要的是顶层那个, 所以它必须 include 声明
C 顶层 `sisnanx_` 的头。一旦因为该单元还 USE 了模块就把 include 换成
C 模块头 (只声明 `__la_xisnanx_MOD_sisnanx`), 这个 TU 里就没有
C `sisnanx_` 的声明 —— 正是语料的
C `error: 'sisnanx_' was not declared in this scope`。
C
C 顶层与模块内的同名字程序返回不同的值: 顶层返回 .FALSE., 模块内返回
C .TRUE.。驱动把两次调用的结果都打出来, 既编译又运行, 于是"取到哪个定义者"
C 这件事有运行期证据而不只是文本比对。
      PROGRAM PCALLER
      USE LA_XISNANX, ONLY: LA_ISNAN
      IMPLICIT NONE
      DOUBLE PRECISION X
      LOGICAL SISNANX, R, S
      EXTERNAL SISNANX
      X = 1.0D0
C 顶层 SISNANX -> .FALSE. ; 模块内 SISNANX -> .TRUE.
      R = SISNANX( X )
      S = LA_ISNAN( X )
      WRITE( *, '(A,L1)' ) 'EXT=', R
      WRITE( *, '(A,L1)' ) 'MOD=', S
      END
