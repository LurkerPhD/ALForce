# gap_derived_type_alloc_component_layout_variant — nested derived-type
# member whose struct's ALLOCATABLE component shifts the trailing fields'
# byte offsets between gfortran (72-byte descriptor) and alforce's C++
# struct (f2c::arr, 32 bytes).
#
# Discriminating variant of gap_derived_type_alloc_component_layout: the
# ABI-layout rule must propagate through nested derived-type members.
# OUTER_TYPE (typed by the module variable ARR(:)) contains INNER_TYPE,
# whose own ALLOCATABLE component X precedes the scalar B.  A fix that maps
# only the directly-referenced struct (OUTER_TYPE) to the ABI layout passes
# the base gap but still writes INNER_TYPE%B at the wrong offset — the
# nested struct's definition must mirror the ABI too (its offsets are read
# inside the outer layout).
#
# Fortran:   PASS (NESTED_B=7, OUTER_Q=9)
# alforce:   FAIL without nested propagation (NESTED_B=0, OUTER_Q=0)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS gap_dt_layout_variant_mod.f90 gap_dt_layout_variant_setter.f90 gap_dt_layout_variant_main.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_derived_type_alloc_component_layout_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_derived_type_alloc_component_layout_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_derived_type_alloc_component_layout_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_derived_type_alloc_component_layout_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 3 files) ─────────────────
alforce_add_convert(gap_derived_type_alloc_component_layout_variant ${FORT_SRCS})

# ── 3) C++ executable (module + main native, setter.cpp C++) ────
#    Only gap_dt_layout_variant_setter.f90 is linked as C++ — the
#    mixed-build shape that makes its nested-field writes touch the
#    gfortran-owned derived-type record at the C++ field offsets.
set(GENERATED_CPP "${GEN_DIR}/gap_dt_layout_variant_setter.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_derived_type_alloc_component_layout_variant_cpp
    ${GENERATED_CPP} gap_dt_layout_variant_mod.f90 gap_dt_layout_variant_main.f90)
set_target_properties(f2c_gap_derived_type_alloc_component_layout_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_derived_type_alloc_component_layout_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_derived_type_alloc_component_layout_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_derived_type_alloc_component_layout_variant_cpp f2c_gap_derived_type_alloc_component_layout_variant_convert)
add_dependencies(all_cpp f2c_gap_derived_type_alloc_component_layout_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_derived_type_alloc_component_layout_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_derived_type_alloc_component_layout_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_derived_type_alloc_component_layout_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
