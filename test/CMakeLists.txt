# DeepF2C Test Suite — CMake Build
#
# Auto-discovers test cases:
#   - Single-file:  test/*.f, test/*.f90 etc. (non-recursive)
#     → 2 targets per test:
#         f2c_<name>_fortran    — compile original .f with gfortran
#         f2c_<name>_cpp        — compile generated .cpp with g++
#   - Multi-file:   test/<dir>/  (only if <dir>/CMakeLists.txt exists)
#     → add_subdirectory(<dir>) — subdirectory handles its own targets
#
# Conversion (Fortran → C++) is done by run.py directly, not by CMake.
#
# Usage:
#   cmake -S test -B build_test
#   cmake --build build_test --target f2c_add_reals_fortran
#   cmake --build build_test --target all_fortran
#   cmake --build build_test --target all_cpp -- -k   (keep-going on error)

cmake_minimum_required(VERSION 3.16)
project(deepf2c_tests LANGUAGES C CXX Fortran)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_C_STANDARD 11)
set(CMAKE_CXX_STANDARD_REQUIRED True)
set(CMAKE_CXX_EXTENSIONS OFF)

# ── Options ──────────────────────────────────────────────────
option(INT8     "INTEGER is 8 bytes (Fortran -fdefault-integer-8)"  OFF)
option(REAL8    "REAL is 8 bytes (Fortran -fdefault-real-8)"        OFF)
option(GFORTRAN "Use gfortran _ suffix convention"                  OFF)

# ── Fortran compilation flags ─────────────────────────────────
set(FORT_FLAGS "-std=legacy -fcray-pointer")
if(INT8)
    string(APPEND FORT_FLAGS " -fdefault-integer-8")
endif()
if(REAL8)
    string(APPEND FORT_FLAGS " -fdefault-real-8")
endif()
set(CMAKE_Fortran_FLAGS "${FORT_FLAGS}")

# ── Output directories ────────────────────────────────────────
set(FORT_EXE_DIR "${CMAKE_BINARY_DIR}/fort_exe")
set(CPP_EXE_DIR   "${CMAKE_BINARY_DIR}/cpp_exe")
file(MAKE_DIRECTORY "${FORT_EXE_DIR}" "${CPP_EXE_DIR}")

# Project root  (parent of test/)
get_filename_component(PROJ_ROOT "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)

# ── Aggregate targets ─────────────────────────────────────────
add_custom_target(all_fortran)
add_custom_target(all_cpp)

# ═══════════════════════════════════════════════════════════════
#  Single-file tests
# ═══════════════════════════════════════════════════════════════

file(GLOB FORT_SRCS
    "*.f"   "*.for" "*.f77" "*.f90" "*.f95" "*.f03" "*.f08"
    "*.F"   "*.FOR" "*.F77" "*.F90" "*.F95" "*.F03" "*.F08"
)

foreach(F ${FORT_SRCS})
    get_filename_component(NAME "${F}" NAME_WE)
    # Skip duplicates (e.g. recursive_subroutine.f + recursive_subroutine.f90)
    if(DEFINED _SEEN_${NAME})
        continue()
    endif()
    set(_SEEN_${NAME} TRUE)
    # file(GLOB) returns absolute paths without RELATIVE flag
    set(F_ABS   "${F}")
    set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/${NAME}")

    # ── 1) Fortran executable ─────────────────────────────────
    add_executable(f2c_${NAME}_fortran "${F}")
    set_target_properties(f2c_${NAME}_fortran PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${FORT_EXE_DIR}"
    )

    # ── 2) C++ executable ─────────────────────────────────────
    #       Conversion (Fortran → C++) is done by run.py before
    #       cmake --build.  Shell glob used because the exact
    #       .cpp file list is not known until the pipeline runs.
    add_custom_target(f2c_${NAME}_cpp
        COMMAND ${CMAKE_COMMAND} -E make_directory "${CPP_EXE_DIR}"
        COMMAND bash -c "\"${CMAKE_CXX_COMPILER}\" -std=c++17 \
            -I\"${GEN_DIR}\" -I\"${PROJ_ROOT}/deepf2c\" \"${GEN_DIR}\"/*.cpp \
            -o \"${CPP_EXE_DIR}/f2c_${NAME}_cpp\" -lm"
        COMMENT "[c++] ${NAME}"
    )

    # Wire into aggregate targets
    add_dependencies(all_fortran  f2c_${NAME}_fortran)
    add_dependencies(all_cpp      f2c_${NAME}_cpp)
endforeach()

# ═══════════════════════════════════════════════════════════════
#  Multi-file tests  (subdirectories that contain CMakeLists.txt)
# ═══════════════════════════════════════════════════════════════

file(GLOB SUBDIRS LIST_DIRECTORIES true "${CMAKE_CURRENT_SOURCE_DIR}/*")
foreach(D ${SUBDIRS})
    if(IS_DIRECTORY "${D}" AND EXISTS "${D}/CMakeLists.txt")
        get_filename_component(DIRNAME "${D}" NAME)
        message(STATUS "  + multi-file test: ${DIRNAME}")
        add_subdirectory("${D}")
    endif()
endforeach()
