# ═════════════════════════════════════════════════════════════════════════
# flow_cmake — the ALForce CMake-native test engine, as an INCLUDABLE module.
#
# This file holds the one implementation of every decision the test flow
# makes: the per-configuration flags, the content-aware conversion, the
# reference build, the verdict artifact, and the generated-e2e -O0 rule.  It
# is `include()`d from two places so there is never a second copy:
#
#   * scripts_v2/flow/CMakeLists.txt — the flow's own top level, which
#     registers the globbed test kinds and adds the e2e_multi subdirectories;
#   * tests/cmake/alforce_test.cmake — the standalone framework file that an
#     e2e_multi directory (and the CMake probe in scripts_v2/tests) includes
#     directly.  It was includeable on its own before this flow existed and
#     must stay so; making it the same functions the flow uses is what keeps
#     a standalone project's result identical to the flow's.
#
# The truth chain is ONE Ninja graph: mtimes decide staleness, and each
# test's verdict is a build artifact (gen/<t>/verdict.txt).  Content-aware
# writing lives in convert.py — the transpiler runs, but a byte-identical
# result is not written, so the .cpp mtime is preserved and Ninja prunes the
# compile and diff downstream.  There is no fingerprint cache and no run-set
# regex: both existed only because staleness lived outside the graph.
# ═════════════════════════════════════════════════════════════════════════
# Armed once PER DIRECTORY, not once per project.  Every e2e_multi directory
# includes this file (through tests/cmake/alforce_test.cmake) to get the API,
# and each such directory needs its own end-of-directory sweep (per-target
# module dirs, verdict wrapping) — a global guard would arm only the first
# one.  Re-running the configuration below per directory is harmless: options,
# cache writes and the aggregate targets are all idempotent or guarded.
get_property(_flow_dirs GLOBAL PROPERTY _flow_cmake_dirs)
if(CMAKE_CURRENT_SOURCE_DIR IN_LIST _flow_dirs)
    return()
endif()
set_property(GLOBAL APPEND PROPERTY _flow_cmake_dirs "${CMAKE_CURRENT_SOURCE_DIR}")

cmake_minimum_required(VERSION 3.16)

# Release, and by default: the acceptance criterion is a *verdict*, and the
# verdict of a generated program is defined at the flags the corpus ships.
# Building the same source at -O0 turned open_recl_direct from PASS into a
# SIGSEGV — a different program, not a different reading of one.
if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "" FORCE)
endif()

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
# ALForce's void* ABI type-puns; strict aliasing breaks it.  (Same flags the
# original tests/CMakeLists.txt carried — the chain must stay byte-identical.)
set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -fno-strict-aliasing")
set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -Wno-narrowing")
if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU")
    set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -fno-tree-loop-distribute-patterns -Wno-stringop-overflow")
endif()

find_package(Python3 COMPONENTS Interpreter REQUIRED)

get_filename_component(PROJ ${CMAKE_CURRENT_LIST_DIR}/../.. ABSOLUTE)
# The test tree every kind is globbed from.  Defaults to the repository's own
# tests/, and the driver overrides it with -DTESTS_ROOT=<abs path> for
# ``test.py run --dir`` — spelled on EVERY configure, like every other axis,
# because a cached CMake value is not cleared by omitting its -D.  It stays a
# cache variable so a top-level project (an e2e_multi dir including this file
# through tests/cmake/alforce_test.cmake) can also set it before including.
set(TESTS_ROOT "${PROJ}/tests" CACHE PATH "root of the test tree to build")
set(TESTS   ${TESTS_ROOT})
set(HELPERS ${CMAKE_CURRENT_LIST_DIR})
set(PIPELINE ${PROJ}/scripts_v2/run_pipeline.py)
set(F2C_DIFF ${PROJ}/scripts_v2/util/f2c_diff.py)
set(GEN  ${CMAKE_BINARY_DIR}/gen)
set(WORK ${CMAKE_BINARY_DIR}/work)
file(MAKE_DIRECTORY ${GEN} ${WORK})

# A few tests read a sample input file by bare name; the original copied the
# samples into the build directory so the process finds them at its CWD.
# Guarded: file(COPY) on a missing source is a hard configure error, and an
# alternative test tree (--dir) need not carry this convenience directory.
#
# Each program now runs in an ISOLATED cwd (gen/<name>/ref and gen/<name>/cpp,
# see emit_out.py / verify.py), so the samples are handed to those two
# directories per test instead of to the shared build root.  Copying only to
# the root would have left a bare-name read finding nothing at all.
if(IS_DIRECTORY "${TESTS}/input_file_sample")
    set(F2C_INPUT_SAMPLES "${TESTS}/input_file_sample/")
else()
    set(F2C_INPUT_SAMPLES "")
endif()

# Configuration axes, set from the driver (mirrors the 4 configs).
set(FC_COMPILER "gfortran" CACHE STRING "Fortran compiler short name")
option(INT8 "8-byte default integer/real" OFF)
set(FC_SHORT "${FC_COMPILER}")
# Two different arg sets, and the difference is load-bearing.  The CONVERSION
# gets both flags (the reference is built with -fdefault-integer-8 AND
# -fdefault-real-8).  The codegen CHECK gets only --int8 — that is what the
# original passed to f2c_check.py, and giving it --real8 changes which
# CHECK[IFORT]/CHECK assertion variants match, turning 62 green checks red.
set(INT8_ARGS "")
if(INT8)
    set(INT8_ARGS "--int8")
endif()
set(CONVERT_ARGS ${INT8_ARGS})
if(REAL8)
    list(APPEND CONVERT_ARGS "--real8")
endif()

# ── Fortran reference flags (identical to the original alforce_setup) ─────
# Legacy/out-of-bounds fixtures need these; -finit-local-zero is a code-gen
# flag the reference build passes and the conversion must match.
option(REAL8 "REAL is 8 bytes" OFF)
option(GFORTRAN_DP8 "gfortran -r8: keep DOUBLE PRECISION at 8 bytes" OFF)
if(FC_COMPILER MATCHES "gfortran")
    set(FORT_BASE "-std=legacy -fcray-pointer -fallow-argument-mismatch -fallow-invalid-boz -fdec -finit-character=32 -finit-local-zero -fPIE -w")
    set(FORT_MOD_PREFIX "-J")
    if(INT8)
        set(FORT_INT8 " -fdefault-integer-8")
    endif()
    if(REAL8)
        set(FORT_REAL8 " -fdefault-real-8")
        if(GFORTRAN_DP8)
            set(FORT_REAL8 "${FORT_REAL8} -fdefault-double-8")
        endif()
    endif()
elseif(FC_COMPILER MATCHES "ifort")
    set(FORT_BASE "-zero -fpscomp:general -assume:byterecl -w -fPIE")
    set(FORT_MOD_PREFIX "-module")
    if(INT8)
        set(FORT_INT8 " -i8")
    endif()
    if(REAL8)
        set(FORT_REAL8 " -r8")
    endif()
else()
    set(FORT_BASE "")
    set(FORT_MOD_PREFIX "-J")
endif()
set(F2C_MODULES_DIR "${CMAKE_BINARY_DIR}/modules")
file(MAKE_DIRECTORY "${F2C_MODULES_DIR}")
set(F2C_FORT_FLAGS "${FORT_BASE}${FORT_INT8}${FORT_REAL8}")
set(F2C_FORT_FLAGS "${F2C_FORT_FLAGS} -I${TESTS} -I${TESTS}/include -I${F2C_MODULES_DIR}")
set(CMAKE_Fortran_FLAGS "${F2C_FORT_FLAGS}" CACHE STRING "Fortran compiler flags" FORCE)

