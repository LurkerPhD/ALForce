# ═════════════════════════════════════════════════════════════════════════
# DeepF2C Test Suite — CMake Build
#
# Each test produces 3 targets:
#   f2c_<name>_<FC>    — Fortran reference executable
#   f2c_<name>_convert — Pipeline (Fortran → C++)
#   f2c_<name>_cpp     — C++ executable
# Diff is done via CTest (cmake --build → ctest).
#
# tests/runtime/*.cpp are the exception: the C++ runtime headers' own probes,
# compiled and run with ctest reading their exit status — no Fortran, no
# conversion (see deepf2c_add_runtime).
#
# Usage:
#   cmake -S test -B build_test                       # configure
#   cmake --build build_test --target all_cpp         # build all C++ exes
#   ctest -R add_reals                                # diff single test
#   ctest -j4                                         # diff all tests
#
# Compiler flags:
#   -DFC_COMPILER=ifort -DCMAKE_Fortran_COMPILER=...  (Fortran compiler)
#   -DCMAKE_CXX_COMPILER=clang++                      (C++ compiler)
#   -DINT8=ON -DREAL8=ON                              (8-byte defaults)
# ═════════════════════════════════════════════════════════════════════════

cmake_minimum_required(VERSION 3.16)
project(deepf2c_tests LANGUAGES C CXX Fortran)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_C_STANDARD 11)
set(CMAKE_CXX_STANDARD_REQUIRED True)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

# DeepF2C's void* ABI fundamentally relies on type-punning.
# Strict aliasing breaks this pattern - disable it at all optimization levels.
set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -fno-strict-aliasing")
# Fortran INTEGER + - * wrap around (two's-complement); C++ signed overflow is
# UB, so gcc may rewrite `a - b < 0` into `a < b` on an arithmetic IF and flip
# its branch.  That is handled where it occurs — the arithmetic IF lowers to
# f2c::arith_if_neg/zero, which computes the difference in the unsigned domain
# — so no translate-wide flag is needed here.  (The corpora's g++ driver table
# carries the same view in runtime_flags; adding -fwrapv back on either side
# costs ~21% on a BLAS-heavy build by blocking the dot-product reduction's
# vectorization, which is why it is stated in the emitted code instead.)
# g++ distributes runtime-bounded zero loops into memset calls; keep the e2e
# C++ codegen on the same flags as the NASTRAN release build.
set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -fno-tree-loop-distribute-patterns")
# Test-suite warning hygiene: generated C++ intentionally overruns declared
# array extents (EQUIVALENCE/COMMON overlays) and feeds i8 INTEGER values into
# the runtime's int extents, so -Wstringop-overflow / -Wnarrowing are noise.
set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -Wno-narrowing -Wno-stringop-overflow")

include(cmake/deepf2c_test.cmake)
deepf2c_setup()

# Copy input file samples to build directory so tests that
# open 'input.txt' (e.g. f90_open_pad) find them at runtime
file(COPY "${CMAKE_CURRENT_SOURCE_DIR}/input_file_sample/" DESTINATION "${CMAKE_BINARY_DIR}")

enable_testing()

# ═════════════════════════════════════════════════════════════════════════
#  Single-file e2e tests
# ═════════════════════════════════════════════════════════════════════════

file(GLOB FORT_SRCS
    "${CMAKE_CURRENT_SOURCE_DIR}/e2e_single/*.f"   "${CMAKE_CURRENT_SOURCE_DIR}/e2e_single/*.for"
    "${CMAKE_CURRENT_SOURCE_DIR}/e2e_single/*.f77" "${CMAKE_CURRENT_SOURCE_DIR}/e2e_single/*.f90"
    "${CMAKE_CURRENT_SOURCE_DIR}/e2e_single/*.f95" "${CMAKE_CURRENT_SOURCE_DIR}/e2e_single/*.f03"
    "${CMAKE_CURRENT_SOURCE_DIR}/e2e_single/*.f08" "${CMAKE_CURRENT_SOURCE_DIR}/e2e_single/*.F"
    "${CMAKE_CURRENT_SOURCE_DIR}/e2e_single/*.FOR" "${CMAKE_CURRENT_SOURCE_DIR}/e2e_single/*.F77"
    "${CMAKE_CURRENT_SOURCE_DIR}/e2e_single/*.F90" "${CMAKE_CURRENT_SOURCE_DIR}/e2e_single/*.F95"
    "${CMAKE_CURRENT_SOURCE_DIR}/e2e_single/*.F03" "${CMAKE_CURRENT_SOURCE_DIR}/e2e_single/*.F08"
)

foreach(F ${FORT_SRCS})
    get_filename_component(NAME "${F}" NAME_WE)
    if(DEFINED _SEEN_${NAME})
        continue()
    endif()
    set(_SEEN_${NAME} TRUE)
    deepf2c_add_single(${NAME} "${F}")
endforeach()

