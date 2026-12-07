# Multi-file test: gap_asdmap_impltype
# Tests that EXTERNAL INTEGER function result temps use correct type.
# Only main.f is converted to C++; helper.f stays native Fortran.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f helper.f)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_asdmap_impltype")

# ── 1) Fortran executable ────────────────────────────────────
add_executable(f2c_gap_asdmap_impltype_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_asdmap_impltype_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline) ─────────────────────────────
alforce_add_convert(gap_asdmap_impltype ${FORT_SRCS})

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (main converted, helper native Fortran) ─
set(GENERATED_CPP
    "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_asdmap_impltype_cpp ${GENERATED_CPP} helper.f)
set_target_properties(f2c_gap_asdmap_impltype_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE CXX
)
target_include_directories(f2c_gap_asdmap_impltype_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_asdmap_impltype_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_asdmap_impltype_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_asdmap_impltype_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_asdmap_impltype"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_asdmap_impltype" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_asdmap_impltype" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
