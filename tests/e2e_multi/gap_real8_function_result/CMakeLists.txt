# gap_real8_function_result - REAL(8) FUNCTION result ABI mismatch
# Extracted from benchmarks/MYSTRAN/Source/EMG/EMG4/MITC_DETJ.f90
#
# Gap: alforce emits `f2c_real` (4-byte float) as the return type of a
# FUNCTION whose result is declared `REAL(8)` (MYSTRAN: REAL(DOUBLE), with
# DOUBLE=8 from PENTIUM_II_KIND).  When the caller stays Fortran (mixed
# build), the ABI mismatch corrupts the returned double - the production
# failure seen in the MYSTRAN benchmark (shell_strain_curvature_quad8.bdf).
#
# Only the function is converted; the driver stays Fortran so the C++
# callee meets a real Fortran caller at the ABI boundary.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS gap_real8_func.f gap_driver.f)

# -- 1) Fortran executable ---------------------------------------------
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_real8_function_result")
add_executable(f2c_gap_real8_function_result_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_real8_function_result_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# -- 2) Convert target (only the function is converted to C++) ---------
alforce_add_convert(gap_real8_function_result gap_real8_func.f)

# -- 3) C++ executable (driver.f is Fortran entry, .cpp is C++) --------
set(GENERATED_CPP
    "${GEN_DIR}/gap_real8_func.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_real8_function_result_cpp gap_driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_real8_function_result_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_real8_function_result_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_real8_function_result_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_real8_function_result_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_real8_function_result_cpp)

# -- 4) CTest - compare Fortran vs C++ output --------------------------
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_real8_function_result"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_real8_function_result" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_real8_function_result" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_real8_function_result;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