# ═════════════════════════════════════════════════════════════════════════
#  Convert-only tests  (convert + structural CHECK, no executable)
# ═════════════════════════════════════════════════════════════════════════

file(GLOB CONV_SRCS
    "${CMAKE_CURRENT_SOURCE_DIR}/codegen_check/*.f"
    "${CMAKE_CURRENT_SOURCE_DIR}/codegen_check/*.f90")
foreach(F ${CONV_SRCS})
    get_filename_component(NAME "${F}" NAME_WE)
    if(DEFINED _SEEN_${NAME})
        continue()
    endif()
    set(_SEEN_${NAME} TRUE)
    deepf2c_add_single(${NAME} "${F}")
endforeach()

# One directory per multi-file codegen check: tests/codegen_check_multi/<name>/
# with an f2c_check.txt listing its sources.  Separate from the glob above
# because a multi-file check has no single stem to be named after, and the
# sources must stay apart — their interaction is the subject.  GLOB with
# CONFIGURE_DEPENDS so adding a check needs no manual re-configure.
file(GLOB MULTI_CHECKS CONFIGURE_DEPENDS
    LIST_DIRECTORIES true "${CMAKE_CURRENT_SOURCE_DIR}/codegen_check_multi/*")
foreach(D ${MULTI_CHECKS})
    if(IS_DIRECTORY "${D}")
        get_filename_component(DIRNAME "${D}" NAME)
        deepf2c_add_multifile_check(${DIRNAME} "${D}")
    endif()
endforeach()

# ═════════════════════════════════════════════════════════════════════════
#  Runtime-header tests  (one .cpp probe each)
#
#  A probe of src/runtime/*.h — no Fortran fixture, no conversion, no
#  reference: it includes a header, exercises it, and asserts.  That is why
#  it is not an e2e test; that it is compiled and RUN is why it is not a
#  pytest test.  See deepf2c_add_runtime for the assertion contract.
#
#  Registered from the directory, exactly like e2e_single and e2e_gen: a
#  tests/runtime/<name>.cpp becomes a ctest named <name>, so there is no
#  list here to drift from what is on disk.
# ═════════════════════════════════════════════════════════════════════════

# CONFIGURE_DEPENDS so ADDING a probe is seen without a manual re-configure
# (the same reason F2C_RUNTIME_HDRS uses it).
file(GLOB RUNTIME_PROBES CONFIGURE_DEPENDS
    "${CMAKE_CURRENT_SOURCE_DIR}/runtime/*.cpp")
foreach(P ${RUNTIME_PROBES})
    get_filename_component(NAME "${P}" NAME_WE)
    if(DEFINED _SEEN_RT_${NAME})
        continue()
    endif()
    set(_SEEN_RT_${NAME} TRUE)
    deepf2c_add_runtime(${NAME} "${P}")
endforeach()

# ═════════════════════════════════════════════════════════════════════════
#  Multi-file tests  (subdirectories with own CMakeLists.txt)
# ═════════════════════════════════════════════════════════════════════════

# ═════════════════════════════════════════════════════════════════════════
#  Generated e2e tests  (fixture generated from a Python authority)
#
#  Each test declares a generator and a checker; see
#  deepf2c_add_generated for why these are not checked in, and for why a
#  generator may emit several programs judged as one test.
# ═════════════════════════════════════════════════════════════════════════

set(E2E_GEN_DIR "${CMAKE_CURRENT_SOURCE_DIR}/e2e_gen")

# One DIRECTORY per test, the directory name being the test name — the same
# convention e2e_multi uses and the same one scripts_v2/edd/runner.py scans,
# so neither side keeps a list that can drift from the other.  A directory
# qualifies when it holds both halves of the pair.
file(GLOB GEN_TEST_DIRS LIST_DIRECTORIES true "${E2E_GEN_DIR}/*")
foreach(D ${GEN_TEST_DIRS})
    if(NOT IS_DIRECTORY "${D}")
        continue()
    endif()
    if(NOT EXISTS "${D}/gen.py" OR NOT EXISTS "${D}/check.py")
        continue()
    endif()
    get_filename_component(_name "${D}" NAME)
    deepf2c_add_generated(${_name} "${D}/gen.py" "${D}/check.py")
endforeach()

# ═════════════════════════════════════════════════════════════════════════

file(GLOB SUBDIRS LIST_DIRECTORIES true "${CMAKE_CURRENT_SOURCE_DIR}/e2e_multi/*")
foreach(D ${SUBDIRS})
    if(IS_DIRECTORY "${D}" AND EXISTS "${D}/CMakeLists.txt")
        get_filename_component(DIRNAME "${D}" NAME)
        message(STATUS "  + multi-file test: ${DIRNAME}")
        # Redirect CMake scaffolding to cmake/<dirname>/ to keep build root clean.
        # gen/, CTest, and f2c_diff.py still use CMAKE_BINARY_DIR directly.
        add_subdirectory("${D}" "cmake/${DIRNAME}")
    endif()
endforeach()
