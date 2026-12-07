# Multi-file test: gap_module_char_array_arg_use_if
# Tests mixed compilation: scontr_like.f90 (module) + parse_str_iface.f90
# (USE_IFs-style interface module) + main.f90 (caller) → C++ in the same
# pipeline run; parse_str.f90 (callee) stays native Fortran.
# The module's CHARACTER array is declared as a bare C array in the using
# unit's header (extern f2c::fstring<8> ...[31]); with the callee's explicit
# interface resolved from the USE_IFs module, lowering emits
# <c array>.data() for the whole-array argument → g++ BUILD_FAIL.

# ── Source files ──────────────────────────────────────────────
set(FORT_SRCS main.f90 scontr_like.f90 parse_str_iface.f90 parse_str.f90)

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

message(STATUS "  gap_module_char_array_arg_use_if: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_char_array_arg_use_if")

# Project root  (test/e2e_multi/gap_module_char_array_arg_use_if → test → f2c)
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(_TMP "${_TMP}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran executable (all files as Fortran) ─────────────
add_executable(f2c_gap_module_char_array_arg_use_if_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_char_array_arg_use_if_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)
add_dependencies(all_fortran f2c_gap_module_char_array_arg_use_if_${FC_COMPILER})

# ── 2) C++ executable (mixed: C++ + native Fortran) ─────────
set(GENERATED_CPP "")
foreach(S ${CPP_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    list(APPEND GENERATED_CPP "${GEN_DIR}/${S_BASE}.cpp")
endforeach()
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

set(HAS_MAIN_CONVERTED FALSE)
foreach(S ${CPP_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    if("${S_BASE}" STREQUAL "main")
        set(HAS_MAIN_CONVERTED TRUE)
    endif()
endforeach()

add_executable(f2c_gap_module_char_array_arg_use_if_cpp ${GENERATED_CPP} ${NATIVE_SRCS})
if(HAS_MAIN_CONVERTED)
    set_source_files_properties(${NATIVE_SRCS} PROPERTIES COMPILE_FLAGS "-fPIE")
    set_target_properties(f2c_gap_module_char_array_arg_use_if_cpp PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    )
else()
    set_target_properties(f2c_gap_module_char_array_arg_use_if_cpp PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
        LINKER_LANGUAGE Fortran
    )
endif()
target_include_directories(f2c_gap_module_char_array_arg_use_if_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_char_array_arg_use_if_cpp PRIVATE m ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_char_array_arg_use_if_cpp f2c_gap_module_char_array_arg_use_if_convert)
add_dependencies(all_cpp f2c_gap_module_char_array_arg_use_if_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(gap_module_char_array_arg_use_if ${FORT_SRCS})

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_char_array_arg_use_if"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_char_array_arg_use_if" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_char_array_arg_use_if" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
