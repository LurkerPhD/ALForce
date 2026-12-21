# gap_same_name_type_across_modules — two modules define derived types with
# the same name (`param_type`) and different layouts; a consumer USEs both
# modules with rename aliases. The generated headers emit `struct param_type`
# and `f2c::poly_*<::param_type>` specializations in global scope, so
# including both headers in `main.cpp` fails to compile with redefinition
# errors.
#
# Source: 028-tblite baseline mixed build (api/context.cpp, api/container.cpp,
#         api/double_dictionary.cpp, api/calculator.cpp).
# Fortran: PASS (prints PASS on all 4 configs)
# alforce: FAIL (BUILD_FAIL — redefinition of struct and poly_* specializations)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS mod_alpha.f90 mod_beta.f90 main.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_same_name_type_across_modules")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_same_name_type_across_modules_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_same_name_type_across_modules_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_same_name_type_across_modules_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 3 files) ─────────────────
alforce_add_convert(gap_same_name_type_across_modules ${FORT_SRCS})

# ── 3) C++ executable (all 3 files converted) ──────────────────
set(GENERATED_CPP
    "${GEN_DIR}/mod_alpha.cpp"
    "${GEN_DIR}/mod_beta.cpp"
    "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_same_name_type_across_modules_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_same_name_type_across_modules_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE CXX)
target_include_directories(f2c_gap_same_name_type_across_modules_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_same_name_type_across_modules_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_same_name_type_across_modules_cpp
    f2c_gap_same_name_type_across_modules_convert)
add_dependencies(all_cpp f2c_gap_same_name_type_across_modules_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_same_name_type_across_modules"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_same_name_type_across_modules" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_same_name_type_across_modules" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
