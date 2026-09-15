# ═════════════════════════════════════════════════════════════════════════
# DeepF2C Test Suite — CMake Build
#
# Each test produces 3 targets:
#   f2c_<name>_<FC>    — Fortran reference executable
#   f2c_<name>_convert — Pipeline (Fortran → C++)
#   f2c_<name>_cpp     — C++ executable
# Diff is done via CTest (cmake --build → ctest).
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
    "${CMAKE_CURRENT_SOURCE_DIR}/convert_only/*.f"
    "${CMAKE_CURRENT_SOURCE_DIR}/convert_only/*.f90")
foreach(F ${CONV_SRCS})
    get_filename_component(NAME "${F}" NAME_WE)
    if(DEFINED _SEEN_${NAME})
        continue()
    endif()
    set(_SEEN_${NAME} TRUE)
    deepf2c_add_single(${NAME} "${F}")
endforeach()

# ═════════════════════════════════════════════════════════════════════════
#  Multi-file tests  (subdirectories with own CMakeLists.txt)
# ═════════════════════════════════════════════════════════════════════════

# ═════════════════════════════════════════════════════════════════════════
#  Generated e2e tests  (fixture generated from a Python authority)
#
#  Each test declares a generator and a checker; see
#  deepf2c_add_generated_single for why these are not checked in.
# ═════════════════════════════════════════════════════════════════════════

set(E2E_GEN_DIR "${CMAKE_CURRENT_SOURCE_DIR}/e2e_gen")

# One entry per test:  NAME  GENERATOR  CHECKER  (whitespace-separated —
# a semicolon here would be a CMake list separator and split the entry).
foreach(_entry IN ITEMS
        "fmtmatrix ${E2E_GEN_DIR}/gen_fmtmatrix.py ${E2E_GEN_DIR}/check_fmtmatrix.py")
    separate_arguments(_parts UNIX_COMMAND "${_entry}")
    list(GET _parts 0 _name)
    list(GET _parts 1 _gen)
    list(GET _parts 2 _chk)
    deepf2c_add_generated_single(${_name} "${_gen}" "${_chk}")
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
