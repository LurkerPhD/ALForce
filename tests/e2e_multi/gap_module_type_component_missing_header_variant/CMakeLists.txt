# gap_module_type_component_missing_header_variant — DISCRIMINATING VARIANT
# of gap_module_type_component_missing_header.
#
# Base test: a derived type defined in another module is used as a SCALAR
# component (``type(ta) :: inner``) of a type declared in the consumer module;
# the consumer's generated header names the type without including its
# definition header → BUILD_FAIL.
#
# This variant: the same shape, but the foreign component is an ARRAY
# (``type(v_ta) :: inner(2)`` → ``f2c::array<v_ta, ...>``) and an ALLOCATABLE
# (``type(v_ta), allocatable :: opted`` → ``f2c::scalar_ptr<v_ta>``).  A proxy
# fix that only collects the named type of a bare ``CppNamedType`` member
# passes the base test and FAILS here with the same BUILD_FAIL ('v_ta' does
# not name a type).  The fix must recurse the member's C++ type through its
# structured wrappers — the authority is the member type, not the spelling.
#
# alforce:   FAIL (build: 'v_ta' does not name a type) without the authority
#            fix; PASS with it.
# Fortran:   PASS (prints k=11,22,33)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS v_a_mod.f90 v_b_mod.f90 v_main.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_type_component_missing_header_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_type_component_missing_header_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_type_component_missing_header_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_type_component_missing_header_variant_${FC_COMPILER})

# ── 2) Convert target (all three → C++) ───────────────────────
alforce_add_convert(gap_module_type_component_missing_header_variant v_a_mod.f90 v_b_mod.f90 v_main.f90)

# ── 3) C++ executable (all three generated .cpp) ──────────────
set(GENERATED_CPP
    "${GEN_DIR}/v_a_mod.cpp"
    "${GEN_DIR}/v_b_mod.cpp"
    "${GEN_DIR}/v_main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_type_component_missing_header_variant_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_module_type_component_missing_header_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE CXX)
target_include_directories(f2c_gap_module_type_component_missing_header_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_type_component_missing_header_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_type_component_missing_header_variant_cpp
    f2c_gap_module_type_component_missing_header_variant_convert)
add_dependencies(all_cpp f2c_gap_module_type_component_missing_header_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_type_component_missing_header_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_type_component_missing_header_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_type_component_missing_header_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
