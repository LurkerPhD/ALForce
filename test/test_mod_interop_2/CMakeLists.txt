# Multi-file test: test_mod_interop_2
# Tests full module conversion: both module and main → C++.
#
# Targets:
#   f2c_test_mod_interop_2_fortran  — compile all .f90 as Fortran
#   f2c_test_mod_interop_2_cpp      — all files → C++ (pure C++)

# ── Source files ──────────────────────────────────────────────
set(FORT_SRCS math_mod2.f90 main.f90)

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

message(STATUS "  test_mod_interop_2: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/test_mod_interop_2")

# Project root  (test/test_mod_interop_2 → test → f2c)
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran executable (all files as Fortran) ─────────────
add_executable(f2c_test_mod_interop_2_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_test_mod_interop_2_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) C++ executable (mixed: Fortran main + C++ module) ──
#     math_mod2.f90 was converted to math_mod2.cpp; the transpiler
#     generates a stub (math_mod2_mod.f90) in the gen dir with 
#     interface declarations for .mod generation.
set(MODULE_DIR "${CMAKE_BINARY_DIR}/modules")
set(MODULE_STUB "${GEN_DIR}/math_mod2_stub.f90")
set(GENERATED_CPP "")
foreach(S ${CPP_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    list(APPEND GENERATED_CPP "${GEN_DIR}/${S_BASE}.cpp")
endforeach()
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
set_source_files_properties("${MODULE_STUB}" PROPERTIES GENERATED TRUE)

# Compile module stub as OBJECT library to generate .mod (object not linked)
add_library(f2c_math_mod2_mod OBJECT "${MODULE_STUB}")
set_target_properties(f2c_math_mod2_mod PROPERTIES
    Fortran_MODULE_DIRECTORY "${MODULE_DIR}"
    POSITION_INDEPENDENT_CODE ON
)

# Main target: Fortran main + C++ implementation (no duplicate symbols)
add_executable(f2c_test_mod_interop_2_cpp main.f90 ${GENERATED_CPP})
set_target_properties(f2c_test_mod_interop_2_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
    Fortran_MODULE_DIRECTORY "${MODULE_DIR}"
)
target_include_directories(f2c_test_mod_interop_2_cpp PRIVATE
    "${GEN_DIR}" "${PROJ_ROOT}/deepf2c"
)
target_link_libraries(f2c_test_mod_interop_2_cpp PRIVATE m stdc++)
add_dependencies(f2c_test_mod_interop_2_cpp f2c_math_mod2_mod)
add_dependencies(f2c_test_mod_interop_2_cpp f2c_math_mod2_mod)

# Wire into parent aggregate targets
add_dependencies(f2c_math_mod2_mod f2c_test_mod_interop_2_convert)
add_dependencies(all_fortran  f2c_test_mod_interop_2_${FC_COMPILER})
add_dependencies(all_cpp      f2c_test_mod_interop_2_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../cmake/deepf2c_test.cmake)
deepf2c_add_convert(test_mod_interop_2 math_mod2.f90 main.f90)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
add_test(NAME "test_mod_interop_2"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/test/cmake/f2c_diff.py"
        --name "test_mod_interop_2" --fc "${FC_COMPILER}")
set_tests_properties("test_mod_interop_2" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
