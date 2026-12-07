# Multi-file test: gap_module_private_public_attr
# A NATIVE module (kinds_mod.f90) declares PUBLIC attributes under a bare
# `private` module default; main.f90 (converted) imports the constants.
# Only main.f90 is converted to C++; kinds_mod.f90 stays native Fortran.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 kinds_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_private_public_attr")

# ── 1) Fortran executable (reference) ────────────────────────
add_executable(f2c_gap_module_private_public_attr_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_private_public_attr_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline) ─────────────────────────────
alforce_add_convert(gap_module_private_public_attr ${FORT_SRCS})

# ── 3) C++ executable (main converted, kinds_mod native Fortran) ─
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_private_public_attr_cpp ${GENERATED_CPP} kinds_mod.f90)
set_target_properties(f2c_gap_module_private_public_attr_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE CXX
)
target_include_directories(f2c_gap_module_private_public_attr_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_module_private_public_attr_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_module_private_public_attr_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_module_private_public_attr_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_private_public_attr"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_private_public_attr" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_private_public_attr" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
