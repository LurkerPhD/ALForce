# gap_module_type_component_missing_header — a derived type defined in one
# module is used as a COMPONENT type of a type declared in another module; the
# consumer's generated header names the type without including its definition
# header → BUILD_FAIL.
#
# Mirrors 016-json-fortran json_file_module.h referencing `json_core` /
# `json_value` (defined in json_value_module) with no include.
#
# alforce:   FAIL (build: 'ta' does not name a type)
# Fortran:   PASS (prints k=11)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS a_mod.f90 b_mod.f90 main.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_type_component_missing_header")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_type_component_missing_header_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_type_component_missing_header_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_type_component_missing_header_${FC_COMPILER})

# ── 2) Convert target (all three → C++) ───────────────────────
alforce_add_convert(gap_module_type_component_missing_header a_mod.f90 b_mod.f90 main.f90)

# ── 3) C++ executable (all three generated .cpp) ──────────────
set(GENERATED_CPP
    "${GEN_DIR}/a_mod.cpp"
    "${GEN_DIR}/b_mod.cpp"
    "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_type_component_missing_header_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_module_type_component_missing_header_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE CXX)
target_include_directories(f2c_gap_module_type_component_missing_header_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_type_component_missing_header_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_type_component_missing_header_cpp
    f2c_gap_module_type_component_missing_header_convert)
add_dependencies(all_cpp f2c_gap_module_type_component_missing_header_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_type_component_missing_header"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_type_component_missing_header" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_type_component_missing_header" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