# ── BLAS for the runtime's MATMUL (vendored, part of the measurement) ─────
# The generated code's MATMUL dispatches to CBLAS, so any TU that calls it has
# an undefined cblas_* reference; the library is linked ONLY onto generated-code
# targets, and ONLY under gfortran (the vendored OpenBLAS is a gfortran build —
# its DT_NEEDED carries libgfortran.so.5, which must not share a process with
# ifort's Fortran runtime).  When the link is absent, F2C_NO_BLAS makes the
# runtime dispatch to its portable kernel instead; gating the link WITHOUT the
# define is the exact state that produced 10 CPP_BUILD_FAILs per ifort config.
# Reference executables NEVER link it (they are where the goldens come from).
set(F2C_BLAS_DIR "${PROJ}/3rd/openblas/lib")
find_library(F2C_SYSTEM_OPENBLAS NAMES openblas)
if(EXISTS "${F2C_BLAS_DIR}/libopenblas.so" AND FC_COMPILER MATCHES "gfortran")
    set(F2C_BLAS_LINK_FLAGS
        "${F2C_BLAS_DIR}/libopenblas.so" "-Wl,-rpath,${F2C_BLAS_DIR}")
    set(F2C_BLAS_DEFS "")
elseif(F2C_SYSTEM_OPENBLAS AND FC_COMPILER MATCHES "gfortran")
    set(F2C_BLAS_LINK_FLAGS "${F2C_SYSTEM_OPENBLAS}")
    set(F2C_BLAS_DEFS "")
else()
    set(F2C_BLAS_LINK_FLAGS "")
    set(F2C_BLAS_DEFS "F2C_NO_BLAS")
endif()

set(F2C_IFORT_RUNTIME_LINK "")
if(FC_COMPILER MATCHES "ifort")
    find_library(_f2c_ifport NAMES ifport HINTS ${CMAKE_Fortran_IMPLICIT_LINK_DIRECTORIES})
    find_library(_f2c_ifcore NAMES ifcoremt ifcore HINTS ${CMAKE_Fortran_IMPLICIT_LINK_DIRECTORIES})
    if(_f2c_ifport AND _f2c_ifcore)
        get_filename_component(_f2c_ifort_libdir "${_f2c_ifport}" DIRECTORY)
        set(F2C_IFORT_RUNTIME_LINK
            "-L${_f2c_ifort_libdir}" "-Wl,-rpath,${_f2c_ifort_libdir}"
            "-Wl,--as-needed" "${_f2c_ifport}" "${_f2c_ifcore}" "-Wl,--no-as-needed")
    endif()
endif()

