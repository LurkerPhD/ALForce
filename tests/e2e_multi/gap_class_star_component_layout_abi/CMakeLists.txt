# gap_class_star_component_layout_abi — a converted unit declares a derived
# type containing `class(*), allocatable :: raw` + an allocatable array
# component and passes it to a native Fortran subroutine.  f2c::poly is 32
# bytes vs gfortran's 24-byte class(*) descriptor, shifting every following
# component by 8 bytes; the native callee reads f2c::poly::owns (byte 24) as
# qvec.data and aborts in free().

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 conv_use.f90 mod_cache_abi.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_class_star_component_layout_abi")

# ── 1) Fortran reference executable (all three files native) ────
add_executable(f2c_gap_class_star_component_layout_abi_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_class_star_component_layout_abi_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_class_star_component_layout_abi_${FC_COMPILER})

# ── 2) Convert target — f2c_convert.txt lists conv_use.f90 only ──
alforce_add_convert(gap_class_star_component_layout_abi
    conv_use.f90 mod_cache_abi.f90 driver.f90)

# ── 3) C++ executable: Fortran driver + native module + generated conv_use.cpp ──
set(GENERATED_CPP "${GEN_DIR}/conv_use.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_class_star_component_layout_abi_cpp
    driver.f90 mod_cache_abi.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_class_star_component_layout_abi_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_class_star_component_layout_abi_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_class_star_component_layout_abi_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_class_star_component_layout_abi_cpp
    f2c_gap_class_star_component_layout_abi_convert)
add_dependencies(all_cpp f2c_gap_class_star_component_layout_abi_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_class_star_component_layout_abi"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_class_star_component_layout_abi" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_class_star_component_layout_abi" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}"
)
