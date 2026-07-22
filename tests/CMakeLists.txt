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

include(cmake/deepf2c_test.cmake)
deepf2c_setup()

# Copy input file samples to build directory so tests that
# open 'input.txt' (e.g. f90_open_pad) find them at runtime
file(COPY "${CMAKE_CURRENT_SOURCE_DIR}/input_file_sample/" DESTINATION "${CMAKE_BINARY_DIR}")

enable_testing()

# ═════════════════════════════════════════════════════════════════════════
#  Single-file tests
# ═════════════════════════════════════════════════════════════════════════

file(GLOB FORT_SRCS
    "*.f"   "*.for" "*.f77" "*.f90" "*.f95" "*.f03" "*.f08"
    "*.F"   "*.FOR" "*.F77" "*.F90" "*.F95" "*.F03" "*.F08"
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
#  Multi-file tests  (subdirectories with own CMakeLists.txt)
# ═════════════════════════════════════════════════════════════════════════

file(GLOB SUBDIRS LIST_DIRECTORIES true "${CMAKE_CURRENT_SOURCE_DIR}/*")
foreach(D ${SUBDIRS})
    if(IS_DIRECTORY "${D}" AND EXISTS "${D}/CMakeLists.txt")
        get_filename_component(DIRNAME "${D}" NAME)
        message(STATUS "  + multi-file test: ${DIRNAME}")
        # Redirect CMake scaffolding to cmake/<dirname>/ to keep build root clean.
        # gen/, CTest, and f2c_diff.py still use CMAKE_BINARY_DIR directly.
        add_subdirectory("${D}" "cmake/${DIRNAME}")
    endif()
endforeach()
