# Test: gap_common_arr_size — COMMON array Z(1) placeholder accessed
# as Z(100) / Z(500) via shared COMMON buffer. Only main.f is
# converted to C++; setup.f stays Fortran.
#
# This tests that COMMON array sizing with a single-element "placeholder"
# dimension works correctly: f2c::arr views have no upper-bounds check,
# so accessing indices beyond _dims works within the shared COMMON buffer.

set(FORT_SRCS main.f setup.f)

# ── Read f2c_convert.txt: which files get converted to C++ ───
set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
set(CONVERT_FILES "")
if(EXISTS "${CONVERT_LIST}")
    file(STRINGS "${CONVERT_LIST}" CONVERT_FILES REGEX "^[^#].+")
endif()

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

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_common_arr_size")

# Project root (test/gap_common_arr_size → test → f2c)
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran executable (reference) ──────────────────────────
add_executable(f2c_gap_common_arr_size_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_common_arr_size_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) C++ executable (mixed: C++ + native Fortran) ─────────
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

add_executable(f2c_gap_common_arr_size_cpp ${GENERATED_CPP} ${NATIVE_SRCS})
set_target_properties(f2c_gap_common_arr_size_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_common_arr_size_cpp PRIVATE
    "${GEN_DIR}" "${PROJ_ROOT}/src"
)
target_link_libraries(f2c_gap_common_arr_size_cpp PRIVATE m stdc++)

# Wire into parent aggregate targets
add_dependencies(all_fortran  f2c_gap_common_arr_size_${FC_COMPILER})
add_dependencies(all_cpp      f2c_gap_common_arr_size_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../cmake/deepf2c_test.cmake)
deepf2c_add_convert(gap_common_arr_size ${FORT_SRCS})

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_common_arr_size"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/tests/cmake/f2c_diff.py"
        --name "gap_common_arr_size" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_common_arr_size" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
