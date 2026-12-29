// ═══════════════════════════════════════════════════════════════
// alforce runtime — Fortran Runtime I/O ABI Bridge (internal detail)
//
// Centralizes all weak/strong C ABI declarations and thin adapters used
// to interoperate with native libgfortran (GFORTRAN_8 public ABI) and
// Intel libifcore in mixed Fortran/C++ executables.
//
// Strong-symbol constraint (src/alforce/cpp_ir/emitter.py:74-105):
// Intel ifort statically links libifcore.a where weak undefined symbols
// do NOT pull archive members into the executable.  Symbols needed in
// mixed builds without a guaranteed Fortran-side reference (`for_inquire`,
// `flushqq_`, `__msportlib_d_fseek_i8`) therefore take strong linkage
// under `F2C_COMPILER_IFORT && F2C_MIXED_BUILD` and remain weak in
// pure-C++ builds (no Fortran runtime linked).
// ═══════════════════════════════════════════════════════════════
#pragma once

#include <cstdio>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string>

namespace f2c {

// ── Public GFORTRAN_8 parameter layouts (libgfortran/io/io.h) ──
// Only public file-control / inquiry parameter blocks are modeled here.
// No private data-transfer (DT) scratch layout or padding is used.
struct F2cGfcStParameterCommon {
    int32_t flags;
    int32_t unit;
    const char* filename;
    int32_t line;
    size_t iomsg_len;
    char* iomsg;
    int32_t* iostat;
};

#define F2C_GFC_CHARACTER1(name) char* name; size_t name##_len
#define F2C_GFC_CHARACTER2(name) size_t name##_len; char* name

struct F2cGfcStParameterInquire {
    F2cGfcStParameterCommon common;
    int32_t *exist, *opened, *number, *named;
    int64_t *nextrec, *recl_out, *strm_pos_out;
    F2C_GFC_CHARACTER1(file);
    F2C_GFC_CHARACTER2(access);
    F2C_GFC_CHARACTER1(form);
    F2C_GFC_CHARACTER2(blank);
    F2C_GFC_CHARACTER1(position);
    F2C_GFC_CHARACTER2(action);
    F2C_GFC_CHARACTER1(delim);
    F2C_GFC_CHARACTER2(pad);
    F2C_GFC_CHARACTER1(name);
    F2C_GFC_CHARACTER2(sequential);
    F2C_GFC_CHARACTER1(direct);
    F2C_GFC_CHARACTER2(formatted);
    F2C_GFC_CHARACTER1(unformatted);
    F2C_GFC_CHARACTER2(read);
    F2C_GFC_CHARACTER1(write);
    F2C_GFC_CHARACTER2(readwrite);
    F2C_GFC_CHARACTER1(convert);
    int32_t flags2;
    F2C_GFC_CHARACTER1(asynchronous);
    F2C_GFC_CHARACTER2(decimal);
    F2C_GFC_CHARACTER1(encoding);
    F2C_GFC_CHARACTER2(round);
    F2C_GFC_CHARACTER1(sign);
    int32_t* pending;
    int64_t* size;
    int32_t* id;
    F2C_GFC_CHARACTER1(iqstream);
    F2C_GFC_CHARACTER2(share);
    F2C_GFC_CHARACTER1(cc);
};

#undef F2C_GFC_CHARACTER1
#undef F2C_GFC_CHARACTER2

// IOPARM_INQUIRE_* flag bits (GFORTRAN_8 ABI)
#define F2C_IOPARM_INQUIRE_HAS_OPENED   (1 << 8)
#define F2C_IOPARM_INQUIRE_HAS_NUMBER   (1 << 9)
#define F2C_IOPARM_INQUIRE_HAS_FILE     (1 << 14)
#define F2C_IOPARM_INQUIRE_HAS_ACCESS   (1 << 15)
#define F2C_IOPARM_INQUIRE_HAS_FORM     (1 << 16)
#define F2C_IOPARM_INQUIRE_HAS_POSITION (1 << 18)
#define F2C_IOPARM_INQUIRE_HAS_NAME     (1 << 22)

struct F2cGfcStParameterClose {
    F2cGfcStParameterCommon common;
    char* status;
    size_t status_len;
};

#define F2C_IOPARM_CLOSE_HAS_STATUS (1 << 7)

struct F2cGfcStParameterOpen {
    F2cGfcStParameterCommon common;
    int64_t recl_in;         // GFC_IO_INT @48
    size_t file_len;         // CHARACTER2(file): len then ptr @56
    char* file;
    char* status;            // CHARACTER1(status): ptr then len @72
    size_t status_len;
    size_t access_len;       // CHARACTER2(access) @88
    char* access;
    char* form;              // CHARACTER1(form): ptr then len @104
    size_t form_len;
    size_t blank_len;        // CHARACTER2(blank) @120
    char* blank;
    char* position;          // CHARACTER1(position): ptr then len @136
    size_t position_len;
};

#define F2C_IOPARM_HAS_IOSTAT        (1 << 5)
#define F2C_IOPARM_OPEN_HAS_RECL_IN  (1 << 7)
#define F2C_IOPARM_OPEN_HAS_FILE     (1 << 8)
#define F2C_IOPARM_OPEN_HAS_STATUS   (1 << 9)
#define F2C_IOPARM_OPEN_HAS_ACCESS   (1 << 10)
#define F2C_IOPARM_OPEN_HAS_FORM     (1 << 11)
#define F2C_IOPARM_OPEN_HAS_POSITION (1 << 13)

// Compile-time ABI layout verification for all retained GFORTRAN_8 structs
static_assert(sizeof(F2cGfcStParameterCommon) == 48,
              "gfortran st_parameter_common size mismatch");
static_assert(offsetof(F2cGfcStParameterInquire, opened) == 56,
              "gfortran inquire.opened offset mismatch");
static_assert(offsetof(F2cGfcStParameterInquire, access) == 128,
              "gfortran inquire.access offset mismatch");
static_assert(offsetof(F2cGfcStParameterInquire, name) == 232,
              "gfortran inquire.name offset mismatch");
static_assert(sizeof(F2cGfcStParameterClose) == 64,
              "gfortran st_parameter_close size mismatch");
static_assert(offsetof(F2cGfcStParameterClose, status) == 48,
              "gfortran close.status offset mismatch");
static_assert(sizeof(F2cGfcStParameterOpen) == 152,
              "gfortran st_parameter_open size mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, recl_in) == 48,
              "gfortran open.recl_in offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, file_len) == 56,
              "gfortran open.file_len offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, file) == 64,
              "gfortran open.file offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, status) == 72,
              "gfortran open.status offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, status_len) == 80,
              "gfortran open.status_len offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, access_len) == 88,
              "gfortran open.access_len offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, access) == 96,
              "gfortran open.access offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, form) == 104,
              "gfortran open.form offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, form_len) == 112,
              "gfortran open.form_len offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, blank_len) == 120,
              "gfortran open.blank_len offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, blank) == 128,
              "gfortran open.blank offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, position) == 136,
              "gfortran open.position offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, position_len) == 144,
              "gfortran open.position_len offset mismatch");

// ── libgfortran weak symbol entries (GFORTRAN_8) ──
extern "C" void _gfortran_st_inquire(F2cGfcStParameterInquire*) __attribute__((weak));
extern "C" void _gfortran_st_close(F2cGfcStParameterClose*) __attribute__((weak));
extern "C" void _gfortran_st_open(F2cGfcStParameterOpen*) __attribute__((weak));
extern "C" void _gfortran_st_backspace(F2cGfcStParameterCommon*) __attribute__((weak));
extern "C" void _gfortran_st_rewind(F2cGfcStParameterCommon*) __attribute__((weak));
extern "C" void _gfortran_flush_i4(int* unit) __attribute__((weak));
extern "C" void _gfortran_ftell_i8_sub(int* unit, int64_t* pos) __attribute__((weak));
extern "C" void _gfortran_fseek_sub(int* unit, int64_t* offset, int* whence, int* iostat) __attribute__((weak));

// ── libifcore symbol entries (strong under IFORT + MIXED_BUILD for static libifcore.a) ──
extern "C" int for_open(void* params, int unit, uint64_t flags,
                        uint32_t* litpack, void* str_zone) __attribute__((weak));
extern "C" int for_close(void* params, int unit, uint64_t flags,
                         uint32_t* litpack, void* str_zone) __attribute__((weak));
#if defined(F2C_COMPILER_IFORT) && defined(F2C_MIXED_BUILD)
extern "C" int for_inquire(void* params, int unit, uint64_t flags,
                           uint32_t* litpack, void* str_zone);
extern "C" void flushqq_(int* unit);
extern "C" int __msportlib_d_fseek_i8(int64_t unit, int64_t offset, int64_t whence);
#else
extern "C" int for_inquire(void* params, int unit, uint64_t flags,
                           uint32_t* litpack, void* str_zone) __attribute__((weak));
extern "C" void flushqq_(int* unit) __attribute__((weak));
extern "C" int __msportlib_d_fseek_i8(int64_t unit, int64_t offset, int64_t whence) __attribute__((weak));
#endif

namespace detail {

// Intel libifcore 2021.x call flags and keyword descriptors (single source of truth).
inline constexpr uint64_t kIfortOpenInquireFlags = 0x12083a4ff03ULL;
inline constexpr uint64_t kIfortCloseFlags       = 0x1208384ff00ULL;

inline constexpr uint32_t kIfortKwEnd         = 1U;
inline constexpr uint32_t kIfortKwAccess      = 0x020438U;
inline constexpr uint32_t kIfortKwCloseStatus = 0x0C0438U;
inline constexpr uint32_t kIfortKwFile        = 0x0D0438U;
inline constexpr uint32_t kIfortKwForm        = 0x0F0438U;
inline constexpr uint32_t kIfortKwRecl        = 0x15010BU;
inline constexpr uint32_t kIfortKwStatus      = 0x1A0438U;
inline constexpr uint32_t kIfortKwName        = 0x2B0438U;
inline constexpr uint32_t kIfortKwPosition    = 0x3D0438U;

inline void trim_fortran_pad(const char* buf, size_t len, std::string& out) {
    while (len > 0 && (buf[len - 1] == ' ' || buf[len - 1] == '\0')) --len;
    out.assign(buf, len);
}

inline bool ifort_inquire_connection(int unit,
                                     std::string& name_out,
                                     std::string& form_out,
                                     std::string& access_out) {
    if (!for_inquire) return false;
    alignas(8) int64_t params[8] = {0};
    uint32_t litpack[4] = {
        kIfortKwName, kIfortKwForm, kIfortKwAccess, kIfortKwEnd
    };
    char name_buf[512];
    char form_buf[64];
    char access_buf[64];
    std::memset(name_buf, ' ', sizeof(name_buf));
    std::memset(form_buf, ' ', sizeof(form_buf));
    std::memset(access_buf, ' ', sizeof(access_buf));
    alignas(8) int64_t zone[6] = {
        static_cast<int64_t>(sizeof(name_buf)),   static_cast<int64_t>(reinterpret_cast<intptr_t>(name_buf)),
        static_cast<int64_t>(sizeof(form_buf)),   static_cast<int64_t>(reinterpret_cast<intptr_t>(form_buf)),
        static_cast<int64_t>(sizeof(access_buf)), static_cast<int64_t>(reinterpret_cast<intptr_t>(access_buf))
    };
    if (for_inquire(params, unit, kIfortOpenInquireFlags, litpack, zone) != 0)
        return false;
    trim_fortran_pad(name_buf, sizeof(name_buf), name_out);
    trim_fortran_pad(form_buf, sizeof(form_buf), form_out);
    trim_fortran_pad(access_buf, sizeof(access_buf), access_out);
    return true;
}

inline void ifort_open_connection(int unit,
                                  const char* filename,
                                  const char* reg_status,
                                  const char* access,
                                  const char* form,
                                  int64_t recl,
                                  const char* position) {
    if (!for_open) return;
    const bool has_position = (position && *position);
    uint32_t litpack[7] = {
        kIfortKwFile,
        kIfortKwRecl,
        kIfortKwStatus,
        kIfortKwAccess,
        kIfortKwForm,
        kIfortKwEnd,
        0U
    };
    alignas(8) int64_t zone[11] = {
        static_cast<int64_t>(std::strlen(filename)),   static_cast<int64_t>(reinterpret_cast<intptr_t>(filename)),
        recl,
        static_cast<int64_t>(std::strlen(reg_status)), static_cast<int64_t>(reinterpret_cast<intptr_t>(reg_status)),
        static_cast<int64_t>(std::strlen(access)),     static_cast<int64_t>(reinterpret_cast<intptr_t>(access)),
        static_cast<int64_t>(std::strlen(form)),       static_cast<int64_t>(reinterpret_cast<intptr_t>(form)),
        0, 0
    };
    if (has_position) {
        litpack[5] = kIfortKwPosition;
        litpack[6] = kIfortKwEnd;
        zone[9] = static_cast<int64_t>(std::strlen(position));
        zone[10] = static_cast<int64_t>(reinterpret_cast<intptr_t>(position));
    }
    alignas(8) int64_t params[8] = {0};
    for_open(params, unit, kIfortOpenInquireFlags, litpack, zone);
}

inline void ifort_close_connection(int unit, const char* del_status = nullptr) {
    if (!for_close) return;
    uint32_t litpack[2] = {kIfortKwEnd, 0U};
    alignas(8) int64_t params[8] = {0};
    alignas(8) int64_t zone[2] = {0, 0};
    if (del_status && *del_status) {
        litpack[0] = kIfortKwCloseStatus;
        litpack[1] = kIfortKwEnd;
        zone[0] = static_cast<int64_t>(std::strlen(del_status));
        zone[1] = static_cast<int64_t>(reinterpret_cast<intptr_t>(del_status));
    }
    for_close(params, unit, kIfortCloseFlags, litpack, zone);
}

inline void gfortran_rewind_unit(int unit, bool with_iostat = false) {
    if (!_gfortran_st_rewind) return;
    F2cGfcStParameterCommon fpp;
    std::memset(&fpp, 0, sizeof(fpp));
    static const char kF2cName[] = "f2c";
    int32_t rw_iostat = 0;
    fpp.flags = with_iostat ? F2C_IOPARM_HAS_IOSTAT : 0;
    fpp.unit = unit;
    fpp.filename = kF2cName;
    fpp.line = 0;
    if (with_iostat) fpp.iostat = &rw_iostat;
    _gfortran_st_rewind(&fpp);
}

inline void gfortran_backspace_unit(int unit) {
    if (!_gfortran_st_backspace) return;
    F2cGfcStParameterCommon fpp;
    std::memset(&fpp, 0, sizeof(fpp));
    static const char kF2cName[] = "f2c";
    fpp.flags = 0;
    fpp.unit = unit;
    fpp.filename = kF2cName;
    fpp.line = 0;
    _gfortran_st_backspace(&fpp);
}

}  // namespace detail

inline bool _ifort_runtime_present() {
    return for_open != nullptr;
}

inline void f2c_flush_fortran_unit(int unit) {
    if (_gfortran_flush_i4) {
        _gfortran_flush_i4(&unit);
    } else if (flushqq_) {
        flushqq_(&unit);
    }
}

inline void f2c_sync_fortran_logical_position(int unit, FILE* fp, int64_t offset) {
    if (offset < 0 || !fp) return;
    if (!_gfortran_fseek_sub && !__msportlib_d_fseek_i8) return;
    if (_gfortran_fseek_sub) {
        int whence = 0;  // SEEK_SET
        int iostat = 0;
        _gfortran_fseek_sub(&unit, &offset, &whence, &iostat);
        (void)iostat;
    } else if (__msportlib_d_fseek_i8) {
        int64_t whence = 0;  // SEEK_SET
        __msportlib_d_fseek_i8(static_cast<int64_t>(unit), offset, whence);
    }
}

}  // namespace f2c
