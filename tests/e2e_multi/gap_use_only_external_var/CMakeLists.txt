# gap_use_only_external_var — USE ... ONLY of a module variable from an
# external (unconverted) module.
#
# sub.f90 is converted to C++; mod.f90 (the module defining `fatal_err`) and
# driver.f90 stay native Fortran.  The generated sub.cpp references `fatal_err`
# as a bare identifier with no extern declaration → BUILD_FAIL, mirroring
# ARPACK_INFO_MSG.cpp referencing FATAL_ERR / ERR / F06 / NDOFL / WARN_ERR /
# SUPWARN from external modules (SCONTR / IOUNT1 / PARAMS / MODEL_STUF).
#
# alforce:   FAIL (build: 'fatal_err' was not declared in this scope)
# Fortran:   PASS (prints 1 then 2)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_use_only_external_var")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_use_only_external_var_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_use_only_external_var_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_use_only_external_var_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_use_only_external_var sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
# mod.f90 is compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_use_only_external_var_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_use_only_external_var_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_use_only_external_var_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_use_only_external_var_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_use_only_external_var_cpp f2c_gap_use_only_external_var_convert)
add_dependencies(all_cpp f2c_gap_use_only_external_var_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_use_only_external_var"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_use_only_external_var" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_use_only_external_var" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
