# gap_module_param_intrinsic_value_use — a MODULE INTEGER PARAMETER whose
# initializer contains an intrinsic inquiry function is not exported by the
# module header, and a consumer that USE-imports it emits a bare identifier
# in expression position:
#     f2c::write(6, ...), "nbase=", nbase, ...
#     error: 'nbase' was not declared in this scope
# See params_mod.f90 for the full analysis (source: 016-json-fortran
# baseline sweep, 'max_numeric_str_len' et al).
#
# driver stays Fortran: the gap is the conversion of user_sub.f90, and the
# module/consumer pair must both be converted for the reference to reproduce.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 user_sub.f90 params_mod.f90)

# ── 1) Fortran executable (reference) ─────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_param_intrinsic_value_use")
add_executable(f2c_gap_module_param_intrinsic_value_use_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_param_intrinsic_value_use_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)

# ── 2) Convert target (params_mod + user_sub, so the cross-file module
#       PARAMETER reference reproduces) ─────────────────────────
alforce_add_convert(gap_module_param_intrinsic_value_use params_mod.f90 user_sub.f90)

# ── 3) C++ executable: Fortran driver + converted params_mod.cpp and
#       user_sub.cpp.  user_sub.cpp references bare `nbase` (no declaration
#       anywhere) -> compile error. ─────────────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/params_mod.cpp"
    "${GEN_DIR}/user_sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_param_intrinsic_value_use_cpp driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_param_intrinsic_value_use_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
# The native driver `use`s user_mod, which is CONVERTED — and a converted unit
# emits no Fortran `.mod` (scripts_v2/edd/flip.py).  The module INTERFACE the
# driver compiles against therefore comes from the reference target, which
# compiles the same user_sub.f90 / params_mod.f90 as Fortran and writes their
# `.mod` into mod_ref/.  Reusing that directory is also what keeps this to ONE
# rule per `.mod`: compiling the pair natively into this target as well would
# give ninja two rules for the same file.  The emitted C++ defines the same
# linker symbol the driver resolves (F2C_ABI_MODULE), so the mixed link holds.
target_include_directories(f2c_gap_module_param_intrinsic_value_use_cpp PRIVATE
    "${GEN_DIR}" "${GEN_DIR}/mod_ref" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_module_param_intrinsic_value_use_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_module_param_intrinsic_value_use_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_module_param_intrinsic_value_use_cpp)
# mod_ref/ must exist before driver.f90 is compiled.
add_dependencies(f2c_gap_module_param_intrinsic_value_use_cpp
                 f2c_gap_module_param_intrinsic_value_use_${FC_COMPILER})

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_param_intrinsic_value_use"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_param_intrinsic_value_use" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_param_intrinsic_value_use" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_module_param_intrinsic_value_use;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
