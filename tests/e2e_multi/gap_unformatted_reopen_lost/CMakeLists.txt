# gap_unformatted_reopen_lost — SEQUENTIAL UNFORMATTED 文件重开后 C++ 写入
# 静默丢失 (MYSTRAN WRITE_L1M / 103_one_subcase.bdf DIFF, 21 diffs)
#
# MYSTRAN 场景: L1M (unit 113) 由 Fortran FILE_OPEN('WRITE_STIME') 打开并写
# STIME 时间戳 record; WRITE_L1M (转 C++) 用 f2c::write 写特征值 record;
# FILE_CLOSE (转 C++) 关闭。LINK 4 再次 WRITE_L1M 时 Fortran FILE_OPEN 以
# REPLACE 重新打开 (O_TRUNC), 但 C++ UnitManager 的 get_fp 因 unit 已 close
# 且 _sync_attempted_units 缓存返回 nullptr → f2c::write 全部 record 静默
# 丢失 → READ_L1M (Fortran) 读 EIG_SID EOF/EOR (ERROR 904/906) → DIFF。
#
# 本案例: driver 调 WRITE_L1M 两次, READ_BACK (Fortran) 读回校验。
#   - write_l1m.f  (转换): FILE_OPEN_IT + 3 个 WRITE(22) + FILE_CLOSE
#   - file_close.f (转换): CLOSE(U, STATUS='KEEP') → f2c::close
#   - file_io.f    (Fortran): FILE_OPEN_IT (OPEN+写 STIME record 999),
#                             READ_BACK (读回 STIME + EIG_SID 校验)
#
# 纯 Fortran: 两次写入正常 → READ_BACK 读到 999,111 → PASS
# 混合:       第二次 C++ 写入丢失 → READ_BACK 读 record2 EOF → FAIL → DIFF

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f write_l1m.f file_close.f file_io.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_unformatted_reopen_lost")
add_executable(f2c_gap_unformatted_reopen_lost_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_unformatted_reopen_lost_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert targets (pipeline — write_l1m.f + file_close.f) ─
alforce_add_convert(gap_unformatted_reopen_lost write_l1m.f file_close.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f+file_io.f are Fortran, write_l1m.cpp+file_close.cpp C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/write_l1m.cpp"
    "${GEN_DIR}/file_close.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_unformatted_reopen_lost_cpp driver.f file_io.f ${GENERATED_CPP})
set_target_properties(f2c_gap_unformatted_reopen_lost_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_unformatted_reopen_lost_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_unformatted_reopen_lost_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_unformatted_reopen_lost_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_unformatted_reopen_lost_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_unformatted_reopen_lost"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_unformatted_reopen_lost" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_unformatted_reopen_lost" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_unformatted_reopen_lost;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
