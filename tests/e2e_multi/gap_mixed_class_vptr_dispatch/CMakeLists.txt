# gap_mixed_class_vptr_dispatch — converted C++ caller vs native-Fortran module
# proc with class(T) passed-object dummy that dispatches TBPs through _vptr.
#
# Source: benchmark/026-bspline-fortran/bspline-fortran/src/bspline_oo_module.f90
#         + test/bspline_parametric_curve_test.f90
# Prod cycle: test/bspline_parametric_curve_test (CRASHED: std::bad_alloc / SIGABRT)
#
# Fortran:   PASS (all 4 configs)
# alforce:   FAIL (runtime crash in native_oo_mod via invalid _vptr dispatch)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 consumer.f90 native_oo_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_mixed_class_vptr_dispatch")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_mixed_class_vptr_dispatch_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_mixed_class_vptr_dispatch_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_mixed_class_vptr_dispatch_${FC_COMPILER})

# ── 2) Convert target (pipeline — consumer.f90 + native_oo_mod.f90) ──
alforce_add_convert(gap_mixed_class_vptr_dispatch ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 + native_oo_mod.f90 native Fortran, consumer.cpp C++) ──
set(GENERATED_CPP "${GEN_DIR}/consumer.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_mixed_class_vptr_dispatch_cpp
    driver.f90 ${GENERATED_CPP} native_oo_mod.f90)
set_target_properties(f2c_gap_mixed_class_vptr_dispatch_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_mixed_class_vptr_dispatch_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_mixed_class_vptr_dispatch_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_mixed_class_vptr_dispatch_cpp f2c_gap_mixed_class_vptr_dispatch_convert)
add_dependencies(all_cpp f2c_gap_mixed_class_vptr_dispatch_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_mixed_class_vptr_dispatch"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_mixed_class_vptr_dispatch" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_mixed_class_vptr_dispatch" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
