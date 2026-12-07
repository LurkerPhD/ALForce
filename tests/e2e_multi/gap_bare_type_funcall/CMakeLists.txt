include(../../cmake/alforce_test.cmake)
set(FORT_SRCS driver.f main.f lib.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_bare_type_funcall")
# Fortran executable
add_executable(f2c_gap_bare_type_funcall_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_bare_type_funcall_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
# Convert target
alforce_add_convert(gap_bare_type_funcall main.f)
# C++ executable: main.cpp (C++) + lib.f (native Fortran)
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_bare_type_funcall_cpp driver.f ${GENERATED_CPP} lib.f)
set_target_properties(f2c_gap_bare_type_funcall_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_bare_type_funcall_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_bare_type_funcall_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(all_fortran f2c_gap_bare_type_funcall_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_bare_type_funcall_cpp)
# CTest
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_bare_type_funcall"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_bare_type_funcall" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_bare_type_funcall" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
