# gap_module_var_slice_range_bound — a colon-range array section whose
# implied upper bound is a USE-imported module variable from an external
# (unconverted) module.
#
# sub.f90 (the unit with an internal subroutine that imports `elgp` and
# passes PSH_MAT(:,1) to callee.f90) is converted to C++, as is callee.f90.
# mod.f90 (the module defining `elgp`) and driver.f90 stay native Fortran.
# The generated sub.cpp emits the colon-range slice bound as a bare
# identifier (psh_mat.slice(f2c::range{1, elgp}, 1)) with no
# F2C_ABI_MODULE(...) mangling and no alias in the lambda scope -> BUILD_FAIL,
# mirroring PARAM_CORDS_ACT_CORDS.cpp referencing ELGP (from MODEL_STUF) in
# its PSH_MAT(:,1) slice passed to SHP2DQ.
#
# alforce:   FAIL (build: 'elgp' was not declared in this scope)
# Fortran:   PASS (prints PSH(1..4) = 11.0..41.0 and XEA(1..4) = 11.0..41.0)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 callee.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_var_slice_range_bound")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_var_slice_range_bound_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_var_slice_range_bound_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_var_slice_range_bound_${FC_COMPILER})

# ── 2) Convert target (pipeline — sub.f90 + callee.f90 → C++) ──
alforce_add_convert(gap_module_var_slice_range_bound sub.f90 callee.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp/callee.cpp C++) ─
# mod.f90 is compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP
    "${GEN_DIR}/sub.cpp"
    "${GEN_DIR}/callee.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_var_slice_range_bound_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_module_var_slice_range_bound_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_var_slice_range_bound_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_var_slice_range_bound_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_var_slice_range_bound_cpp f2c_gap_module_var_slice_range_bound_convert)
add_dependencies(all_cpp f2c_gap_module_var_slice_range_bound_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_var_slice_range_bound"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_var_slice_range_bound" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_var_slice_range_bound" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
