C gap_use_external_attr_and_use_variant — 判别变体。
C
C 与原案例 (../use_and_external_reaches_the_external_header) 是同一件事的**镜像
C 拼法**: 调用方同样 `USE LA_XISNANX, ONLY: LA_ISNAN` 并调用同名的 `SISNANX`,
C 但 EXTERNAL 用的是**属性**形式 (`LOGICAL, EXTERNAL :: SISNANX`) 而不是语句
C 形式 (`LOGICAL SISNANX` + `EXTERNAL SISNANX`)。
C
C 它判别的是"修法读的是**本单元自己那条声明**, 还是只读了**声明语句的形状**":
C
C   代理修法: 在 include 决策里去找 `HirDeclaration(var_type == "EXTERNAL")`
C   这一张**语句**, 或者只认 `cross_file` 里那个名字的**语句式** EXTERNAL。
C   属性形式的 EXTERNAL 不是一张独立语句, 它挂在类型声明上
C   (`LOGICAL, EXTERNAL :: SISNANX`)。按语句形状去找的修法在这里找不到, 于是
C   退回"USE 了模块就选模块头", 而调用依旧发射成 `F2C_ABI_PROC(sisnanx)` ——
C   与原案例一模一样的 `'sisnanx_' was not declared in this scope`。
C
C   权威修法: EXTERNAL 是**符号表里本单元作用域上的一个标志** (`is_external`),
C   两种拼法都会把它置上 (symbol_collector: 语句形式走 `_collect_external_decl`,
C   属性形式走 `_apply_decl_attributes` 的 EXTERNAL 分支)。读符号表就拿得到两种
C   拼法, 读语句形状只能拿到一种。
C
C gfortran 实测两种拼法都绑顶层 `sisnanx_` (汇编里是 `call sisnanx_`), 顶层返回
C .FALSE.、模块内同名者返回 .TRUE., 驱动把两次调用都打出来 —— 绑错就是一枚翻转
C 的 T/F, 与 gfortran 逐字对拍时看得见。
C
C 注: 属性形式本身已在 tests/e2e_multi/external_attribute_declares_the_name 里
C 单独立过案 (那里**没有** USE 模块); 本变体加的是"属性形式 + USE 同名模块"这
C 一个组合 —— 正是 include 决策张冠李戴所需的全部条件。
      PROGRAM PCALLER
      USE LA_XISNANX, ONLY: LA_ISNAN
      IMPLICIT NONE
      DOUBLE PRECISION X
      LOGICAL, EXTERNAL :: SISNANX
      LOGICAL R, S
      X = 1.0D0
C 属性形式的 EXTERNAL —— 要的是顶层 sisnanx_ (返回 .FALSE.)
      R = SISNANX( X )
      S = LA_ISNAN( X )
      WRITE( *, '(A,L1)' ) 'EXT=', R
      WRITE( *, '(A,L1)' ) 'MOD=', S
      END
