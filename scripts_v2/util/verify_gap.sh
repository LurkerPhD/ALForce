#!/bin/bash
# verify_gap.sh <name.f> — 验证一个最小复现案例：
#   1) gfortran 编译运行（证明 Fortran 侧正确）
#   2) deepf2c 转换（run_pipeline.py）
#   3) g++ 编译生成的 C++（收集错误）
#   4) 若编译成功则运行并与 gfortran 输出对比
# 用法: bash scripts_v2/util/verify_gap.sh tests/e2e_single/gap_xxx.f
set -u
SRC="$1"
NAME=$(basename "$SRC" .f)
WORK="work_tmp/verify_$NAME"
mkdir -p "$WORK/out"
FC=${FC:-gfortran}
FFLAGS="-O0 -w -fno-range-check -fno-automatic -fcray-pointer -finit-local-zero -fallow-argument-mismatch -fallow-invalid-boz -fno-tree-copy-prop -fno-tree-dominator-opts -fno-tree-dse -fno-tree-fre -fno-code-hoisting -fno-tree-pre"
# Code-generation flags above must reach the CONVERSION too, or the C++ is
# built under different semantics than the reference it is diffed against.
# Derived from FFLAGS so the two cannot drift (R28-9).
CONVERT_FLAGS=""
case "$FFLAGS" in *-fno-automatic*) CONVERT_FLAGS="$CONVERT_FLAGS --fno-automatic";; esac
case "$FFLAGS" in *-finit-local-zero*) CONVERT_FLAGS="$CONVERT_FLAGS --finit-local-zero";; esac
CXXFLAGS="-std=c++17 -O0 -fcf-protection=none -fno-strict-aliasing -I$WORK/out -I$(pwd)/src -I$(pwd)/src/runtime"
# 可选 stdin 输入：<name>.in 文件（与 .f 同目录）
STDIN_FILE="$(dirname "$SRC")/$(basename "$SRC" .f).in"
STDIN_REDIR=""
[ -f "$STDIN_FILE" ] && STDIN_REDIR="< $STDIN_FILE"

echo "═══ [$NAME] Fortran 编译运行 ═══"
if ! gfortran $FFLAGS -o "$WORK/fort_exe" "$SRC" 2>"$WORK/fort_build.log"; then
    echo "!! gfortran 编译失败（案例不合法，放弃）"; cat "$WORK/fort_build.log" | head -10; exit 2
fi
(cd "$WORK" && ./fort_exe $STDIN_REDIR > fort_out.txt 2>&1)
echo "Fortran 输出:"; cat "$WORK/fort_out.txt" | head -5

echo "═══ [$NAME] deepf2c 转换 ═══"
if ! python3 scripts_v2/run_pipeline.py "$SRC" --work-dir "$WORK/work" --output-dir "$WORK/out" --force --fc "$FC" $CONVERT_FLAGS >"$WORK/convert.log" 2>&1; then
    echo "!! deepf2c 转换失败（PARSE/转换期错误）"; tail -5 "$WORK/convert.log"; exit 3
fi
CPP="$WORK/out/$NAME.cpp"
[ -f "$CPP" ] || { echo "!! 未生成 $NAME.cpp"; ls "$WORK/out"; exit 3; }

echo "═══ [$NAME] C++ 编译 ═══"
if ! g++ $CXXFLAGS -c -o "$WORK/cpp.o" "$CPP" >"$WORK/cpp_build.log" 2>&1; then
    echo "!! C++ 编译失败 (BUILD_FAIL) — 前 6 条错误:"
    grep -E "error:" "$WORK/cpp_build.log" | head -6
    exit 1
fi
echo "C++ 编译通过"
echo "═══ [$NAME] C++ 链接+运行 ═══"
if ! g++ $CXXFLAGS -o "$WORK/cpp_exe" "$WORK/cpp.o" >>"$WORK/cpp_build.log" 2>&1; then
    echo "!! 链接失败:"; grep -E "undefined reference|error:" "$WORK/cpp_build.log" | head -6; exit 1
fi
(cd "$WORK" && ./cpp_exe $STDIN_REDIR > cpp_out.txt 2>&1)
echo "C++ 输出:"; cat "$WORK/cpp_out.txt" | head -5
if diff -q "$WORK/fort_out.txt" "$WORK/cpp_out.txt" >/dev/null 2>&1; then
    echo "✅ DIFF=0（当前 src 已支持此模式）"
    exit 0
else
    echo "🔴 输出 DIFF:"
    diff "$WORK/fort_out.txt" "$WORK/cpp_out.txt" | head -10
    exit 1
fi
