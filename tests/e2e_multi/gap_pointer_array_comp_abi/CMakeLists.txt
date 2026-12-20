# gap_pointer_array_comp_abi — a converted unit associates a derived-type
# pointer array component (`type(elem_t), pointer :: ref(:) => null()`) and
# passes the containing derived type across the ABI to native Fortran.
# ALForce emits the component as `f2c::ptr_array<elem_t>` (136 bytes, internal
# layout) instead of the native Fortran array descriptor (64 bytes on gfortran),
# misaligning both `ref` descriptor fields and any trailing component (`tail`).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS mod_types.f90 conv_use.f90 driver.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_pointer_array_comp_abi")

# ── 1) Fortran reference executable (all three files native) ────
add_executable(f2c_gap_pointer_array_comp_abi_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_pointer_array_comp_abi_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_pointer_array_comp_abi_${FC_COMPILER})

# ── 2) Convert target — f2c_convert.txt lists conv_use.f90 only ──
alforce_add_convert(gap_pointer_array_comp_abi
    conv_use.f90 mod_types.f90 driver.f90)

# ── 3) C++ executable: Fortran driver + native module + generated conv_use.cpp ──
set(GENERATED_CPP "${GEN_DIR}/conv_use.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_pointer_array_comp_abi_cpp
    driver.f90 mod_types.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_pointer_array_comp_abi_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_pointer_array_comp_abi_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_pointer_array_comp_abi_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_pointer_array_comp_abi_cpp
    f2c_gap_pointer_array_comp_abi_convert)
add_dependencies(all_cpp f2c_gap_pointer_array_comp_abi_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_pointer_array_comp_abi"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_pointer_array_comp_abi" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_pointer_array_comp_abi" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}"
)
