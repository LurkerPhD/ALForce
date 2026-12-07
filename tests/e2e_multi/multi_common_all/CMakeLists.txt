# Multi-file test: multi_common_all
# Tests COMMON block accumulation across ALL files + shared library + linker flags.
#
# Structure:
#   main.f    — PROGRAM, calls set_data() + show_data()
#   setter.f  — COMMON /data/ [a, b]      (→ C++)
#   reader.f  — COMMON /data/ [x, y, z]   (→ C++)
#   broken.f  — COMMON /data/ [p, q, r, s] (NOT converted, parse error)
#
# Key features tested:
#   - common_blocks.cpp contains /data/ from ALL 4 files (accumulation)
#   - Longest declaration wins (broken.f: 4 vars → 32 bytes under --int8 --real8)
#   - common_blocks.cpp built as SHARED library
#   - Linker flag -Wl,--allow-multiple-definition prevents duplicate symbol errors

set(FORT_SRCS main.f setter.f reader.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/multi_common_all")

# ── Project root ──────────────────────────────────────────────
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── Read f2c_convert.txt ──────────────────────────────────────
set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
set(CONVERT_FILES "")
if(EXISTS "${CONVERT_LIST}")
    file(STRINGS "${CONVERT_LIST}" CONVERT_FILES REGEX "^[^#].+")
endif()

# Separate converted vs native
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

message(STATUS "  multi_common_all: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

# ── 1) Fortran reference executable (no broken.f) ─────────────
add_executable(f2c_multi_common_all_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_multi_common_all_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)
add_dependencies(all_fortran f2c_multi_common_all_${FC_COMPILER})

# ── 2) Convert target (pipeline on ALL 4 files incl broken.f) ─
include(../../cmake/alforce_test.cmake)
alforce_add_convert(multi_common_all main.f setter.f reader.f broken.f)

# ── 3) Shared library from common_blocks.cpp ──────────────────
# Build common_blocks.cpp as a shared library so that the COMMON
# block memory can be shared across unconverted Fortran and
# converted C++ via dynamic linking.
set(COMMON_CPP "${GEN_DIR}/common_blocks.cpp")
set(COMMON_H   "${GEN_DIR}/common_blocks.h")
set_source_files_properties("${COMMON_CPP}" PROPERTIES GENERATED TRUE)

add_library(f2c_common_data SHARED "${COMMON_CPP}")
target_include_directories(f2c_common_data PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
set_target_properties(f2c_common_data PROPERTIES
    LIBRARY_OUTPUT_DIRECTORY "${GEN_DIR}"
    POSITION_INDEPENDENT_CODE ON)
add_dependencies(f2c_common_data f2c_multi_common_all_convert)

# ── 4) C++ executable (mixed: C++ main + common_blocks.cpp) ───
set(GENERATED_CPP "")
foreach(S ${CPP_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    list(APPEND GENERATED_CPP "${GEN_DIR}/${S_BASE}.cpp")
endforeach()
# Include common_blocks.cpp in the executable too.
# The .so also has it — linker flag prevents duplicate errors.
list(APPEND GENERATED_CPP "${COMMON_CPP}")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

set(HAS_MAIN_CONVERTED TRUE)

add_executable(f2c_multi_common_all_cpp ${GENERATED_CPP} ${NATIVE_SRCS})
set_source_files_properties(${NATIVE_SRCS} PROPERTIES COMPILE_FLAGS "-fPIE")
target_include_directories(f2c_multi_common_all_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_multi_common_all_cpp PRIVATE m ${F2C_BLAS_LINK_FLAGS})

# CRITICAL: Allow multiple definitions of COMMON block symbols.
# The shared library (libf2c_common_data.so) defines the same
# char data_[] symbol as the main executable.  At runtime, the
# main executable's copy takes priority (desired for Fortran ABI).
target_link_options(f2c_multi_common_all_cpp PRIVATE
    -Wl,--allow-multiple-definition)
target_link_libraries(f2c_multi_common_all_cpp PRIVATE
    f2c_common_data)

set_target_properties(f2c_multi_common_all_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
add_dependencies(f2c_multi_common_all_cpp f2c_multi_common_all_convert f2c_common_data)
add_dependencies(all_cpp f2c_multi_common_all_cpp)

# ── 5) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "multi_common_all"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "multi_common_all" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("multi_common_all" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
