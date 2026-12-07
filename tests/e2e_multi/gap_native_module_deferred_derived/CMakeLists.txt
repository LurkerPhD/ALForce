# gap_native_module_deferred_derived — a native module's DEFERRED-SHAPE
# (allocatable) array of a DERIVED type (D2 in docs/phase1_module_survey.md).
#
# sub_check.f90 is converted; mod_t.f90 / mod_b.f90 stay native Fortran, so
# MOD_B is scanned by ModuleUsePass's external-module path.
#
# Path B's deferred-shape marker is applied only when the mapped type is a
# CppArrayType.  For a DERIVED type fortran_to_cpp_type returns a bare
# CppNamedType, so the guard misses: the array's shape is dropped entirely and
# the declaration degrades to a scalar of the element type.
#
# Fortran:   PASS (size(arr) = 3)
# alforce:   FAIL (declared `extern pt arr;` — a scalar — so the converted
#                  unit cannot compile / cannot see the shape)
#
# Existing native-ALLOCATABLE coverage uses intrinsic element types only,
# which is why this was never caught.
include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub_check.f90 mod_t.f90 mod_b.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_native_module_deferred_derived")

add_executable(f2c_gap_native_module_deferred_derived_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_native_module_deferred_derived_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_native_module_deferred_derived_${FC_COMPILER})

alforce_add_convert(gap_native_module_deferred_derived sub_check.f90)

set(GENERATED_CPP "${GEN_DIR}/sub_check.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_native_module_deferred_derived_cpp
    driver.f90 ${GENERATED_CPP} mod_t.f90 mod_b.f90)
set_target_properties(f2c_gap_native_module_deferred_derived_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_native_module_deferred_derived_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_native_module_deferred_derived_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_native_module_deferred_derived_cpp f2c_gap_native_module_deferred_derived_convert)
add_dependencies(all_cpp f2c_gap_native_module_deferred_derived_cpp)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_native_module_deferred_derived"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_native_module_deferred_derived" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_native_module_deferred_derived" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
