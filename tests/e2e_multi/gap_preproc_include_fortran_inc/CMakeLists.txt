include(../../cmake/alforce_test.cmake)
set(FORT_SRCS main.F90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_preproc_include_fortran_inc")
# Fortran executable — gfortran preprocesses .F90 and expands the #include
add_executable(f2c_gap_preproc_include_fortran_inc_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_preproc_include_fortran_inc_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
# Convert target
alforce_add_convert(gap_preproc_include_fortran_inc main.F90)
# C++ executable — compile the generated main.cpp.  The source dir is on the
# include path so g++ really reads main_inc.F90.inc and fails on its Fortran
# syntax (reproduction of the MYSTRAN BUILD_FAIL).
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_preproc_include_fortran_inc_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_preproc_include_fortran_inc_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_preproc_include_fortran_inc_cpp PRIVATE
    "${GEN_DIR}" "${CMAKE_CURRENT_SOURCE_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_preproc_include_fortran_inc_cpp PRIVATE m ${F2C_BLAS_LINK_FLAGS})
add_dependencies(all_fortran f2c_gap_preproc_include_fortran_inc_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_preproc_include_fortran_inc_cpp)
# CTest
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_preproc_include_fortran_inc"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_preproc_include_fortran_inc" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_preproc_include_fortran_inc" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
