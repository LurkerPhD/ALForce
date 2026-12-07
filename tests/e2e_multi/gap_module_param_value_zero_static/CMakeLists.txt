# gap_module_param_value_zero_static — a USE ... ONLY imported module PARAMETER
# used as a scalar expression value is lowered to a zero-initialized file-local
# static under -fno-automatic instead of being inlined → silent wrong numeric
# results (DIFF), mirroring PRINCIPAL_STRAIN_2D (SB-VD0114.DAT).
#
# mod.f90 + sub.f90 are converted to C++ together (the module must be in the
# pipeline input for alforce to emit the local zero static — an unconverted
# external module produces F2C_ABI_MODULE(...) references instead).  mod.cpp
# holds the correct module values (static f2c_r8 half = 0.5;) but sub.cpp
# declares its OWN `static f2c_r8 half = {};` (zero) and uses that in the
# arithmetic, so MEAN/SMAJOR/SMINOR/ANGLE come out wrong.  driver.f90 stays
# native Fortran, mirroring the MYSTRAN mixed build.
#
# Fortran: PASS
# alforce: FAIL (DIFF — MEAN/SMAJOR/SMINOR/ANGLE computed with HALF=0)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_param_value_zero_static")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_param_value_zero_static_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_param_value_zero_static_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_param_value_zero_static_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + sub.f90 → C++) ─────
alforce_add_convert(gap_module_param_value_zero_static mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 native, mod.cpp + sub.cpp C++) ─
set(GENERATED_CPP
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_param_value_zero_static_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_param_value_zero_static_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_param_value_zero_static_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_param_value_zero_static_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_param_value_zero_static_cpp f2c_gap_module_param_value_zero_static_convert)
add_dependencies(all_cpp f2c_gap_module_param_value_zero_static_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_param_value_zero_static"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_param_value_zero_static" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_param_value_zero_static" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
