# gap_module_array_slice_out_arg — USE-imported external-module EXPLICIT-SHAPE
# array column slice passed as an INTENT(OUT) argument.  alforce lowers the
# slice to f2c::raw_array_slice (multi-dim overload = owning copy) and passes
# the copy's data() to the callee via f2c_arg — the callee's writes land in
# the temporary and are lost, so the module array is never updated (mirrors
# MITC_INITIALIZE's CALL MATMULT_FFF(..., DIRECTOR(:,GP)) where DIRECTOR comes
# from native MITC_STUF).  sub.f90 converted; mod.f90 + driver.f90 native.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_array_slice_out_arg")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_array_slice_out_arg_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_array_slice_out_arg_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_array_slice_out_arg_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_module_array_slice_out_arg sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_array_slice_out_arg_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_module_array_slice_out_arg_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_array_slice_out_arg_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_array_slice_out_arg_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_array_slice_out_arg_cpp f2c_gap_module_array_slice_out_arg_convert)
add_dependencies(all_cpp f2c_gap_module_array_slice_out_arg_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_array_slice_out_arg"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_array_slice_out_arg" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_array_slice_out_arg" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
