# deepf2c — CMake test framework
#
# Functions:
#   deepf2c_setup()          — one-time init
#   deepf2c_add_single(name source)
#   deepf2c_add_convert(name src1 src2 ...)

cmake_minimum_required(VERSION 3.16)
find_package(Python3 REQUIRED)

macro(deepf2c_setup)
    option(INT8   "INTEGER is 8 bytes" OFF)
    option(REAL8  "REAL is 8 bytes"    OFF)
    set(FC_COMPILER "gfortran" CACHE STRING "Fortran compiler short name")

    # ── Fortran flags ──────────────────────────────────────────
    if(FC_COMPILER MATCHES "gfortran")
        set(FORT_BASE "-std=legacy -fcray-pointer -fallow-invalid-boz -fdec -finit-character=32 -finit-local-zero -fPIE")
        set(FORT_MOD_PREFIX "-J")
        if(INT8)
            set(FORT_INT8 " -fdefault-integer-8")
        else()
            set(FORT_INT8 "")
        endif()
        if(REAL8)
            set(FORT_REAL8 " -fdefault-real-8")
        else()
            set(FORT_REAL8 "")
        endif()
    elseif(FC_COMPILER MATCHES "ifort")
        set(FORT_BASE "-zero -fpscomp:general -assume:byterecl -w -fPIE")
        set(FORT_MOD_PREFIX "-J")
        if(INT8)
            set(FORT_INT8 " -i8")
        else()
            set(FORT_INT8 "")
        endif()
        if(REAL8)
            set(FORT_REAL8 " -r8")
        else()
            set(FORT_REAL8 "")
        endif()
    else()
        set(FORT_BASE "")
        set(FORT_MOD_PREFIX "-J")
        set(FORT_INT8 "")
        set(FORT_REAL8 "")
    endif()

    # Module output dir
    set(F2C_MODULES_DIR "${CMAKE_BINARY_DIR}/modules" CACHE INTERNAL "" FORCE)
    file(MAKE_DIRECTORY "${F2C_MODULES_DIR}")

    # Build Fortran flags as flat string
    set(F2C_FORT_FLAGS "${FORT_BASE}${FORT_INT8}${FORT_REAL8}")
    set(F2C_FORT_FLAGS "${F2C_FORT_FLAGS} -I${CMAKE_CURRENT_SOURCE_DIR}")
    if(IS_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/include")
        set(F2C_FORT_FLAGS "${F2C_FORT_FLAGS} -I${CMAKE_CURRENT_SOURCE_DIR}/include")
    endif()
    set(F2C_FORT_FLAGS "${F2C_FORT_FLAGS} ${FORT_MOD_PREFIX}${F2C_MODULES_DIR}")
    set(F2C_FORT_FLAGS "${F2C_FORT_FLAGS} -I${F2C_MODULES_DIR}")
    set(CMAKE_Fortran_FLAGS "${F2C_FORT_FLAGS}")

    # Output directories — executables go to gen/<name>/ alongside generated code
    set(F2C_FORT_EXE_DIR "${CMAKE_BINARY_DIR}/gen" CACHE INTERNAL "" FORCE)
    set(F2C_CPP_EXE_DIR  "${CMAKE_BINARY_DIR}/gen"  CACHE INTERNAL "" FORCE)
    # Backward-compatible variable names for existing multi-file CMakeLists.txt
    set(FORT_EXE_DIR "${F2C_FORT_EXE_DIR}")
    set(CPP_EXE_DIR  "${F2C_CPP_EXE_DIR}")

    # Project root
    get_filename_component(_ROOT "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
    set(F2C_PROJ_ROOT "${_ROOT}" CACHE INTERNAL "" FORCE)

    # Aggregate targets
    if(NOT TARGET all_fortran)
        add_custom_target(all_fortran)
    endif()
    if(NOT TARGET all_convert)
        add_custom_target(all_convert)
    endif()
    if(NOT TARGET all_cpp)
        add_custom_target(all_cpp)
    endif()

    # Runtime headers for dependency tracking
    file(GLOB_RECURSE F2C_RUNTIME_HDRS "${F2C_PROJ_ROOT}/deepf2c/runtime/*.h")
    set(F2C_RUNTIME_HDRS "${F2C_RUNTIME_HDRS}" CACHE INTERNAL "")

    # Pipeline Python scripts for incremental conversion
    file(GLOB_RECURSE F2C_PIPELINE_DEPS
        "${F2C_PROJ_ROOT}/run_pipeline.py"
        "${F2C_PROJ_ROOT}/deepf2c/pipeline.py"
        "${F2C_PROJ_ROOT}/deepf2c/pipeline_utils.py"
        "${F2C_PROJ_ROOT}/deepf2c/ast_nodes.py"
        "${F2C_PROJ_ROOT}/deepf2c/steps/*.py"
        "${F2C_PROJ_ROOT}/deepf2c/codegen/*.py"
        "${F2C_PROJ_ROOT}/deepf2c/parser/*.py"
        "${F2C_PROJ_ROOT}/deepf2c/lexer/*.py"
        "${F2C_PROJ_ROOT}/deepf2c/semantic/*.py"
        "${F2C_PROJ_ROOT}/deepf2c/transformer/*.py"
        "${F2C_PROJ_ROOT}/deepf2c/abi/*.py")
    set(F2C_PIPELINE_DEPS "${F2C_PIPELINE_DEPS}" CACHE INTERNAL "")

    # Eigen include
    if(IS_DIRECTORY "${F2C_PROJ_ROOT}/deepf2c/runtime/eigen3")
        include_directories("${F2C_PROJ_ROOT}/deepf2c/runtime/eigen3")
    endif()

    message(STATUS "  deepf2c setup: root=${F2C_PROJ_ROOT}  fc=${FC_COMPILER}")
endmacro()

function(deepf2c_pipeline_cmd out_var name source_files gen_dir work_dir)
    set(cmd "${Python3_EXECUTABLE}" "${F2C_PROJ_ROOT}/run_pipeline.py")
    foreach(f ${source_files})
        list(APPEND cmd "${f}")
    endforeach()
    list(APPEND cmd
        "--work-dir"   "${work_dir}"
        "--output-dir" "${gen_dir}"
        "--force" "--fc" "${FC_COMPILER}")
    if(INT8)
        list(APPEND cmd "--int8")
    endif()
    if(REAL8)
        list(APPEND cmd "--real8")
    endif()
    list(APPEND cmd
        "--include-dir" "${F2C_PROJ_ROOT}/test"
        "--include-dir" "${F2C_PROJ_ROOT}/test/include")
    set(${out_var} "${cmd}" PARENT_SCOPE)
endfunction()

function(deepf2c_add_single NAME FORT_SRC)
    set(GEN_DIR   "${CMAKE_BINARY_DIR}/gen/${NAME}")
    set(WORK_DIR  "${CMAKE_BINARY_DIR}/work/${NAME}")
    set(FORT_EXE  "${GEN_DIR}/f2c_${NAME}_${FC_COMPILER}")
    set(CPP_EXE   "${GEN_DIR}/f2c_${NAME}_cpp")

    # 1. Fortran executable
    add_executable(f2c_${NAME}_${FC_COMPILER} "${FORT_SRC}")
    set_target_properties(f2c_${NAME}_${FC_COMPILER} PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
    if("${NAME}" STREQUAL "structure_record")
        if(FC_COMPILER MATCHES "gfortran")
            set_source_files_properties("${FORT_SRC}" PROPERTIES COMPILE_FLAGS "-ffixed-form")
        elseif(FC_COMPILER MATCHES "ifort")
            set_source_files_properties("${FORT_SRC}" PROPERTIES COMPILE_FLAGS "-fixed")
        endif()
    endif()
    add_dependencies(all_fortran f2c_${NAME}_${FC_COMPILER})

    # Derived info
    get_filename_component(SRC_BASE "${FORT_SRC}" NAME_WE)
    set(CPP_OUTPUT "${GEN_DIR}/${SRC_BASE}.cpp")
    if(IS_ABSOLUTE "${FORT_SRC}")
        set(FORT_SRC_ABS "${FORT_SRC}")
    else()
        set(FORT_SRC_ABS "${CMAKE_CURRENT_SOURCE_DIR}/${FORT_SRC}")
    endif()

    # Check for COMMON blocks -> common_blocks.cpp
    # Matches: COMMON /name/ or COMMON/name/ (F77 fixed-format allows no space).
    # Exclude lines where ! precedes COMMON (F90 free-format comment).
    set(HAS_COMMON FALSE)
    file(STRINGS "${FORT_SRC_ABS}" _common_lines REGEX "^[^cC*!][^!]*[Cc][Oo][Mm][Mm][Oo][Nn][ \\t]*/")
    if(_common_lines)
        set(HAS_COMMON TRUE)
    endif()

    # ── Symlink the original .f file into gen dir ──────────────
    get_filename_component(FORT_SRC_NAME "${FORT_SRC}" NAME)
    set(FORT_SRC_LINK "${GEN_DIR}/${FORT_SRC_NAME}")

    # 2. Convert target
    deepf2c_pipeline_cmd(PCMD "${NAME}" "${FORT_SRC_ABS}" "${GEN_DIR}" "${WORK_DIR}")
    set(F2C_CONVERT_OUTPUTS "${CPP_OUTPUT}")
    if(HAS_COMMON)
        list(APPEND F2C_CONVERT_OUTPUTS "${GEN_DIR}/common_blocks.cpp")
    endif()
    add_custom_command(
        OUTPUT ${F2C_CONVERT_OUTPUTS}
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}" "${WORK_DIR}"
        COMMAND ${CMAKE_COMMAND} -E create_symlink "${FORT_SRC_ABS}" "${FORT_SRC_LINK}"
        COMMAND ${PCMD}
        DEPENDS ${F2C_RUNTIME_HDRS} ${F2C_PIPELINE_DEPS}
        COMMENT "[f2c] ${NAME}")
    add_custom_target(f2c_${NAME}_convert DEPENDS ${F2C_CONVERT_OUTPUTS})
    add_dependencies(all_convert f2c_${NAME}_convert)

    # 3. C++ executable
    set(CPP_SOURCES "${CPP_OUTPUT}")
    if(HAS_COMMON)
        set(CPP_SOURCES "${CPP_OUTPUT}" "${GEN_DIR}/common_blocks.cpp")
    endif()
    add_custom_command(
        OUTPUT "${CPP_EXE}"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
        COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g
                -iquote"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/deepf2c"
                ${CPP_SOURCES}
                -o "${CPP_EXE}" -lm
        DEPENDS ${F2C_CONVERT_OUTPUTS} ${F2C_RUNTIME_HDRS}
        COMMENT "[c++] ${NAME}")
    add_custom_target(f2c_${NAME}_cpp DEPENDS "${CPP_EXE}")
    add_dependencies(f2c_${NAME}_cpp f2c_${NAME}_convert)
    add_dependencies(all_cpp f2c_${NAME}_cpp)

    # 4. CTest
    add_test(NAME "${NAME}"
        COMMAND ${Python3_EXECUTABLE}
            "${F2C_PROJ_ROOT}/test/cmake/f2c_diff.py"
            --name "${NAME}" --fc "${FC_COMPILER}")
    set_tests_properties("${NAME}" PROPERTIES
        TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
endfunction()

function(deepf2c_add_convert NAME)
    set(GEN_DIR   "${CMAKE_BINARY_DIR}/gen/${NAME}")
    set(WORK_DIR  "${CMAKE_BINARY_DIR}/work/${NAME}")

    # Read f2c_convert.txt to determine which files to convert
    set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
    if(EXISTS "${CONVERT_LIST}")
        file(STRINGS "${CONVERT_LIST}" CONVERT_NAMES REGEX "^[^#].+")
        set(CONVERT_INPUTS "")
        foreach(f ${ARGN})
            get_filename_component(f_name "${f}" NAME)
            list(FIND CONVERT_NAMES "${f_name}" _idx)
            if(_idx GREATER -1)
                list(APPEND CONVERT_INPUTS "${CMAKE_CURRENT_SOURCE_DIR}/${f}")
            endif()
        endforeach()
    else()
        set(CONVERT_INPUTS "")
        foreach(f ${ARGN})
            list(APPEND CONVERT_INPUTS "${CMAKE_CURRENT_SOURCE_DIR}/${f}")
        endforeach()
    endif()

    if(NOT CONVERT_INPUTS)
        message(STATUS "  [${NAME}] no files to convert — skipping")
        add_custom_target(f2c_${NAME}_convert
            COMMAND ${CMAKE_COMMAND} -E echo "nothing to convert")
        return()
    endif()

    # Compute output files
    set(CONVERT_OUTPUTS "")
    foreach(f ${CONVERT_INPUTS})
        get_filename_component(f_base "${f}" NAME_WE)
        list(APPEND CONVERT_OUTPUTS "${GEN_DIR}/${f_base}.cpp")
    endforeach()

    # Check for COMMON blocks
    set(HAS_COMMON FALSE)
    foreach(f ${CONVERT_INPUTS})
        file(STRINGS "${f}" _c REGEX "^[^cC*!][^!]*[Cc][Oo][Mm][Mm][Oo][Nn][ \\t]*/")
        if(_c)
            set(HAS_COMMON TRUE)
        endif()
    endforeach()
    if(HAS_COMMON)
        list(APPEND CONVERT_OUTPUTS "${GEN_DIR}/common_blocks.cpp")
    endif()

    # Pipeline command
    deepf2c_pipeline_cmd(PCMD "${NAME}" "${CONVERT_INPUTS}" "${GEN_DIR}" "${WORK_DIR}")
    # Create symlinks for source files
    set(SYMLINK_COMMANDS "")
    foreach(f ${CONVERT_INPUTS})
        get_filename_component(f_name "${f}" NAME)
        list(APPEND SYMLINK_COMMANDS
            COMMAND ${CMAKE_COMMAND} -E create_symlink "${f}" "${GEN_DIR}/${f_name}")
    endforeach()
    add_custom_command(
        OUTPUT ${CONVERT_OUTPUTS}
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}" "${WORK_DIR}"
        ${SYMLINK_COMMANDS}
        COMMAND ${PCMD}
        DEPENDS ${F2C_RUNTIME_HDRS} ${F2C_PIPELINE_DEPS}
        COMMENT "[f2c] ${NAME}")
    add_custom_target(f2c_${NAME}_convert DEPENDS ${CONVERT_OUTPUTS})
    add_dependencies(f2c_${NAME}_cpp f2c_${NAME}_convert)
    add_dependencies(all_convert f2c_${NAME}_convert)
endfunction()
