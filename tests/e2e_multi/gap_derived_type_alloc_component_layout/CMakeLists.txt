# gap_derived_type_alloc_component_layout — derived type whose ALLOCATABLE
# components shift the trailing STATSUB_REF field's byte offset between
# gfortran (432) and alforce's generated C++ struct (288).
#
# Mirror of MYSTRAN Modules/MODEL_STUF.f03 TYPE EIG_PARAMS_TYPE.  The
# native Fortran side allocates EIG_PARAMS(:) (UTIL/ALLOCATE_MODEL_STUF
# stays .f) so elements are gfortran descriptor records (72 bytes per
# ALLOCATABLE component, sizeof=440, STATSUB_REF at 432).  alforce's C++
# struct for the same type uses f2c::arr (32/40 bytes per component,
# sizeof=296, STATSUB_REF at 288).  Element addressing follows the
# descriptor span (correct), but `eig_params(i).statsub_ref` uses the C++
# field offset — so the converted SETTER writes at 288 (inside the native
# MODE_NUM descriptor) and the native MAIN still reads 0 at 432.
#
# LOADC.f03 is the first converted MYSTRAN unit to write
# EIG_PARAMS(I)%STATSUB_REF (the SOL 105 buckling preload index); its
# write never reached the native record and LINK4 read STATSUB_REF=0, so
# the requested preload subcase was never loaded and the buckling
# eigenvalues changed (105_two_statsubs.bdf, 21 diffs).
#
# Fortran:   PASS (SID=7, STATSUB_REF=5)
# alforce:   FAIL (SID=7, STATSUB_REF=0 — write lost in descriptor area)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS gap_dt_layout_mod.f90 gap_dt_layout_setter.f90 gap_dt_layout_main.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_derived_type_alloc_component_layout")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_derived_type_alloc_component_layout_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_derived_type_alloc_component_layout_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_derived_type_alloc_component_layout_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 3 files) ─────────────────
alforce_add_convert(gap_derived_type_alloc_component_layout ${FORT_SRCS})

# ── 3) C++ executable (module + main native, setter.cpp C++) ────
#    Only gap_dt_layout_setter.f90 is linked as C++ — the mixed-build
#    shape that makes its STATSUB_REF write touch the gfortran-owned
#    derived-type record at the C++ field offset.
set(GENERATED_CPP "${GEN_DIR}/gap_dt_layout_setter.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_derived_type_alloc_component_layout_cpp
    ${GENERATED_CPP} gap_dt_layout_mod.f90 gap_dt_layout_main.f90)
set_target_properties(f2c_gap_derived_type_alloc_component_layout_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_derived_type_alloc_component_layout_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_derived_type_alloc_component_layout_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_derived_type_alloc_component_layout_cpp f2c_gap_derived_type_alloc_component_layout_convert)
add_dependencies(all_cpp f2c_gap_derived_type_alloc_component_layout_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_derived_type_alloc_component_layout"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_derived_type_alloc_component_layout" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_derived_type_alloc_component_layout" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
