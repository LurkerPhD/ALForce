# gap_module_param_unfoldable_initializer — a MODULE-scope named constant whose
# initializer does NOT fold is emitted as a value-less object AND is not
# exported by the module header, so a USE-importing consumer emits a bare
# identifier:
#     f2c_i4 F2C_ABI_MODULE(unfoldable_params, real_exponent_digits) = {};   // mod.cpp
#     error: 'real_exponent_digits' was not declared in this scope          // sub.cpp
# See mod.f90 for the full analysis (source: 016-json-fortran baseline sweep
# round 12, 'max_numeric_str_len' / 'real_exponent_digits').
#
# driver stays Fortran: the gap is the conversion of mod.f90 + sub.f90, and the
# module/consumer pair must both be converted for the cross-file reference to
# reproduce (a named constant has no link symbol to resolve against).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

# ── 1) Fortran executable (reference) ─────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_param_unfoldable_initializer")
add_executable(f2c_gap_module_param_unfoldable_initializer_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_param_unfoldable_initializer_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)

# ── 2) Convert target (mod.f90 + sub.f90 → C++) ────────────────
alforce_add_convert(gap_module_param_unfoldable_initializer mod.f90 sub.f90)

# ── 3) C++ executable: native driver + mod.cpp + sub.cpp.
#       sub.cpp references bare `real_exponent_digits` /
#       `max_numeric_str_len` (declared nowhere) -> compile error.
set(GENERATED_CPP
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_param_unfoldable_initializer_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_param_unfoldable_initializer_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_param_unfoldable_initializer_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_param_unfoldable_initializer_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_param_unfoldable_initializer_cpp
                 f2c_gap_module_param_unfoldable_initializer_convert)
add_dependencies(all_fortran f2c_gap_module_param_unfoldable_initializer_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_module_param_unfoldable_initializer_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_param_unfoldable_initializer"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_param_unfoldable_initializer" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_param_unfoldable_initializer" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