# The converter's true inputs are the pipeline sources under `src/`.
# Runtime headers are inputs of the C++ compile edges, which track them through
# compiler depfiles; they cannot affect emitted C++ and must not dirty every
# conversion when a runtime header changes. Re-globbed at configure time, so
# adding a pass needs no reconfigure.
#
# NOT `${PROJ}/scripts_v2/*.py`.  That glob was here, and it made every `.cpp`
# in every corpus stale whenever anything under `scripts_v2/` was touched —
# including the EDD DRIVER (`edd/f2c.py`, the verdict and state logic) and
# `test.py`.  Neither is on the convert edge at all: the edge runs
# `helpers/convert.py`, which `subprocess`-invokes `run_pipeline.py`, and that
# file imports exactly one thing — `src.pipeline`.  Nothing under `src/`
# imports `scripts_v2` back.  Measured after editing `scripts_v2/edd/f2c.py`:
# `ninja -n` reported 13001 dirty edges for a change that cannot alter a
# single emitted byte, and a full run paid for a cache-cold reconversion.
#
# `run_pipeline.py` itself stays: it is the entry point the edge names.
file(GLOB_RECURSE PIPELINE_DEPS CONFIGURE_DEPENDS
     ${PROJ}/src/alforce/*.py ${PROJ}/scripts_v2/run_pipeline.py)
# The helper the edge actually executes — a change to IT does invalidate the
# output, and it was not covered by the glob above (it lives in flow/, not at
# scripts_v2's root).
list(APPEND PIPELINE_DEPS ${PROJ}/scripts_v2/flow/convert.py)

# The variables an e2e_multi CMakeLists reads before it includes the compat
# file (it spells ${F2C_PROJ_ROOT} in its own add_custom_command, which comes
# FIRST).  The original published them from a top-level cache var for exactly
# this reason.
set(F2C_PROJ_ROOT  "${PROJ}"             CACHE INTERNAL "" FORCE)
set(F2C_BINARY_DIR "${CMAKE_BINARY_DIR}")
set(F2C_PYTHON_EXECUTABLE "${Python3_EXECUTABLE}" CACHE INTERNAL "")
set(F2C_PIPELINE_DEPS "${PIPELINE_DEPS}")
# Mirror runtime headers by content into the build tree so branch switches /
# merges that touch unchanged headers never trigger spurious full C++ rebuilds.
set(F2C_RUNTIME_ROOT "${CMAKE_BINARY_DIR}/_runtime_mirror")
get_property(_flow_rt_synced GLOBAL PROPERTY _flow_runtime_synced)
if(NOT _flow_rt_synced)
    execute_process(
        COMMAND ${Python3_EXECUTABLE} ${HELPERS}/runtime_sync.py
                "${PROJ}/src/alforce/runtime" "${F2C_RUNTIME_ROOT}"
        RESULT_VARIABLE _sync_rc)
    if(NOT _sync_rc EQUAL 0)
        message(FATAL_ERROR "runtime_sync.py failed (rc=${_sync_rc})")
    endif()
    set_property(GLOBAL PROPERTY _flow_runtime_synced TRUE)
endif()
# Put the mirror ahead of any ${F2C_PROJ_ROOT}/src/alforce include path added
# by e2e_multi subdirectories so every target resolves runtime/*.h here.
include_directories(BEFORE "${F2C_RUNTIME_ROOT}")
file(GLOB_RECURSE F2C_RUNTIME_HDRS CONFIGURE_DEPENDS ${F2C_RUNTIME_ROOT}/runtime/*.h)

# Define compiler/ABI runtime macros outside the target guard so every
# directory scope passes matching definitions when reusing f2c_runtime_pch.
if(FC_COMPILER MATCHES "ifort")
    set(F2C_RT_DEFS F2C_COMPILER_IFORT F2C_ABI_IFORT)
else()
    set(F2C_RT_DEFS F2C_COMPILER_GFORTRAN F2C_ABI_GFORTRAN F2C_FC_GFORTRAN)
endif()

enable_testing()

# Aggregate targets the e2e_multi directories attach their own targets to.
# ALL: a directory calls add_dependencies(all_convert ...) and expects the
# default build to run it — that is how its conversion happens at all.
if(NOT TARGET all_fortran)
    add_custom_target(all_fortran ALL)
    add_custom_target(all_cpp ALL)
    add_custom_target(all_convert ALL)
endif()

if(NOT TARGET f2c_runtime_lib)
    add_library(f2c_runtime_lib STATIC ${HELPERS}/f2c_runtime_impl.cpp)
    target_include_directories(f2c_runtime_lib PRIVATE ${F2C_RUNTIME_ROOT})
    target_compile_definitions(f2c_runtime_lib PRIVATE ${F2C_RT_DEFS} ${F2C_BLAS_DEFS})

    add_library(f2c_runtime_pch STATIC ${HELPERS}/f2c_pch_stub.cpp)
    target_include_directories(f2c_runtime_pch PRIVATE ${F2C_RUNTIME_ROOT})
    target_compile_definitions(f2c_runtime_pch PRIVATE ${F2C_RT_DEFS} ${F2C_BLAS_DEFS} F2C_RUNTIME_EXTERN)
    target_precompile_headers(f2c_runtime_pch PRIVATE
        <cstdint> <cstddef> <cstdio> <cstdlib> <cerrno> <cmath> <limits>
        <cstring> <cstdarg> <type_traits> <vector> <algorithm> <functional>
        <string> <complex> <memory> <array> <unordered_map> <unordered_set>
        <map> <sstream> <iostream> <iomanip> <tuple> <utility> <mutex>
        "${F2C_RUNTIME_ROOT}/runtime/common.h"
        "${F2C_RUNTIME_ROOT}/runtime/abi_mangle.h")
endif()

# The transpiler's include path, shared by every conversion site (flow_convert
# and the generated-e2e fixture).  A Fortran `include` is resolved by the
# transpiler, so it needs the same -I paths the reference compiler gets;
# --finit-local-zero mirrors the reference build's code-generation flag.
set(PIPELINE_INCLUDE_FLAGS
    --include-dir ${TESTS} --include-dir ${TESTS}/e2e_single
    --include-dir ${TESTS}/include)
if(FC_COMPILER MATCHES "gfortran")
    list(APPEND PIPELINE_INCLUDE_FLAGS --finit-local-zero)
endif()

# ── helpers ──────────────────────────────────────────────────────────────
function(flow_has_common OUT SRC)
    set(${OUT} FALSE PARENT_SCOPE)
    file(READ "${SRC}" _content)
    string(REPLACE "\n" ";" _lines "${_content}")
    foreach(_l IN LISTS _lines)
        if(_l MATCHES "^[^cC*!][^!]*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]*/")
            set(${OUT} TRUE PARENT_SCOPE)
            return()
        endif()
    endforeach()
endfunction()

# Convert <srcs> into gen/<NAME>/, content-aware.  Sets CONVERT_OUT in the
# caller's scope.  A COMMON block also emits common_blocks.{cpp,h}.
function(flow_convert NAME OUTVAR SRC_LIST)
    set(G ${GEN}/${NAME})
    set(W ${WORK}/${NAME}/out)
    file(MAKE_DIRECTORY ${G})
    set(_common FALSE)
    foreach(s ${SRC_LIST})
        flow_has_common(_c "${s}")
        if(_c)
            set(_common TRUE)
        endif()
    endforeach()
    set(_outs "")
    foreach(s ${SRC_LIST})
        get_filename_component(b "${s}" NAME_WE)
        list(APPEND _outs ${G}/${b}.cpp ${G}/${b}.h)
    endforeach()
    if(_common)
        list(APPEND _outs ${G}/common_blocks.cpp ${G}/common_blocks.h)
    endif()
    # The transpiler's own argv — NOT the compiler's.  A Fortran `include` is
    # resolved by the transpiler, so it needs the same -I paths the reference
    # compiler gets, or the INCLUDE'd text passes through into the C++ (a
    # missing include resolves to a zero-valued implicit and the run DIFFs);
    # --fno-automatic and --finit-local-zero are code-generation decisions the
    # same markers make for the reference build and must reach the converter.
    # The marker is read here because it is per-source; the fixed paths and
    # flag come from the one shared list.
    set(_pflags ${PIPELINE_INCLUDE_FLAGS})
    foreach(s ${SRC_LIST})
        file(STRINGS "${s}" _fno REGEX "NEEDS_FNO_AUTOMATIC")
        if(_fno)
            list(APPEND _pflags "--fno-automatic")
            break()
        endif()
    endforeach()
    # A test directory's own include layout (e2e_multi subdirs carry these);
    # functions do not open a directory scope, so this is the caller's dir.
    foreach(_d include inc)
        if(IS_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/${_d}")
            list(APPEND _pflags "--include-dir" "${CMAKE_CURRENT_SOURCE_DIR}/${_d}")
        endif()
    endforeach()
    add_custom_command(
        OUTPUT  ${_outs}
        COMMAND ${Python3_EXECUTABLE} ${HELPERS}/convert.py
                ${PIPELINE} ${SRC_LIST} -- ${WORK}/${NAME} ${W} ${G}
                ${FC_SHORT} ${CONVERT_ARGS} ${_pflags}
        DEPENDS ${SRC_LIST} ${PIPELINE_DEPS}
        COMMENT "[f2c] ${NAME}")
    set(${OUTVAR} ${_outs} PARENT_SCOPE)
    set(${OUTVAR}_COMMON ${_common} PARENT_SCOPE)
endfunction()

# Like flow_convert, but the single build output is a marker file.  A
# multi-file check converts sources that deliberately share a basename, so
# per-file outputs would collide in the graph; convert.py touches .done only
# when it wrote something, so pruning still follows content.
function(flow_convert_marker NAME OUTVAR SRC_LIST)
    set(G ${GEN}/${NAME})
    set(W ${WORK}/${NAME}/out)
    file(MAKE_DIRECTORY ${G})
    add_custom_command(
        OUTPUT  ${G}/.done
        COMMAND ${Python3_EXECUTABLE} ${HELPERS}/convert.py
                ${PIPELINE} ${SRC_LIST} -- ${WORK}/${NAME} ${W} ${G}
                ${FC_SHORT} ${CONVERT_ARGS} ${PIPELINE_INCLUDE_FLAGS}
        DEPENDS ${SRC_LIST} ${PIPELINE_DEPS}
        COMMENT "[f2c] ${NAME}")
    set(${OUTVAR} ${G}/.done PARENT_SCOPE)
endfunction()

# ── e2e (single or multi): ref exe + convert + cpp exe + golden + verdict ─
function(flow_add_e2e NAME FORT_SRCS CPP_SRCS)
    set(G ${GEN}/${NAME})
    file(MAKE_DIRECTORY ${G})
    # Sample inputs for a bare-name read (``input.txt``) are populated into
    # isolated per-run working directories by emit_out.py / f2c_diff.py.
    # A CODEGEN_CHECK source is converted and asserted structurally — it has no
    # runnable main program, so linking an executable would fail on `main`.
    # The original alforce_add_single dispatched on this marker the same way,
    # which is why the marker appears inside e2e_single/ too.
    foreach(s ${FORT_SRCS} ${CPP_SRCS})
        file(STRINGS "${s}" _ck REGEX "CODEGEN_CHECK")
        if(_ck)
            flow_convert(${NAME} CONVERT_OUT "${s}")
            # The structural assertion is the verdict, and it is recorded as a
            # build artifact like every other kind's.  But the assertion LIVES
            # IN THE SOURCE: f2c_check.py reads the ``CHECK:`` lines out of
            # ``${s}``.  So the source is a dependency of the verdict, not just
            # the generated output — editing an assertion alone re-runs it.
            # (Depending on the output alone silently kept the old verdict: an
            # unchanged source re-converts to identical bytes, so the convert
            # edge never touches its ``.done`` stamp and ninja prunes the
            # verdict.  Measured: source 12:01:23, .done 11:43:34.)
            add_custom_command(
                OUTPUT ${G}/verdict.txt
                COMMAND ${Python3_EXECUTABLE} ${HELPERS}/make_verdict.py
                        ${G}/verdict.txt 120 --
                        ${Python3_EXECUTABLE} ${PROJ}/scripts_v2/util/f2c_check.py
                        --name "${NAME}" --src "${s}"
                        --build-dir "${CMAKE_BINARY_DIR}" --fc "${FC_SHORT}"
                        ${INT8_ARGS}
                DEPENDS ${CONVERT_OUT} "${s}"
                        "${PROJ}/scripts_v2/util/f2c_check.py"
                COMMENT "[check] ${NAME}")
            add_custom_target(f2c_${NAME}_verdict ALL DEPENDS ${G}/verdict.txt)
            add_test(NAME "${NAME}"
                     COMMAND ${Python3_EXECUTABLE} ${HELPERS}/assert_verdict.py
                             ${G}/verdict.txt)
            set_tests_properties("${NAME}" PROPERTIES TIMEOUT 120
                                 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
            return()
        endif()
    endforeach()
    # Source-file properties MUST be set BEFORE add_executable — CMake decides
    # per-file preprocessing when the target is created.
    # Per-file flags declared by markers in the source (same vocabulary the
    # original alforce_add_single honored).
    foreach(s ${FORT_SRCS} ${CPP_SRCS})
        file(STRINGS "${s}" _tags REGEX "NEEDS_(FNO_AUTOMATIC|NO_PREPROCESS|FIXED_FORMAT|NO_IMPLICIT_SAVE|NO_INIT_ZERO|FNO_INLINE|BOUNDS_CHECK)")
        foreach(_tag ${_tags})
            if(_tag MATCHES "BOUNDS_CHECK")
                # The source's own ``dg-options`` asks for -fbounds-check.
                # Honouring it is not a relaxation: it is the condition the
                # case was written against.  Measured on
                # gap_dg_cray_pointers_2, whose dg-options are
                # ``-O3 -fcray-pointer -fbounds-check -fno-inline``.
                if(FC_COMPILER MATCHES "gfortran")
                    set_source_files_properties("${s}" PROPERTIES COMPILE_FLAGS
                        "-fbounds-check")
                endif()
            elseif(_tag MATCHES "FNO_INLINE")
                # A source that VIOLATES FORTRAN'S ALIAS RULES, where a
                # correct answer depends on the reference compiler NOT
                # inlining across the aliased accesses.  The configuration
                # builds the reference at -O3, and the result is not merely
                # slower but WRONG: gap_dg_cray_pointers_2 reports 312 of its
                # own checks as failures at -O3, 468 at -O2, and none at -O0
                # or at -O3 with -fno-inline (all four measured).  Its own
                # header says so — "Some of the test cases violate Fortran's
                # alias rules; the '-fno-inline option' for now prevents
                # failures".
                #
                # -fno-strict-aliasing does NOT fix it (312 still), so the
                # trigger is INLINING, not type-based alias analysis.
                #
                # BOTH compilers spell the flag the same way and both need it:
                # ifort at -O3 reports 468 of its own checks as failures and
                # 0 with -fno-inline (-Ob0 does not help; measured).
                #
                # The marker applies to the REFERENCE build only.  The C++
                # side keeps the configuration's flags: this states what the
                # golden means, it does not hide a difference on our side.
                set_source_files_properties("${s}" PROPERTIES COMPILE_FLAGS
                    "-fno-inline")
            elseif(_tag MATCHES "NO_INIT_ZERO")
                # The configuration's FORT_BASE initialises every local
                # variable and every CHARACTER (-finit-local-zero,
                # -finit-character=32).  That is per-ELEMENT work, so a
                # declaration whose extent is a compile-time HUGE() makes it
                # unbounded: `character(0) :: h4(1:minval([(1,i=1,0)],1))` is
                # an array of HUGE(1) zero-byte elements (F2018 16.9.134
                # Case (iii)), and initialising them one by one never
                # finishes at -i8 (measured on the REFERENCE build:
                # gap_dg_array_constructor_22, 25 s then SIGKILL with the
                # init flags, 5 ms without).
                #
                # The marker turns them back off for THIS source only.  It
                # does not weaken anything the case asserts: the extent and
                # the result length are the same either way.
                if(FC_COMPILER MATCHES "gfortran")
                    set_source_files_properties("${s}" PROPERTIES COMPILE_FLAGS
                        "-finit-character=0 -fno-init-local-zero")
                endif()
            elseif(_tag MATCHES "NO_PREPROCESS")
                set_source_files_properties("${s}" PROPERTIES Fortran_PREPROCESS OFF)
            elseif(_tag MATCHES "FNO_AUTOMATIC")
                if(FC_COMPILER MATCHES "gfortran")
                    set_source_files_properties("${s}" PROPERTIES COMPILE_FLAGS "-fno-automatic")
                else()
                    set_source_files_properties("${s}" PROPERTIES COMPILE_FLAGS "-save")
                endif()
            elseif(_tag MATCHES "FIXED_FORMAT")
                if(FC_COMPILER MATCHES "gfortran")
                    set_source_files_properties("${s}" PROPERTIES COMPILE_FLAGS "-ffixed-form")
                else()
                    set_source_files_properties("${s}" PROPERTIES COMPILE_FLAGS "-fixed")
                endif()
            elseif(_tag MATCHES "NO_IMPLICIT_SAVE")
                if(FC_COMPILER MATCHES "gfortran")
                    set_source_files_properties("${s}" PROPERTIES COMPILE_FLAGS "-fautomatic")
                endif()
            endif()
        endforeach()
    endforeach()
    # Fortran reference executable (CMake's own native dependency).
    add_executable(f2c_${NAME}_${FC_COMPILER} ${FORT_SRCS} ${CPP_SRCS})
    # Per-target module dir: two tests may declare the same module name, and a
    # shared directory makes Ninja refuse the graph ("multiple rules generate
    # X.mod").  Same property the original alforce_add_single set.
    set_target_properties(f2c_${NAME}_${FC_COMPILER} PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY ${G}
        Fortran_MODULE_DIRECTORY ${G}/modules)
    # Golden output = run the reference.  Depends ONLY on the reference, so a
    # transpiler edit never dirties this edge (the truncation).
    # The run is BOUNDED, and its outcome is recorded beside the golden: a
    # reference that hangs would otherwise block this edge forever, and no
    # ctest TIMEOUT reaches a build-time command.  `ref_status.txt` is what
    # carries that outcome to the verdict, which reads it before the golden.
    # A timed-out reference writes no capture, so this edge stays dirty and
    # re-runs (its 60s bound again) on every build until the reference is
    # fixed: visible and bounded, where the wedge was neither.
    #
    # The runner itself is a dependency: the record's FORMAT is part of what
    # the verdict reads (`ok <status>` carries the reference compiler's exit,
    # which is the expectation when the source declares none), so a change to
    # the writer must invalidate every capture written by the old one.  A
    # golden whose record predates its reader is exactly the stale-artifact
    # class this edge's OUTPUT pair exists to prevent.
    add_custom_command(
        OUTPUT  ${G}/ref.txt ${G}/ref_status.txt
        COMMAND ${Python3_EXECUTABLE} ${HELPERS}/emit_out.py
                $<TARGET_FILE:f2c_${NAME}_${FC_COMPILER}> ${G}/ref.txt
                ${G}/ref_status.txt
        DEPENDS f2c_${NAME}_${FC_COMPILER} ${HELPERS}/emit_out.py
        COMMENT "[ref] ${NAME}")
    # Convert the sources listed for conversion.
    flow_convert(${NAME} CONVERT_OUT "${CPP_SRCS}")
    set_source_files_properties(${CONVERT_OUT} PROPERTIES GENERATED TRUE)
    # C++ executable: converted .cpp + any native Fortran sources.
    set(_cpp "")
    foreach(s ${CPP_SRCS})
        get_filename_component(b "${s}" NAME_WE)
        list(APPEND _cpp ${G}/${b}.cpp)
    endforeach()
    if(${NAME}_COMMON)
        list(APPEND _cpp ${G}/common_blocks.cpp)
    endif()
    set(_native "")
    foreach(s ${FORT_SRCS})
        list(FIND CPP_SRCS "${s}" _i)
        if(_i EQUAL -1)
            list(APPEND _native "${s}")
        endif()
    endforeach()
    add_executable(f2c_${NAME}_cpp ${_cpp} ${_native})
    set(_cpp_link_lang CXX)
    if(_native)
        set(_cpp_link_lang Fortran)
    endif()
    set_target_properties(f2c_${NAME}_cpp PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY ${G}
        Fortran_MODULE_DIRECTORY ${G}/modules/cpp
        LINKER_LANGUAGE ${_cpp_link_lang})
    # NOT ${G}: a quoted include resolves against the .cpp's own dir, so the
    # generated <name>.h is found without putting gen/ on the -I path — which
    # would let a test called "errno" shadow the system <errno.h>.
    target_include_directories(f2c_${NAME}_cpp PRIVATE ${F2C_RUNTIME_ROOT})
    if(_native)
        target_link_libraries(f2c_${NAME}_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
        target_compile_definitions(f2c_${NAME}_cpp PRIVATE ${F2C_BLAS_DEFS})
    else()
        target_link_libraries(f2c_${NAME}_cpp PRIVATE f2c_runtime_lib m stdc++ ${F2C_BLAS_LINK_FLAGS} ${F2C_IFORT_RUNTIME_LINK})
        target_compile_definitions(f2c_${NAME}_cpp PRIVATE ${F2C_RT_DEFS} ${F2C_BLAS_DEFS} F2C_RUNTIME_EXTERN)
        target_precompile_headers(f2c_${NAME}_cpp REUSE_FROM f2c_runtime_pch)
    endif()

    # Optional branch-aware macro matrix.  The transpiler output above is
    # deliberately shared by every row: only the reference and generated C++
    # compilation environments vary.  A sidecar next to one source declares
    # additional rows as `label|-DMACRO[=VALUE] -UOTHER`.
    set(_matrix_file "")
    foreach(_s ${FORT_SRCS} ${CPP_SRCS})
        if(EXISTS "${_s}.branch")
            if(_matrix_file AND NOT _matrix_file STREQUAL "${_s}.branch")
                message(FATAL_ERROR
                    "${NAME}: only one .branch matrix per e2e test is supported")
            endif()
            set(_matrix_file "${_s}.branch")
        endif()
    endforeach()
    set(_matrix_args "")
    set(_matrix_deps "")
    set(_matrix_lines "")
    if(_matrix_file)
        file(STRINGS "${_matrix_file}" _matrix_lines)
        set(_matrix_row_count 0)
        set(_matrix_labels "")
        foreach(_line IN LISTS _matrix_lines)
            string(STRIP "${_line}" _line)
            if(NOT _line OR _line MATCHES "^#")
                continue()
            endif()
            if(NOT _line MATCHES "^([A-Za-z][A-Za-z0-9_]*)\\|(.+)$")
                message(FATAL_ERROR
                    "${_matrix_file}: expected label|FLAGS, got '${_line}'")
            endif()
            set(_label "${CMAKE_MATCH_1}")
            set(_flag_text "${CMAKE_MATCH_2}")
            if(_label IN_LIST _matrix_labels)
                message(FATAL_ERROR
                    "${_matrix_file}: duplicate matrix label '${_label}'")
            endif()
            list(APPEND _matrix_labels "${_label}")
            math(EXPR _matrix_row_count "${_matrix_row_count} + 1")
            separate_arguments(_matrix_flags UNIX_COMMAND "${_flag_text}")
            foreach(_flag IN LISTS _matrix_flags)
                if(NOT _flag MATCHES "^-D[A-Za-z_][A-Za-z0-9_]*(\\([^()]*\\))?(=.*)?$"
                   AND NOT _flag MATCHES "^-U[A-Za-z_][A-Za-z0-9_]*$")
                    message(FATAL_ERROR
                        "${_matrix_file}: unsupported macro flag '${_flag}'")
                endif()
            endforeach()

            set(_ref_target "f2c_${NAME}_matrix_${_label}_ref")
            add_executable(${_ref_target} ${FORT_SRCS} ${CPP_SRCS})
            set_target_properties(${_ref_target} PROPERTIES
                RUNTIME_OUTPUT_DIRECTORY "${G}"
                Fortran_MODULE_DIRECTORY "${G}/modules/ref_${_label}")
            target_compile_options(${_ref_target} PRIVATE ${_matrix_flags})
            set(_ref "${G}/matrix/${_label}/ref.txt")
            set(_ref_status "${G}/matrix/${_label}/ref_status.txt")
            add_custom_command(
                OUTPUT "${_ref}" "${_ref_status}"
                COMMAND ${Python3_EXECUTABLE} ${HELPERS}/emit_out.py
                        $<TARGET_FILE:${_ref_target}> "${_ref}"
                        "${_ref_status}"
                DEPENDS ${_ref_target} ${HELPERS}/emit_out.py
                COMMENT "[ref:${_label}] ${NAME}")

            set(_cpp_target "f2c_${NAME}_matrix_${_label}_cpp")
            add_executable(${_cpp_target} ${_cpp} ${_native})
            set_target_properties(${_cpp_target} PROPERTIES
                RUNTIME_OUTPUT_DIRECTORY "${G}"
                Fortran_MODULE_DIRECTORY "${G}/modules/cpp_${_label}"
                LINKER_LANGUAGE Fortran)
            target_include_directories(${_cpp_target} PRIVATE ${F2C_RUNTIME_ROOT})
            target_link_libraries(${_cpp_target} PRIVATE
                m stdc++ ${F2C_BLAS_LINK_FLAGS})
            target_compile_definitions(${_cpp_target} PRIVATE ${F2C_BLAS_DEFS})
            target_compile_options(${_cpp_target} PRIVATE ${_matrix_flags})
            list(APPEND _matrix_args "${_label}"
                "$<TARGET_FILE:${_cpp_target}>" "${_ref}" "${_ref_status}")
            list(APPEND _matrix_deps ${_cpp_target} "${_ref}" "${_ref_status}")
        endforeach()
        if(_matrix_row_count EQUAL 0)
            message(FATAL_ERROR "${_matrix_file}: macro matrix has no rows")
        endif()
    endif()

    if(_matrix_file)
        set(_verify_command
            COMMAND ${Python3_EXECUTABLE} ${HELPERS}/verify_matrix.py
                    "${NAME}" "${G}/verdict.txt" ${HELPERS}/verify.py
                    $<TARGET_FILE:f2c_${NAME}_cpp> "${G}/ref.txt"
                    "${G}/ref_status.txt" ${_matrix_args})
    else()
        set(_verify_command
            COMMAND ${Python3_EXECUTABLE} ${HELPERS}/verify.py
                    "${NAME}" $<TARGET_FILE:f2c_${NAME}_cpp>
                    ${G}/ref.txt ${G}/verdict.txt ${G}/ref_status.txt)
    endif()
    add_custom_command(
        OUTPUT  ${G}/verdict.txt
        ${_verify_command}
        # The generated .cpp and the sources it is compared against are
        # dependencies of the VERDICT too, exactly as on the codegen_check
        # edge above — a verdict that does not name the file its conversion
        # was supposed to write can be served by a stale one.  This is the
        # BELT, not the fix: a MISSING dependency contributes mtime 0 and
        # cannot fail an edge, so listing it here cannot turn "the conversion
        # produced no .cpp" into a FAILED.  That is convert.py's job, which
        # exits non-zero when a source the pipeline accepted produced no C++.
        DEPENDS f2c_${NAME}_cpp ${G}/ref.txt ${G}/ref_status.txt
                ${CONVERT_OUT} ${CPP_SRCS}
                ${_matrix_file} ${_matrix_deps}
                ${HELPERS}/verify_matrix.py
                ${HELPERS}/verify.py ${PROJ}/scripts_v2/util/f2c_diff.py
        COMMENT "[diff] ${NAME}")
    add_custom_target(f2c_${NAME}_verdict ALL DEPENDS ${G}/verdict.txt)
    add_test(NAME "${NAME}"
             COMMAND ${Python3_EXECUTABLE} ${HELPERS}/assert_verdict.py
                     ${G}/verdict.txt)
endfunction()

# ── codegen_check: convert + CHECK assertions, no executable ─────────────
function(flow_add_codegen_check NAME SRC)
    get_filename_component(SRC "${SRC}" ABSOLUTE)
    set(G ${GEN}/${NAME})
    file(MAKE_DIRECTORY ${G})
    flow_convert(${NAME} CONVERT_OUT "${SRC}")
    add_custom_command(
        OUTPUT ${G}/verdict.txt
        COMMAND ${Python3_EXECUTABLE} ${HELPERS}/make_verdict.py
                ${G}/verdict.txt 120 --
                ${Python3_EXECUTABLE} ${PROJ}/scripts_v2/util/f2c_check.py
                --name "${NAME}" --src "${SRC}"
                --build-dir "${CMAKE_BINARY_DIR}" --fc "${FC_SHORT}"
                ${INT8_ARGS}
        DEPENDS ${CONVERT_OUT} "${SRC}"
                "${PROJ}/scripts_v2/util/f2c_check.py"
        COMMENT "[check] ${NAME}")
    add_custom_target(f2c_${NAME}_verdict ALL DEPENDS ${G}/verdict.txt)
    add_test(NAME "${NAME}"
             COMMAND ${Python3_EXECUTABLE} ${HELPERS}/assert_verdict.py
                     ${G}/verdict.txt)
    set_tests_properties("${NAME}" PROPERTIES TIMEOUT 120
                         WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
endfunction()

# ── runtime probe: compile the .cpp; its exit status becomes the verdict ──
function(flow_add_runtime NAME SRC)
    get_filename_component(SRC "${SRC}" ABSOLUTE)
    set(G ${GEN}/${NAME})
    add_executable(f2c_${NAME}_cpp "${SRC}")
    set_target_properties(f2c_${NAME}_cpp PROPERTIES RUNTIME_OUTPUT_DIRECTORY ${G})
    target_include_directories(f2c_${NAME}_cpp PRIVATE ${F2C_RUNTIME_ROOT})
    target_link_libraries(f2c_${NAME}_cpp PRIVATE m ${F2C_BLAS_LINK_FLAGS})
    target_compile_definitions(f2c_${NAME}_cpp PRIVATE ${F2C_BLAS_DEFS})
    target_compile_options(f2c_${NAME}_cpp PRIVATE -Wall -Wextra -Wpedantic -Werror)
    add_custom_command(
        OUTPUT ${G}/verdict.txt
        COMMAND ${Python3_EXECUTABLE} ${HELPERS}/make_verdict.py
                ${G}/verdict.txt 120 -- $<TARGET_FILE:f2c_${NAME}_cpp>
        DEPENDS f2c_${NAME}_cpp COMMENT "[run] ${NAME}")
    add_custom_target(f2c_${NAME}_verdict ALL DEPENDS ${G}/verdict.txt)
    add_test(NAME "${NAME}"
             COMMAND ${Python3_EXECUTABLE} ${HELPERS}/assert_verdict.py
                     ${G}/verdict.txt)
    set_tests_properties("${NAME}" PROPERTIES TIMEOUT 120
                         WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
endfunction()

# ── register ─────────────────────────────────────────────────────────────
set(ONLY "" CACHE STRING "comma list of test names to register (default all)")
string(REPLACE "," ";" ONLY "${ONLY}")
set(SKIP "" CACHE STRING "names never registered (blacklist)")
string(REPLACE "," ";" SKIP "${SKIP}")

function(alforce_declare_not_applicable)
    get_filename_component(_name "${CMAKE_CURRENT_SOURCE_DIR}" NAME)
    foreach(_cfg ${ARGN})
        file(APPEND "${CMAKE_BINARY_DIR}/f2c_not_applicable.txt"
             "${_cfg} ${_name}\n")
    endforeach()
endfunction()

function(flow_wanted NAME OUT)
    set(${OUT} TRUE PARENT_SCOPE)
    if(NOT ONLY STREQUAL "")
        list(FIND ONLY "${NAME}" _i)
        if(_i EQUAL -1)
            set(${OUT} FALSE PARENT_SCOPE)
            return()
        endif()
    endif()
    if(NOT SKIP STREQUAL "")
        list(FIND SKIP "${NAME}" _i)
        if(NOT _i EQUAL -1)
            set(${OUT} FALSE PARENT_SCOPE)
        endif()
    endif()
endfunction()


# ── generated e2e: tests/e2e_gen/<name>/ (gen.py + check.py) ─────────────
# A single test whose fixture is produced by its own generator, then judged
# cell-by-cell by its own checker against the gfortran reference.  Its C++
# target is the one place that compiles at -O0: the unit is the largest in
# the suite by construction and is never timed, so optimizing it buys
# nothing and costs gigabytes (see tests/unit/
# test_generated_e2e_compiles_unoptimized.py, which asks CMake for the
# command rather than reading this file).
function(flow_add_gen NAME GEN_SCRIPT)
    get_filename_component(_dir "${GEN_SCRIPT}" DIRECTORY)
    set(G ${GEN}/${NAME})
    set(FORT_SRC ${G}/${NAME}.f90)
    execute_process(
        COMMAND ${Python3_EXECUTABLE} "${GEN_SCRIPT}" --help
        RESULT_VARIABLE _gen_help_rc
        OUTPUT_VARIABLE _gen_help_out
        ERROR_QUIET)
    set(_has_shards FALSE)
    if(_gen_help_rc EQUAL 0 AND _gen_help_out MATCHES "(^|[ \t,])--shards([ \t=]|$)")
        set(_has_shards TRUE)
    endif()
    if(_has_shards)
        set(_n_shards 8)
        set(_fort_srcs ${FORT_SRC})
        math(EXPR _last_shard "${_n_shards} - 1")
        foreach(_s RANGE 0 ${_last_shard})
            list(APPEND _fort_srcs ${G}/${NAME}_s${_s}.f90)
        endforeach()
        add_custom_command(
            OUTPUT ${_fort_srcs}
            COMMAND ${CMAKE_COMMAND} -E make_directory ${G}
            COMMAND ${Python3_EXECUTABLE} "${GEN_SCRIPT}" --shards ${_n_shards} -o "${FORT_SRC}"
            DEPENDS "${GEN_SCRIPT}" COMMENT "[gen] ${NAME}")
        set(_cpp_srcs "")
        foreach(_fs ${_fort_srcs})
            get_filename_component(_b "${_fs}" NAME_WE)
            add_custom_command(
                OUTPUT ${G}/${_b}.cpp ${G}/${_b}.h
                COMMAND ${Python3_EXECUTABLE} ${HELPERS}/convert.py
                        ${PIPELINE} ${_fs} -- ${WORK}/${NAME}_${_b} ${WORK}/${NAME}_${_b}/out ${G}
                        ${FC_SHORT} ${CONVERT_ARGS} ${PIPELINE_INCLUDE_FLAGS}
                DEPENDS ${_fs} ${PIPELINE_DEPS} COMMENT "[f2c] ${NAME}/${_b}")
            list(APPEND _cpp_srcs ${G}/${_b}.cpp)
        endforeach()
        add_executable(f2c_${NAME}_${FC_COMPILER} ${_fort_srcs})
        set_source_files_properties(${_fort_srcs} PROPERTIES GENERATED TRUE)
        set_target_properties(f2c_${NAME}_${FC_COMPILER} PROPERTIES
            RUNTIME_OUTPUT_DIRECTORY ${G} Fortran_MODULE_DIRECTORY ${G}/modules)
        add_executable(f2c_${NAME}_cpp ${_cpp_srcs})
        set_source_files_properties(${_cpp_srcs} PROPERTIES GENERATED TRUE)
        set(_gen_link_lang CXX)
        if(FC_COMPILER MATCHES "ifort")
            set(_gen_link_lang Fortran)
        endif()
        set_target_properties(f2c_${NAME}_cpp PROPERTIES
            RUNTIME_OUTPUT_DIRECTORY ${G} Fortran_MODULE_DIRECTORY ${G}/modules
            LINKER_LANGUAGE ${_gen_link_lang})
    else()
        add_custom_command(
            OUTPUT ${FORT_SRC}
            COMMAND ${CMAKE_COMMAND} -E make_directory ${G}
            COMMAND ${Python3_EXECUTABLE} "${GEN_SCRIPT}" -o "${FORT_SRC}"
            DEPENDS "${GEN_SCRIPT}" COMMENT "[gen] ${NAME}")
        add_executable(f2c_${NAME}_${FC_COMPILER} "${FORT_SRC}")
        set_source_files_properties("${FORT_SRC}" PROPERTIES GENERATED TRUE)
        set_target_properties(f2c_${NAME}_${FC_COMPILER} PROPERTIES
            RUNTIME_OUTPUT_DIRECTORY ${G} Fortran_MODULE_DIRECTORY ${G}/modules)
        add_custom_command(
            OUTPUT ${G}/${NAME}.cpp ${G}/${NAME}.h
            COMMAND ${Python3_EXECUTABLE} ${HELPERS}/convert.py
                    ${PIPELINE} ${FORT_SRC} -- ${WORK}/${NAME} ${WORK}/${NAME}/out ${G}
                    ${FC_SHORT} ${CONVERT_ARGS} ${PIPELINE_INCLUDE_FLAGS}
            DEPENDS ${FORT_SRC} ${PIPELINE_DEPS} COMMENT "[f2c] ${NAME}")
        add_executable(f2c_${NAME}_cpp ${G}/${NAME}.cpp)
        set_source_files_properties(${G}/${NAME}.cpp PROPERTIES GENERATED TRUE)
        set_target_properties(f2c_${NAME}_cpp PROPERTIES
            RUNTIME_OUTPUT_DIRECTORY ${G} Fortran_MODULE_DIRECTORY ${G}/modules
            LINKER_LANGUAGE CXX)
    endif()
    target_compile_options(f2c_${NAME}_cpp PRIVATE -O0)
    target_include_directories(f2c_${NAME}_cpp PRIVATE ${F2C_RUNTIME_ROOT})
    target_link_libraries(f2c_${NAME}_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
    target_compile_definitions(f2c_${NAME}_cpp PRIVATE ${F2C_BLAS_DEFS})
    add_custom_command(
        OUTPUT ${G}/verdict.txt
        COMMAND ${Python3_EXECUTABLE} ${HELPERS}/make_verdict.py
                ${G}/verdict.txt 900 --
                ${Python3_EXECUTABLE} "${_dir}/check.py"
                --src "${FORT_SRC}"
                --ref-exe "$<TARGET_FILE:f2c_${NAME}_${FC_COMPILER}>"
                --cpp-exe "$<TARGET_FILE:f2c_${NAME}_cpp>"
                --fc "${FC_SHORT}"
        DEPENDS f2c_${NAME}_${FC_COMPILER} f2c_${NAME}_cpp "${_dir}/check.py"
        COMMENT "[check] ${NAME}")
    add_custom_target(f2c_${NAME}_verdict ALL DEPENDS ${G}/verdict.txt)
    add_test(NAME "${NAME}"
             COMMAND ${Python3_EXECUTABLE} ${HELPERS}/assert_verdict.py
                     ${G}/verdict.txt)
    set_tests_properties("${NAME}" PROPERTIES TIMEOUT 900
                         WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
endfunction()

# ── legacy alforce_* API ─────────────────────────────────────────────────
# The e2e_multi CMakeLists and the standalone CMake probe in
# scripts_v2/tests were written against the original alforce_* names.  They
# are thin aliases onto the flow's functions — the point is that there is
# ONE implementation of each decision, so a standalone project and the flow
# cannot drift apart.  alforce_setup only adds the calling directory's own
# include layout: the configuration already ran when this module was
# included.
macro(alforce_setup)
    set(F2C_FORT_FLAGS "${F2C_FORT_FLAGS} -I${CMAKE_CURRENT_SOURCE_DIR}")
    set(CMAKE_Fortran_FLAGS "${CMAKE_Fortran_FLAGS} -I${CMAKE_CURRENT_SOURCE_DIR}")
    if(IS_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/include")
        set(F2C_FORT_FLAGS "${F2C_FORT_FLAGS} -I${CMAKE_CURRENT_SOURCE_DIR}/include")
        set(CMAKE_Fortran_FLAGS "${CMAKE_Fortran_FLAGS} -I${CMAKE_CURRENT_SOURCE_DIR}/include")
    endif()
endmacro()

function(alforce_has_common out_var src)
    flow_has_common(_r "${src}")
    set(${out_var} ${_r} PARENT_SCOPE)
endfunction()

# The converter's argv, identical to the one flow_convert builds — one
# spelling of "how the transpiler is invoked" for the whole suite.
function(alforce_pipeline_cmd out_var name source_files gen_dir work_dir)
    set(cmd "${Python3_EXECUTABLE}" "${PIPELINE}")
    foreach(f ${source_files})
        list(APPEND cmd "${f}")
    endforeach()
    list(APPEND cmd "--work-dir" "${work_dir}" "--output-dir" "${gen_dir}"
                    "--force" "--fc" "${FC_SHORT}")
    if(INT8)
        list(APPEND cmd "--int8")
    endif()
    if(REAL8)
        list(APPEND cmd "--real8")
    endif()
    foreach(f ${source_files})
        if(NOT EXISTS "${f}")
            continue()
        endif()
        file(STRINGS "${f}" _fno REGEX "NEEDS_FNO_AUTOMATIC")
        if(_fno)
            list(APPEND cmd "--fno-automatic")
            break()
        endif()
    endforeach()
    if(FC_COMPILER MATCHES "gfortran")
        list(APPEND cmd "--finit-local-zero")
    endif()
    list(APPEND cmd "--include-dir" "${TESTS}"
                    "--include-dir" "${TESTS}/e2e_single"
                    "--include-dir" "${TESTS}/include")
    if(IS_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/include")
        list(APPEND cmd "--include-dir" "${CMAKE_CURRENT_SOURCE_DIR}/include")
    endif()
    if(IS_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/inc")
        list(APPEND cmd "--include-dir" "${CMAKE_CURRENT_SOURCE_DIR}/inc")
    endif()
    set(${out_var} "${cmd}" PARENT_SCOPE)
endfunction()

# Convert the named sources of this directory (or, when f2c_convert.txt
# lists them, only those) into gen/<NAME>/.  Content-aware: an unchanged
# result is not rewritten, so Ninja prunes the whole downstream chain.
function(alforce_add_convert NAME)
    set(_list "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
    set(_srcs "")
    if(EXISTS "${_list}")
        file(STRINGS "${_list}" _names REGEX "^[^#].+")
        foreach(f ${ARGN})
            get_filename_component(_bn "${f}" NAME)
            list(FIND _names "${_bn}" _i)
            if(_i GREATER -1)
                list(APPEND _srcs "${CMAKE_CURRENT_SOURCE_DIR}/${f}")
            endif()
        endforeach()
    else()
        foreach(f ${ARGN})
            list(APPEND _srcs "${CMAKE_CURRENT_SOURCE_DIR}/${f}")
        endforeach()
    endif()
    if(NOT _srcs)
        add_custom_target(f2c_${NAME}_convert)
        add_dependencies(all_convert f2c_${NAME}_convert)
        return()
    endif()
    flow_convert(${NAME} _outs "${_srcs}")
    add_custom_target(f2c_${NAME}_convert DEPENDS ${_outs})
    add_dependencies(all_convert f2c_${NAME}_convert)
    set(F2C_CONVERT_OUTPUTS ${_outs} PARENT_SCOPE)
endfunction()

function(alforce_add_single NAME FORT_SRC)
    get_filename_component(_abs "${FORT_SRC}" ABSOLUTE)
    flow_add_e2e(${NAME} "" "${_abs}")
endfunction()

function(alforce_add_generated NAME GENERATOR CHECKER)
    get_filename_component(_gen "${GENERATOR}" ABSOLUTE)
    flow_add_gen(${NAME} "${_gen}")
endfunction()


# ── per-directory end-of-configure sweeps ────────────────────────────────
# One module directory per TARGET, not per directory.  Two targets in the
# same directory both compile the same native module source, and with the
# default (one directory) Ninja refuses the graph: "multiple rules generate
# X.mod".  A generator expression in CMAKE_Fortran_MODULE_DIRECTORY is not
# carried into the -J the compile rule receives, so the split is applied per
# target once the directory's targets exist.  Armed once per directory.
function(_flow_per_target_module_dirs)
    get_property(_tgts DIRECTORY PROPERTY BUILDSYSTEM_TARGETS)
    foreach(_t ${_tgts})
        get_target_property(_has ${_t} Fortran_MODULE_DIRECTORY)
        if(NOT _has)
            set_target_properties(${_t} PROPERTIES
                Fortran_MODULE_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/mod/${_t}")
        endif()
    endforeach()
endfunction()

# Every test a directory registered through its OWN add_test (the e2e_multi
# dirs are self-contained and never call flow_add_e2e) has no verdict
# artifact, so ctest IS its judge — but the driver only reads files, and a
# bare ctest is not part of the default build.  This records each such test's
# verdict as a BUILD artifact by running ctest for that one test, so a repeat
# run re-judges nothing.  Reading the test's COMMAND directly is not possible
# (get_test_property(COMMAND) is not exposed) and re-deriving it would mean
# guessing at f2c_diff --name when a directory registered its own checker, so
# judging through ctest asks the test exactly what the directory meant.
function(_flow_wrap_tests)
    # A directory's OWN `add_test` is what needs wrapping, and those live in
    # the e2e_multi SUBDIRECTORIES, not in this one.  `DEFER DIRECTORY` runs
    # this at the end of the root tests directory, by which point every
    # `add_subdirectory` has executed — but `get_property(DIRECTORY PROPERTY
    # TESTS)` answers for ONE directory, so reading only the root found 0 and
    # every self-registered test was left without a verdict.  ctest then had
    # to judge them on every run: 5 tests, 20.8s of the 22.2s a warm config
    # took, all of it re-running tests whose inputs had not changed.
    #
    # Walking the subdirectories is what the predicate always meant.  Verified
    # that a parent CAN read a child's TESTS property (`get_property(DIRECTORY
    # "<path>" PROPERTY TESTS)` answers with that child's tests).
    set(_all_tests "")
    get_property(_own DIRECTORY PROPERTY TESTS)
    list(APPEND _all_tests ${_own})
    get_property(_subdirs DIRECTORY PROPERTY SUBDIRECTORIES)
    foreach(_sd ${_subdirs})
        get_property(_st DIRECTORY "${_sd}" PROPERTY TESTS)
        foreach(_t ${_st})
            set("_flow_sd_${_t}" "${_sd}")
        endforeach()
        list(APPEND _all_tests ${_st})
    endforeach()
    if(_all_tests)
        list(REMOVE_DUPLICATES _all_tests)
    endif()
    foreach(_t ${_all_tests})
        if(TARGET f2c_${_t}_flow_verdict)
            continue()
        endif()
        # A test registered through flow_add_e2e/_codegen_check/_runtime/_gen
        # already produced its verdict artifact as part of its own target
        # chain (target f2c_<t>_verdict).  Only a directory's OWN raw
        # add_test — which is what an e2e_multi CMakeLists does — needs its
        # verdict recorded here, or the second add_custom_command for the same
        # gen/<t>/verdict.txt would collide.
        if(TARGET f2c_${_t}_verdict)
            continue()
        endif()
        set(_g "${GEN}/${_t}")
        set(_deps ${PIPELINE_DEPS} ${F2C_RUNTIME_HDRS})
        foreach(_cand "${_t}")
            if(TARGET f2c_${_cand}_cpp)
                list(APPEND _deps f2c_${_cand}_cpp)
            endif()
            if(TARGET f2c_${_cand}_${FC_COMPILER})
                list(APPEND _deps f2c_${_cand}_${FC_COMPILER})
            endif()
            if(TARGET f2c_${_cand}_convert)
                list(APPEND _deps f2c_${_cand}_convert)
            endif()
        endforeach()
        set(_sd_name "")
        if(DEFINED "_flow_sd_${_t}")
            get_filename_component(_sd_name "${_flow_sd_${_t}}" NAME)
            if(_sd_name AND NOT "${_sd_name}" STREQUAL "${_t}")
                if(TARGET f2c_${_sd_name}_cpp)
                    list(APPEND _deps f2c_${_sd_name}_cpp)
                endif()
                if(TARGET f2c_${_sd_name}_${FC_COMPILER})
                    list(APPEND _deps f2c_${_sd_name}_${FC_COMPILER})
                endif()
                if(TARGET f2c_${_sd_name}_convert)
                    list(APPEND _deps f2c_${_sd_name}_convert)
                endif()
            endif()
        endif()
        # WHAT THE VERDICT READS must be a dependency, or the verdict is a
        # cache of an answer about a file that has since changed -- a stale
        # PASS/DIFF that reports nothing.  A directory that registers its own
        # test also owns the SCRIPT it runs (`test_compile_commands.py`,
        # `test_empty_module.py`, `test_alloc_count.py`), plus whatever
        # fixtures sit beside it; those are exactly the inputs the target
        # list above cannot see.  Globbing the test's own source directory
        # covers all of them without naming each one, so a fixture added
        # later is picked up instead of silently ignored.
        foreach(_dir_name "${_t}" "${_sd_name}")
            if(NOT _dir_name)
                continue()
            endif()
            set(_t_dir "${TESTS}/e2e_multi/${_dir_name}")
            if(IS_DIRECTORY "${_t_dir}")
                file(GLOB_RECURSE _t_files CONFIGURE_DEPENDS "${_t_dir}/*")
                foreach(_tf ${_t_files})
                    if(NOT _tf MATCHES "(/|^)(__pycache__|\\.pytest_cache)(/|$)|\\.pyc$")
                        list(APPEND _deps "${_tf}")
                    endif()
                endforeach()
            endif()
        endforeach()
        if(_deps)
            list(REMOVE_DUPLICATES _deps)
        endif()
        set(_t_timeout "")
        if(DEFINED "_flow_sd_${_t}")
            get_property(_t_timeout TEST "${_t}" DIRECTORY "${_flow_sd_${_t}}" PROPERTY TIMEOUT)
        else()
            get_test_property("${_t}" TIMEOUT _t_timeout)
        endif()
        if(NOT _t_timeout OR _t_timeout STREQUAL "NOTFOUND")
            set(_t_timeout 120)
        endif()
        string(REGEX REPLACE "([][\\\\^$.|*+?(){}])" "\\\\\\1" _t_re "${_t}")
        add_custom_command(
            OUTPUT "${_g}/verdict.txt"
            COMMAND ${CMAKE_COMMAND} -E make_directory "${_g}"
            COMMAND ${Python3_EXECUTABLE} ${HELPERS}/make_verdict.py
                    "${_g}/verdict.txt" ${_t_timeout} --
                    ${CMAKE_CTEST_COMMAND} --test-dir "${CMAKE_BINARY_DIR}"
                    --no-tests=error -R "^${_t_re}$" --output-on-failure
            DEPENDS ${_deps} VERBATIM COMMENT "[diff] ${_t}")
        add_custom_target(f2c_${_t}_flow_verdict ALL DEPENDS "${_g}/verdict.txt")
        add_dependencies(all_convert f2c_${_t}_flow_verdict)
    endforeach()
endfunction()

# The portable-kernel define must reach every generated-code TU, including the
# targets a directory builds ITSELF (they call target_link_libraries with
# ${F2C_BLAS_LINK_FLAGS} but never target_compile_definitions).  An ifort
# build must not put the gfortran-built OpenBLAS in the same process (its
# DT_NEEDED pulls libgfortran.so.5), so MATMUL takes the portable kernel or
# the link fails with an undefined cblas_dgemm.  Directory scope is inherited
# by subdirectories added after this runs, which every e2e_multi subdir is.
# CXX-scoped: the dispatch is a property of the C++ runtime.
if(F2C_BLAS_DEFS)
    add_compile_definitions($<$<COMPILE_LANGUAGE:CXX>:${F2C_BLAS_DEFS}>)
endif()

# Deferred to the end of THIS directory, so the directory's own targets and
# tests already exist when the sweeps run.
cmake_language(DEFER DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}" CALL _flow_per_target_module_dirs)
cmake_language(DEFER DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}" CALL _flow_wrap_tests)
