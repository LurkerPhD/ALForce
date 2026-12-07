# Multi-file test: multi_common
# Tests COMMON block sharing across multiple .f files.
#
# Targets:
#   f2c_multi_common_fortran   — compile all .f with gfortran
#   f2c_multi_common_cpp       — mixed compilation (set.f → C++, rest stay Fortran)
#
# Conversion (Fortran → C++) is done by the v2 pipeline.
# f2c_convert.txt lists which files are converted; the rest remain as native Fortran.
#
# Mixed compilation flow:
#   1. Generated set.cpp (+ common_blocks.cpp) compiled with g++ → .o
#   2. main.f and show.f compiled with Fortran compiler into a static lib
#   3. Everything linked with Fortran compiler (handles MAIN__ entry point)

# ── Source files ──────────────────────────────────────────────
set(FORT_SRCS main.f set.f show.f)

# ── Read f2c_convert.txt: which files get converted to C++ ───
set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
set(CONVERT_FILES "")
if(EXISTS "${CONVERT_LIST}")
    file(STRINGS "${CONVERT_LIST}" CONVERT_FILES REGEX "^[^#].+")
endif()

# Separate: converted files (→ C++) vs native Fortran files
set(CPP_SRCS "")
set(NATIVE_SRCS "")
foreach(S ${FORT_SRCS})
    get_filename_component(S_NAME "${S}" NAME)
    list(FIND CONVERT_FILES "${S_NAME}" _idx)
    if(_idx GREATER -1)
        list(APPEND CPP_SRCS "${S}")
    else()
        list(APPEND NATIVE_SRCS "${S}")
    endif()
endforeach()

message(STATUS "  multi_common: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/multi_common")

# Project root  (test/multi_common → test → f2c)
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran executable (all files as Fortran) ─────────────
add_executable(f2c_multi_common_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_multi_common_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) C++ executable (mixed: C++ + native Fortran) ─────────
# Build source list from f2c_convert.txt (runs at configure time;
# generated .cpp files don't exist yet, so mark as GENERATED).
set(GENERATED_CPP "")
foreach(S ${CPP_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    list(APPEND GENERATED_CPP "${GEN_DIR}/${S_BASE}.cpp")
endforeach()
# Check if any converted file contains COMMON blocks → common_blocks.cpp
set(HAS_COMMON FALSE)
foreach(S ${CPP_SRCS})
    file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/${S}" COMMON_LINES REGEX "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
    if(COMMON_LINES)
        set(HAS_COMMON TRUE)
    endif()
endforeach()
if(HAS_COMMON)
    list(APPEND GENERATED_CPP "${GEN_DIR}/common_blocks.cpp")
endif()

set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_multi_common_cpp ${GENERATED_CPP} ${NATIVE_SRCS})
set_target_properties(f2c_multi_common_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_multi_common_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_multi_common_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran  f2c_multi_common_${FC_COMPILER})
add_dependencies(all_cpp      f2c_multi_common_cpp)

# Wire into parent aggregate targets
add_dependencies(all_fortran  f2c_multi_common_${FC_COMPILER})
add_dependencies(all_cpp      f2c_multi_common_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(multi_common main.f set.f show.f)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "multi_common"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "multi_common" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("multi_common" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
