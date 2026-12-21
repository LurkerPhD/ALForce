# gap_select_type_cross_module_name_collision — two modules define derived
# types with the same names (`base_param`, `rat_param`); each consumer module
# USEs only one of them and performs `select type` / `type is (rat_param)`.
# `_lower_select_type_stmt` ignores USE-import visibility when resolving
# `type is (rat_param)` across `program.layouts`, emitting the wrong module's
# globally disambiguated C++ type name.
#
# Source: 028-tblite baseline mixed build
#         (build/_deps/s-dftd3-src/src/dftd3/output.cpp).
# Fortran: PASS (prints PASS on all 4 configs)
# alforce: FAIL (BUILD_FAIL — undeclared rational/rat_param from wrong module)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS mod_a.f90 mod_b.f90 mod_a_out.f90 mod_b_out.f90 main.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_select_type_cross_module_name_collision")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_select_type_cross_module_name_collision_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_select_type_cross_module_name_collision_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_select_type_cross_module_name_collision_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 5 files) ─────────────────
alforce_add_convert(gap_select_type_cross_module_name_collision ${FORT_SRCS})

# ── 3) C++ executable (all 5 files converted) ──────────────────
set(GENERATED_CPP
    "${GEN_DIR}/mod_a.cpp"
    "${GEN_DIR}/mod_b.cpp"
    "${GEN_DIR}/mod_a_out.cpp"
    "${GEN_DIR}/mod_b_out.cpp"
    "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_select_type_cross_module_name_collision_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_select_type_cross_module_name_collision_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE CXX)
target_include_directories(f2c_gap_select_type_cross_module_name_collision_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_select_type_cross_module_name_collision_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_select_type_cross_module_name_collision_cpp
    f2c_gap_select_type_cross_module_name_collision_convert)
add_dependencies(all_cpp f2c_gap_select_type_cross_module_name_collision_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_select_type_cross_module_name_collision"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_select_type_cross_module_name_collision" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_select_type_cross_module_name_collision" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
