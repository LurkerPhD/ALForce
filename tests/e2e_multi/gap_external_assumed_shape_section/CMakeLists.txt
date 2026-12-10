include(../../cmake/alforce_test.cmake)

set(stem gap_external_assumed_shape_section)
set(gen_dir "${CMAKE_BINARY_DIR}/gen/${stem}")
set(sources caller.f90 scale_section.f90)

add_executable(f2c_${stem}_${FC_COMPILER} ${sources})
set_target_properties(f2c_${stem}_${FC_COMPILER} PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${gen_dir}")
add_dependencies(all_fortran f2c_${stem}_${FC_COMPILER})

alforce_add_convert(${stem} ${sources})
set(caller_cpp "${gen_dir}/caller.cpp")
set_source_files_properties("${caller_cpp}" PROPERTIES GENERATED TRUE)
add_executable(f2c_${stem}_cpp "${caller_cpp}" scale_section.f90)
set_target_properties(f2c_${stem}_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${gen_dir}"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_${stem}_cpp PRIVATE "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_${stem}_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_${stem}_cpp f2c_${stem}_convert)
add_dependencies(all_cpp f2c_${stem}_cpp)

set(int8_flag "")
if(INT8)
    set(int8_flag --int8)
endif()
add_test(NAME "${stem}"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "${stem}" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}" ${int8_flag})
