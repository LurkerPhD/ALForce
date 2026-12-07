# gap_external_func_char_literal_2 — module file emits a 2-void* fallback
# decl for EXTERNAL DLAMCH (CHARACTER literal actual), and the caller file
# calls DLAMCH with 1 argument while including that header → g++ build error.
# Source: benchmarks/MYSTRAN/Source/LK4/EIG_GIV_MGIV.f90
# Prod cycle: EIG_GIV_MGIV  Failure: BUILD_FAIL
# Root cause: ForwardDeclPass._count_call_args adds a hidden CHARACTER
# length slot per CHARACTER *literal* actual ('S'), so the fallback extern
# declares dlamch with 2 void* params (in decl.f's header); the caller
# (main.f) emits only 1 argument (f2c_arg("S")) → 1 arg vs 2-void* decl
# → g++ error, matching MYSTRAN_LAPACK_EXT.h + EIG_GIV_MGIV.cpp.
# decl.f + main.f are converted; driver.f + stubs.f stay Fortran
# (stubs.f provides DLAMCH_ for the Fortran reference and would-be C++ exe).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f main.f decl.f stubs.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_external_func_char_literal_2")
add_executable(f2c_gap_external_func_char_literal_2_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_external_func_char_literal_2_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — only files listed in f2c_convert.txt) ─
alforce_add_convert(gap_external_func_char_literal_2 driver.f main.f decl.f stubs.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f + stubs.f are Fortran, main.cpp/decl.cpp
#       are C++).  decl.cpp defines the module procedure GAP_DECL_SUB that
#       main.cpp calls via F2C_ABI_MODULE — it must be in the link line
#       (same pattern as gap_use_module_param_char). ──
set(GENERATED_CPP "${GEN_DIR}/main.cpp" "${GEN_DIR}/decl.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_external_func_char_literal_2_cpp
    driver.f ${GENERATED_CPP} stubs.f)
set_target_properties(f2c_gap_external_func_char_literal_2_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_external_func_char_literal_2_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_external_func_char_literal_2_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_external_func_char_literal_2_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_external_func_char_literal_2_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_external_func_char_literal_2"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_external_func_char_literal_2" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_external_func_char_literal_2" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_external_func_char_literal_2;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
