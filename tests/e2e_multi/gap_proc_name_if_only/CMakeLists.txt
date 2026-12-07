# gap_proc_name_if_only - cross-file variable/procedure name collision,
# variable used ONLY in IF conditions (collect_hir_var_names misses
# HirIf.condition -> used_as_variable stays False -> declaration dropped).
# Source: NASTRAN mds/dbmmgr.f + mis/case.f
#
# ifort:     OK
# alforce:   FAIL (build: 'case_' was not declared in this scope)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f case.f usecase.f)

# -- 1) Fortran executable --------------------------------------
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_proc_name_if_only")
add_executable(f2c_gap_proc_name_if_only_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_proc_name_if_only_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# -- 2) Convert target (pipeline - case.f + usecase.f for cross-file context) --
alforce_add_convert(gap_proc_name_if_only case.f usecase.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# -- 3) C++ executable (driver.f is Fortran entry, case.cpp+usecase.cpp are C++) --
set(GENERATED_CPP
    "${GEN_DIR}/case.cpp"
    "${GEN_DIR}/usecase.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_proc_name_if_only_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_proc_name_if_only_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_proc_name_if_only_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_proc_name_if_only_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_proc_name_if_only_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_proc_name_if_only_cpp)

# -- 4) CTest - compare Fortran vs C++ output -------------------
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_proc_name_if_only"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_proc_name_if_only" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_proc_name_if_only" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_proc_name_if_only;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
