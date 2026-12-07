# gap_module_allocate_resize_bare — ALLOCATE of a USE-imported native-module
# deferred-shape array is lowered to a bare ``.resize()`` target, mirroring
# ALLOCATE_CB_ELM_OTM.cpp referencing OTM_ELFE / TXT_ELFE from native
# OUTPUT4_MATRICES.f90 (MYSTRAN BUILD_FAIL).
#
# mod_cnt.f90 / mod_stuf.f90 / mod_out4.f90 (the modules) and driver.f90 stay
# native Fortran; only sub.f90 is converted to C++.  alforce fails the C++
# compile:
#   'otm_elfe' / 'txt_elfe' was not declared in this scope
# Fortran: PASS (prints NROWS_MAT=3, SELF-CHECK PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod_cnt.f90 mod_stuf.f90 mod_out4.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_allocate_resize_bare")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_allocate_resize_bare_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_allocate_resize_bare_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_allocate_resize_bare_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_module_allocate_resize_bare sub.f90)

# ── 3) C++ executable (driver.f90 + modules native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_allocate_resize_bare_cpp
    driver.f90 ${GENERATED_CPP} mod_cnt.f90 mod_stuf.f90 mod_out4.f90)
set_target_properties(f2c_gap_module_allocate_resize_bare_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_allocate_resize_bare_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_allocate_resize_bare_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_allocate_resize_bare_cpp f2c_gap_module_allocate_resize_bare_convert)
add_dependencies(all_cpp f2c_gap_module_allocate_resize_bare_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_allocate_resize_bare"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_allocate_resize_bare" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_allocate_resize_bare" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
