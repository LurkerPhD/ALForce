# gap_param_save_static_conflict — 跨文件复现 GP_FORCE_BALANCE_PROC 的
# extern+static 冲突（BUILD_FAIL）
#
# local_var.f90 的局部变量 NCOLS 在 --fno-automatic 下被提升为文件级
# static（local_var.cpp 中 `static f2c_integer ncols = {};`）；
# param.f90 的 PARAMETER NCOLS 被项目级 ParamCollectPass 收集后，
# 导致 local_var.h 发出 `extern f2c_integer ncols;`（本文件"引用了"
# 该 PARAMETER 名且非定义文件）。
#
# C++ 编译报: 'ncols' was declared 'extern' and later 'static' [-fpermissive]
#
# 两个文件必须一起转换（f2c_convert.txt）：
#   - 只有 local_var.f90 被转换时 param_globals 收集不到 NCOLS
#   - 只有 param.f90 被转换时 local_var.cpp 不会产生 static ncols
