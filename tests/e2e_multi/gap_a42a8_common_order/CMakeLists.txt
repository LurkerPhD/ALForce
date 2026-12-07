# gap_a42a8_common_order — F2C_COMMON binding member order
# Source: benchmarks/NASTRAN-95/source/mis/a42a8.f (COMMON /SYSTEM/ DUMMY(40), NCPW)
# Prod cycle: mis/a42a8  Failure: DIFF
# Root cause: build_common_bindings() emits F2C_COMMON members in the
# merged layout order (first-seen across units) instead of the current
# unit's COMMON declaration order.  Sequential offset chaining then
# binds members at wrong byte offsets (ncpw at 0 instead of 160).
#
# sysw.f declares COMMON /SYS/ PAD(40), NCPW; sysr.f declares
# COMMON /SYS/ DUMMY(40), NCPW.  sysw.f must convert FIRST so PAD/NCPW
# enter the merged layout before DUMMY — reproducing the NASTRAN
# ordering where NCPW precedes DUMMY in the merged member list.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f sysw.f sysr.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_a42a8_common_order")
add_executable(f2c_gap_a42a8_common_order_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_a42a8_common_order_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — both files, sysw first) ─
alforce_add_convert(gap_a42a8_common_order sysw.f sysr.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (main.f is Fortran, sysw.cpp+sysr.cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/sysw.cpp"
    "${GEN_DIR}/sysr.cpp")
set(HAS_COMMON TRUE)
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_a42a8_common_order_cpp main.f ${GENERATED_CPP})
set_target_properties(f2c_gap_a42a8_common_order_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_a42a8_common_order_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_a42a8_common_order_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_a42a8_common_order_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_a42a8_common_order_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_a42a8_common_order"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_a42a8_common_order" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_a42a8_common_order" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_a42a8_common_order;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
