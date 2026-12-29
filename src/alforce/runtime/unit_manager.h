// ═══════════════════════════════════════════════════════════════
// alforce runtime — Unit Manager (file unit registry)
//
// Fortran uses integer unit numbers (6=stdout, 5=stdin, etc.)
// to refer to files. This singleton manages the mapping.
// ═══════════════════════════════════════════════════════════════
#pragma once
#ifndef F2C_RT_INLINE
#if defined(F2C_RUNTIME_EXTERN) && !defined(F2C_MIXED_BUILD) && !defined(F2C_RUNTIME_IMPL)
#define F2C_RT_EXTERN_DECL 1
#endif
#if defined(F2C_RUNTIME_IMPL)
#define F2C_RT_INLINE
#else
#define F2C_RT_INLINE inline
#endif
#endif
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cctype>
#include <cerrno>
#include <cstdint>
#include <cstddef>
#include <unordered_map>
#include <unordered_set>
#include <string>
#include <vector>
#include <mutex>
#include <atomic>
#ifdef _WIN32
#include <io.h>
#else
#include <unistd.h>
#include <sys/stat.h>
#include <fcntl.h>
#ifdef __linux__
#include <sys/syscall.h>
#include <linux/kcmp.h>
#endif
#endif

namespace f2c {

// ── libgfortran INQUIRE bridge (weak symbol, gfortran-only) ──
// In mixed Fortran/C++ builds the Fortran main program may open units
// through the gfortran runtime (NASTRAN: main opens unit 5 on the .inp
// file); the C++ UnitManager does not know about those connections.
// libgfortran exports _gfortran_st_inquire, which answers the real
// connection state — the same weak-symbol pattern write.h uses for
// _gfortran_flush_i4.  When linked with ifort the symbol resolves to
// NULL and the sync is skipped.  The struct layout follows the
// gfortran runtime ABI (GFORTRAN_8); key offsets are static_asserted.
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

// IOPARM_INQUIRE_HAS_OPENED / HAS_NAME flag bits (gfortran io/io.h)
#define F2C_IOPARM_INQUIRE_HAS_OPENED (1 << 8)
#define F2C_IOPARM_INQUIRE_HAS_NUMBER (1 << 9)
// HAS_FORM answers the connection's FORM= value string.  An adopted
// (Fortran-opened) unit must carry its REAL form: `f2c::write(u)` /
// `f2c::read(u)` auto-detect unformatted mode from UnitInfo.form, and
// a hardcoded "FORMATTED" on an UNFORMATTED connection fell into the
// list-directed constructor whose construction-time flush_unf_buf()
// ran once per record (13M records → per-record syscall,
// gap_unf_fortran_open TIMEOUT).
#define F2C_IOPARM_INQUIRE_HAS_ACCESS (1 << 15)
#define F2C_IOPARM_INQUIRE_HAS_FORM   (1 << 16)
#define F2C_IOPARM_INQUIRE_HAS_NAME   (1 << 22)
#define F2C_IOPARM_INQUIRE_HAS_POSITION (1 << 18)
// HAS_FILE answers INQUIRE(FILE=...): given a pathname, libgfortran
// reports whether a connected unit owns that file and (with HAS_NUMBER)
// which unit number — the runtime-side authority that lets the fd-table
// scan tell "this fd belongs to another named unit" from "this fd is a
// nameless SCRATCH connection" (gap_unf_scratch_rewind_cpp_read_2).
#define F2C_IOPARM_INQUIRE_HAS_FILE   (1 << 14)

extern "C" void _gfortran_st_inquire(F2cGfcStParameterInquire*) __attribute__((weak));

// ── libgfortran CLOSE bridge (weak symbol, gfortran-only) ──
// A converted C++ CLOSE may target a unit that the Fortran runtime
// opened (mixed build: Fortran OPEN → converted C++ CLOSE).  The
// UnitManager registry only knows C++-opened units, so such a close
// would be a silent no-op and the gfortran connection would survive,
// breaking a later Fortran OPEN of the same unit (NASTRAN dsclos:
// reopen fails with IOSTAT=5002).  libgfortran exports
// _gfortran_st_close, which releases the connection — the same
// weak-symbol pattern as the INQUIRE bridge above.  Layout follows the
// gfortran runtime ABI: st_parameter_close = st_parameter_common +
// GFC_CHARACTER1(status) (char* then length, offset 48), verified by
// the static_asserts below and by gfortran 13 codegen (flags 0x80 =
// IOPARM_CLOSE_HAS_STATUS).
struct F2cGfcStParameterClose {
    F2cGfcStParameterCommon common;
    char* status;          // GFC_CHARACTER1(status): char* then length
    size_t status_len;
};

#define F2C_IOPARM_CLOSE_HAS_STATUS (1 << 7)

extern "C" void _gfortran_st_close(F2cGfcStParameterClose*) __attribute__((weak));

static_assert(sizeof(F2cGfcStParameterClose) == 64,
              "gfortran st_parameter_close layout mismatch");
static_assert(offsetof(F2cGfcStParameterClose, status) == 48,
              "gfortran close.status offset mismatch");

// ── libgfortran OPEN bridge (weak symbol, gfortran-only) ──
// The mirror of the CLOSE bridge above: a converted C++ OPEN may target
// a unit that the *Fortran* runtime will use next (mixed build: C++ OPEN
// → Fortran WRITE/READ).  The UnitManager registry only knows
// C++-opened units, so a subsequent Fortran I/O statement on that unit
// fails ("unit not connected", NASTRAN dsocff → dswrit: STATUS=5001).
// _gfortran_st_open registers the connection with libgfortran so the
// Fortran side can use it.  Layout follows the gfortran runtime ABI
// (libgfortran/io/io.h st_parameter_open, GFORTRAN_8): common(48) +
// recl_in(GFC_IO_INT, 8) + CHARACTER2(file) + CHARACTER1(status) +
// CHARACTER2(access) + CHARACTER1(form) + CHARACTER2(blank) +
// CHARACTER1(position) — offsets verified below and by gfortran 15.2
// codegen.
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

#define F2C_IOPARM_OPEN_HAS_RECL_IN  (1 << 7)
#define F2C_IOPARM_OPEN_HAS_FILE     (1 << 8)
#define F2C_IOPARM_OPEN_HAS_STATUS   (1 << 9)
#define F2C_IOPARM_OPEN_HAS_ACCESS   (1 << 10)
#define F2C_IOPARM_OPEN_HAS_FORM     (1 << 11)
#define F2C_IOPARM_OPEN_HAS_POSITION (1 << 13)
#define F2C_IOPARM_HAS_IOSTAT        (1 << 5)

extern "C" void _gfortran_st_open(F2cGfcStParameterOpen*) __attribute__((weak));

static_assert(offsetof(F2cGfcStParameterOpen, recl_in) == 48,
              "gfortran open.recl_in offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, file) == 64,
              "gfortran open.file offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, status) == 72,
              "gfortran open.status offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, access) == 96,
              "gfortran open.access offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, form) == 104,
              "gfortran open.form offset mismatch");
static_assert(offsetof(F2cGfcStParameterOpen, position) == 136,
              "gfortran open.position offset mismatch");


// ── libgfortran DT (data-transfer) bridge for STREAM POS= sync ──
// libgfortran's FSEEK intrinsic (_gfortran_fseek_sub) calls sseek(u->s, ...)
// without updating gfc_unit::strm_pos (verified in libgfortran/io/intrinsics.c),
// leaving INQUIRE(UNIT=, POS=) and subsequent native STREAM transfers at the
// stale offset.  A dataless _gfortran_st_write/_gfortran_st_read with
// IOPARM_DT_HAS_POS updates BOTH u->s and u->strm_pos through the public
// GFORTRAN_8 ABI (libgfortran/io/transfer.c data_transfer_init).
struct F2cGfcStParameterDt {
    F2cGfcStParameterCommon common;
    int64_t rec;
    int64_t *size, *iolength;
    void* internal_unit_desc;
    char* format;
    size_t format_len;
    size_t advance_len;
    char* advance;
    char* internal_unit;
    size_t internal_unit_len;
    size_t namelist_name_len;
    char* namelist_name;
    int32_t* id;
    int64_t pos;
    char* asynchronous;
    size_t asynchronous_len;
    size_t blank_len;
    char* blank;
    char* decimal;
    size_t decimal_len;
    size_t delim_len;
    char* delim;
    char* pad;
    size_t pad_len;
    size_t round_len;
    char* round;
    char* sign;
    size_t sign_len;
    char _priv_pad[16 * sizeof(char*) + 32 * sizeof(int)];
};

#define F2C_IOPARM_DT_HAS_FORMAT  (1 << 12)
#define F2C_IOPARM_DT_HAS_ADVANCE (1 << 13)
#define F2C_IOPARM_DT_HAS_POS     (1 << 17)

extern "C" void _gfortran_st_read(F2cGfcStParameterDt*) __attribute__((weak));
extern "C" void _gfortran_st_read_done(F2cGfcStParameterDt*) __attribute__((weak));
extern "C" void _gfortran_st_write(F2cGfcStParameterDt*) __attribute__((weak));
extern "C" void _gfortran_st_write_done(F2cGfcStParameterDt*) __attribute__((weak));

static_assert(sizeof(F2cGfcStParameterDt) == 528,
              "gfortran st_parameter_dt layout mismatch");
static_assert(offsetof(F2cGfcStParameterDt, pos) == 152,
              "gfortran dt.pos offset mismatch");
static_assert(offsetof(F2cGfcStParameterInquire, access) == 128,
              "gfortran inquire.access offset mismatch");

// ifort runtime marker — resolves to a non-NULL address iff the program is
// linked with libifcore (ifort-compiled Fortran main).  `for_open` is the
// entry every ifort OPEN() statement references, so it is always pulled in
// by the Fortran main's linker.  Used to gate the fd-table scan in
// _sync_fortran_stdin(): a pure-C++ program links no Fortran runtime, so
// the scan must not run there (it could adopt an unrelated file).
//
// for_open is also the ifort OPEN bridge (mirror of _gfortran_st_open):
// it registers a unit with the ifort runtime so a later Fortran I/O
// statement can use a connection the converted C++ opened.  Signature
// verified against ifort 2021.4 codegen (-O0, x86-64 SysV): the compiler
// emits for_open(params, unit, flags, litpack, str_zone) with
// rdi=params (8 qwords, zeroed), esi=unit, rdx=0x12083a4ff03 (constant),
// rcx=litpack (one 4-byte descriptor per keyword in statement order,
// terminated by 1), r8=str_zone (interleaved value/pointer pairs, one
// per keyword: file=[len,ptr], recl=[value], status=[len,ptr],
// access=[len,ptr], form=[len,ptr], optional position=[len,ptr]).  This is the ifort internal ABI —
// it is not documented, but the layout is stable across the 2021.x
// line and is validated by the gap_cpp_open_fortran_write test.
extern "C" int for_open(void* params, int unit, uint64_t flags,
                        uint32_t* litpack, void* str_zone) __attribute__((weak));

// ifort CLOSE bridge — same internal ABI shape as for_open (verified
// against ifort 2021.4 codegen): params, unit, flags, litpack (status
// keyword), value zone.  Used to release an ifort runtime connection
// that a converted C++ CLOSE must tear down so a later Fortran OPEN of
// the same unit does not hit the already_open path.
extern "C" int for_close(void* params, int unit, uint64_t flags,
                         uint32_t* litpack, void* str_zone) __attribute__((weak));

// ifort INQUIRE bridge — same internal ABI shape as for_open/for_close
// (verified against ifort 2021.4 codegen, -O0): the compiler lowers
// INQUIRE to for_inquire(params, unit, flags, litpack, str_zone) with
// the SAME flags constant as for_open (0x12083a4ff03) and one 4-byte
// descriptor per queried keyword in statement order (terminated by 1),
// where descriptor = (keyword_id << 16) | type_code.  Type codes
// verified by disassembly: 0x0310 = 4-byte value output (OPENED,
// NAMED), 0x0438 = CHARACTER output (len+ptr pair in str_zone).
// libifcore's INQUIRE answers the unit's NAME even for a SCRATCH
// connection (named=.FALSE. yet NAME=/tmp/fortXXXXXX), unlike gfortran
// which leaves the name blank — so the ifort adoption path can match
// the runtime's own fd by inode exactly like a named file.
// (gap_unf_scratch_rewind_cpp_read_2: ifort SCRATCH under a second
// open file was ambiguous for the fd scan.)
// Strong reference in MIXED builds: like flushqq_, the Fortran main
// only pulls for_inquire into a static libifcore link when a Fortran
// INQUIRE statement references it — a mixed program whose Fortran side
// never INQUIREs would leave the weak symbol NULL and the SCRATCH
// adoption silent (IOSTAT=29 on every read).
#if defined(F2C_COMPILER_IFORT) && defined(F2C_MIXED_BUILD)
extern "C" int for_inquire(void* params, int unit, uint64_t flags,
                           uint32_t* litpack, void* str_zone);
#else
extern "C" int for_inquire(void* params, int unit, uint64_t flags,
                           uint32_t* litpack, void* str_zone) __attribute__((weak));
#endif

// Query an ifort-runtime unit's NAME via the for_inquire bridge.
// Returns false when no ifort runtime is linked or the unit is not
// connected (NAME blank, iostat != 0).  The keyword descriptor
// 0x2B0438 is NAME (keyword id 0x2B, character-output type 0x0438);
// str_zone carries the [len, ptr] pair, mirroring the compiler's own
// lowering of INQUIRE(UNIT=, NAME=).
inline bool _ifort_inquire_name(int unit, std::string& out) {
    if (!for_inquire) return false;
    alignas(8) int64_t params[8] = {0};
    uint32_t litpack[2] = {0x2B0438, 1};  // NAME descriptor + terminator
    char name_buf[512];
    memset(name_buf, ' ', sizeof(name_buf));
    alignas(8) int64_t zone[2] = {(int64_t)sizeof(name_buf),
                                  (int64_t)(intptr_t)name_buf};
    if (for_inquire(params, unit, 0x12083a4ff03, litpack, zone) != 0)
        return false;
    size_t len = sizeof(name_buf);
    while (len > 0 && (name_buf[len - 1] == ' ' || name_buf[len - 1] == '\0')) --len;
    out.assign(name_buf, len);
    return true;
}

// Query an ifort-runtime unit's FORM= value via the for_inquire bridge
// (FORM keyword descriptor 0x0F0438 — keyword id 0x0F, character-output
// type 0x0438; verified by disassembling ifort's own lowering of
// INQUIRE(UNIT=, FORM=), which emits exactly this descriptor in the
// litpack).  An adopted unit's UnitInfo.form must reflect the real
// connection: `f2c::write(u)` auto-detects UNFORMATTED mode from it,
// and the hardcoded "FORMATTED" fallback broke buffered unformatted
// writes on Fortran-opened units (see _sync_fortran_unit).
inline bool _ifort_inquire_form(int unit, std::string& out) {
    if (!for_inquire) return false;
    alignas(8) int64_t params[8] = {0};
    uint32_t litpack[2] = {0x0F0438, 1};  // FORM descriptor + terminator
    char form_buf[64];
    memset(form_buf, ' ', sizeof(form_buf));
    alignas(8) int64_t zone[2] = {(int64_t)sizeof(form_buf),
                                  (int64_t)(intptr_t)form_buf};
    if (for_inquire(params, unit, 0x12083a4ff03, litpack, zone) != 0)
        return false;
    size_t len = sizeof(form_buf);
    while (len > 0 && (form_buf[len - 1] == ' ' || form_buf[len - 1] == '\0')) --len;
    out.assign(form_buf, len);
    return true;
}

// Query both NAME= (0x2B0438) and FORM= (0x0F0438) in a single for_inquire
// call.  Used to revalidate an adopted unit against the ifort runtime at
// half the bridge cost of calling the two helpers separately.
inline bool _ifort_inquire_name_form(int unit, std::string& name_out,
                                     std::string& form_out) {
    if (!for_inquire) return false;
    alignas(8) int64_t params[8] = {0};
    uint32_t litpack[3] = {0x2B0438, 0x0F0438, 1};
    char name_buf[512];
    char form_buf[64];
    memset(name_buf, ' ', sizeof(name_buf));
    memset(form_buf, ' ', sizeof(form_buf));
    alignas(8) int64_t zone[4] = {
        (int64_t)sizeof(name_buf), (int64_t)(intptr_t)name_buf,
        (int64_t)sizeof(form_buf), (int64_t)(intptr_t)form_buf
    };
    if (for_inquire(params, unit, 0x12083a4ff03, litpack, zone) != 0)
        return false;
    size_t nlen = sizeof(name_buf);
    while (nlen > 0 && (name_buf[nlen - 1] == ' ' || name_buf[nlen - 1] == '\0')) --nlen;
    name_out.assign(name_buf, nlen);
    size_t flen = sizeof(form_buf);
    while (flen > 0 && (form_buf[flen - 1] == ' ' || form_buf[flen - 1] == '\0')) --flen;
    form_out.assign(form_buf, flen);
    return true;
}

// Query NAME= (0x2B0438), FORM= (0x0F0438), and ACCESS= (0x020438,
// verified against ifort 2021.4 codegen) in a single for_inquire call.
inline bool _ifort_inquire_name_form_access(int unit, std::string& name_out,
                                            std::string& form_out,
                                            std::string& access_out) {
    if (!for_inquire) return false;
    alignas(8) int64_t params[8] = {0};
    uint32_t litpack[4] = {0x2B0438, 0x0F0438, 0x020438, 1};
    char name_buf[512];
    char form_buf[64];
    char access_buf[64];
    memset(name_buf, ' ', sizeof(name_buf));
    memset(form_buf, ' ', sizeof(form_buf));
    memset(access_buf, ' ', sizeof(access_buf));
    alignas(8) int64_t zone[6] = {
        (int64_t)sizeof(name_buf), (int64_t)(intptr_t)name_buf,
        (int64_t)sizeof(form_buf), (int64_t)(intptr_t)form_buf,
        (int64_t)sizeof(access_buf), (int64_t)(intptr_t)access_buf
    };
    if (for_inquire(params, unit, 0x12083a4ff03, litpack, zone) != 0)
        return false;
    size_t nlen = sizeof(name_buf);
    while (nlen > 0 && (name_buf[nlen - 1] == ' ' || name_buf[nlen - 1] == '\0')) --nlen;
    name_out.assign(name_buf, nlen);
    size_t flen = sizeof(form_buf);
    while (flen > 0 && (form_buf[flen - 1] == ' ' || form_buf[flen - 1] == '\0')) --flen;
    form_out.assign(form_buf, flen);
    size_t alen = sizeof(access_buf);
    while (alen > 0 && (access_buf[alen - 1] == ' ' || access_buf[alen - 1] == '\0')) --alen;
    access_out.assign(access_buf, alen);
    return true;
}

// ── Fortran runtime FLUSH bridge ──
// Both runtimes prefetch whole blocks on unformatted reads (observed
// read(2) of 128KB/8KB for a 60-byte file), so the shared descriptor's
// kernel offset lags the LOGICAL record position, and INQUIRE(POSITION=)
// cannot answer where the runtime actually is (gfortran returns
// UNSPECIFIED for unformatted connections).  FLUSH has a DIFFERENT effect
// per runtime, verified via strace:
//   - ifort (flushqq_): discards read-ahead AND lseek(2)s the descriptor
//     to the logical position — the kernel offset becomes usable.
//   - gfortran (_gfortran_flush_i4): discards read-ahead only; the
//     logical position is obtained via FTELL (_gfortran_ftell_i8_sub,
//     below) instead.
// Both entries share the `int*` unit signature (verified by disassembly).
// The i4 form is used even in -i8 builds — the unit number always fits in
// 32 bits, matching f2c_flush_fortran_unit.
extern "C" void _gfortran_flush_i4(int* unit) __attribute__((weak));
#if defined(F2C_COMPILER_IFORT) && defined(F2C_MIXED_BUILD)
// ifort statically links libifcore.a; a weak reference does NOT pull a
// member out of a static archive (only strong undefined symbols do), so
// flushqq_ would stay NULL in the mixed executable.  Use a strong
// reference in MIXED builds (a converted library unit linked against a
// native Fortran main — the emitter defines F2C_MIXED_BUILD for units
// of a conversion session that contains no PROGRAM unit, i.e. the
// PROGRAM stays native Fortran and the link command carries the Fortran
// runtime): the strong reference forces libifcore's for_portlib.o
// (flushqq_ + curpos) to be linked.  flushqq_ is the ifort FLUSH entry —
// verified via strace to lseek(2) the descriptor to the runtime's logical
// position.  When the conversion session converts the PROGRAM itself the
// executable is pure C++ (plain g++ link, no Fortran runtime) and no unit
// defines F2C_MIXED_BUILD, so flushqq_ stays weak and the pure-C++
// link succeeds without libifcore.
extern "C" void flushqq_(int* unit);
#else
extern "C" void flushqq_(int* unit) __attribute__((weak));
#endif

// gfortran FTELL bridge — returns the runtime's LOGICAL file position
// (the FTELL statement entry; gfortran's stell() reports the pending
// unix_stream.logical_offset).  The Fortran runtime prefetches whole
// blocks on unformatted reads, so the shared descriptor's KERNEL offset
// is a prefetch position, not the record position; FTELL is the only
// public ABI that answers where Fortran actually is.  The i8 form takes
// an int64_t output — used regardless of the -i4/-i8 build, since the
// position is a byte offset that can exceed 2GB.
extern "C" void _gfortran_ftell_i8_sub(int* unit, int64_t* pos) __attribute__((weak));

inline void f2c_flush_fortran_unit(int unit) {
    // Do not gate on F2C_MIXED_BUILD here: a session that converts PROGRAM
    // without external Fortran modules omits F2C_MIXED_BUILD yet can still
    // adopt a unit opened by a native Fortran subroutine (is_adopted).
    // Callers that run unconditionally on C++-owned units (e.g.
    // f2c_sync_position_from_fortran) gate on F2C_MIXED_BUILD / unit flags.
    if (_gfortran_flush_i4) {
        _gfortran_flush_i4(&unit);
    } else if (flushqq_) {
        flushqq_(&unit);
    }
}

// ── Fortran runtime FSEEK bridge ──
// A converted C++ READ on an adopted unit consumes records via pread at
// the tracked offset, but the Fortran runtime's LOGICAL position is
// untouched — a later native Fortran READ on the same unit would resume
// at the already-consumed record and fail (gap_unf_fortran_read_after_
// cpp: converted RIGID reads the RTYPE record, native RBE2_PROC must
// read the NEXT data record; gfortran IOSTAT 5016 / ifort 67).  Both
// runtimes expose the FSEEK statement entry, which repositions the
// runtime's logical position to an absolute byte offset:
//   - gfortran: _gfortran_fseek_sub(unit, offset, whence, iostat) —
//     public GFORTRAN_8 ABI; the 4th argument is optional (NULL-safe,
//     verified by disassembly of libgfortran.so.5).
//   - ifort: FSEEK lowers to a compiler-emitted fseek_/fseeki8_ wrapper
//     (not a library symbol), which forwards BY VALUE to the exported
//     __msportlib_d_fseek_i8(unit, offset, whence).  Same strong/weak
//     reference pattern as flushqq_ below: MIXED_BUILD links libifcore.a
//     where only strong undefined symbols pull members out of the
//     static archive.
extern "C" void _gfortran_fseek_sub(int* unit, int64_t* offset, int* whence, int* iostat) __attribute__((weak));
#if defined(F2C_COMPILER_IFORT) && defined(F2C_MIXED_BUILD)
extern "C" int __msportlib_d_fseek_i8(int64_t unit, int64_t offset, int64_t whence);
#else
extern "C" int __msportlib_d_fseek_i8(int64_t unit, int64_t offset, int64_t whence) __attribute__((weak));
#endif

// Reposition the Fortran runtime's LOGICAL file position to `offset` (a
// byte offset in the file) so a subsequent native Fortran READ on the
// same unit continues after the record the converted C++ side consumed.
// Only regular files are repositioned: pipes/ttys are not seekable and
// the runtime's sseek would corrupt its logical position there.  Failure
// is harmless — the runtime keeps its stale position and the next native
// read re-reads the consumed record, exactly the pre-fix behavior.
inline void f2c_sync_fortran_logical_position(int unit, FILE* fp, int64_t offset) {
    // Do not gate on F2C_MIXED_BUILD here: adopted units (opened by a native
    // Fortran subroutine linked with a converted PROGRAM) exist even when
    // F2C_MIXED_BUILD is undefined, and resync_adopted_read_offset() queries
    // the Fortran runtime unconditionally.  The caller-side gate in
    // sync_position_to_fortran() keeps non-adopted, non-registered pure-C++
    // units off this bridge.
    if (offset < 0 || !fp) return;
    if (!_gfortran_fseek_sub && !__msportlib_d_fseek_i8) return;  // pure-C++ program
    // No S_ISREG fstat gate: this ran once per position push (millions of
    // syscalls per benchmark deck).  _gfortran_fseek_sub fails harmlessly
    // on non-regular streams (iostat is ignored below), so the check only
    // bought a skipped bridge call for unit 5/6 console streams.
    if (_gfortran_fseek_sub) {
        int whence = 0;  // SEEK_SET
        int iostat = 0;
        _gfortran_fseek_sub(&unit, &offset, &whence, &iostat);
        // FSEEK failure is harmless (documented above): the runtime keeps
        // its stale logical position and the next native read re-reads the
        // consumed record — exactly the pre-fix behavior.
        (void)iostat;
    } else if (__msportlib_d_fseek_i8) {
        int64_t whence = 0;  // SEEK_SET — same absolute-position semantics
        __msportlib_d_fseek_i8((int64_t)unit, offset, whence);
    }
}

// Reposition a Fortran-runtime STREAM connection to 0-based byte `offset`
// (Fortran 1-based POS = offset + 1).  On libgfortran, _gfortran_fseek_sub
// moves u->s without updating u->strm_pos, so INQUIRE(POS=) and subsequent
// native STREAM I/O stay stale; a dataless st_write/st_read with POS= updates
// both u->s and u->strm_pos through the public ABI.
inline void f2c_sync_fortran_stream_position(int unit, FILE* fp, int64_t offset,
                                             bool for_write, bool formatted = false) {
    if (offset < 0 || !fp) return;
    if (for_write && _gfortran_st_write && _gfortran_st_write_done) {
        F2cGfcStParameterDt dt;
        memset(&dt, 0, sizeof(dt));
        static const char kF2cName[] = "f2c";
        static char kFmt[] = "(A)";
        static char kAdvNo[] = "NO";
        int32_t iostat = 0;
        dt.common.flags = F2C_IOPARM_DT_HAS_POS | F2C_IOPARM_HAS_IOSTAT;
        dt.common.unit = unit;
        dt.common.filename = kF2cName;
        dt.common.line = 0;
        dt.common.iostat = &iostat;
        dt.pos = offset + 1;
        if (formatted) {
            dt.common.flags |= F2C_IOPARM_DT_HAS_FORMAT | F2C_IOPARM_DT_HAS_ADVANCE;
            dt.format = kFmt;
            dt.format_len = 3;
            dt.advance = kAdvNo;
            dt.advance_len = 2;
        }
        _gfortran_st_write(&dt);
        _gfortran_st_write_done(&dt);
        return;
    }
    if (!for_write && _gfortran_st_read && _gfortran_st_read_done) {
        F2cGfcStParameterDt dt;
        memset(&dt, 0, sizeof(dt));
        static const char kF2cName[] = "f2c";
        static char kFmt[] = "(A)";
        static char kAdvNo[] = "NO";
        int32_t iostat = 0;
        dt.common.flags = F2C_IOPARM_DT_HAS_POS | F2C_IOPARM_HAS_IOSTAT;
        dt.common.unit = unit;
        dt.common.filename = kF2cName;
        dt.common.line = 0;
        dt.common.iostat = &iostat;
        dt.pos = offset + 1;
        if (formatted) {
            dt.common.flags |= F2C_IOPARM_DT_HAS_FORMAT | F2C_IOPARM_DT_HAS_ADVANCE;
            dt.format = kFmt;
            dt.format_len = 3;
            dt.advance = kAdvNo;
            dt.advance_len = 2;
        }
        _gfortran_st_read(&dt);
        _gfortran_st_read_done(&dt);
        return;
    }
    f2c_sync_fortran_logical_position(unit, fp, offset);
}

// ── Fortran runtime BACKSPACE bridge ──
// Mixed build: a unit adopted from the Fortran runtime owns its LOGICAL
// record position and its read-ahead buffer (a gfortran formatted READ
// prefetches whole blocks, so the shared descriptor's KERNEL offset is a
// prefetch position, not the record position).  Rewinding the kernel
// offset from the C++ side would not move the runtime's logical position
// — the BACKSPACE would be a no-op for the next native Fortran READ and
// the record stream shifts (gap_read_ahead_backspace, the NEXTC0
// pattern).  delegate_backspace() rewinds through the runtime that owns
// the position:
//   - gfortran: _gfortran_st_backspace(st_parameter_filepos*) — public
//     GFORTRAN_8 ABI; st_parameter_filepos is exactly
//     st_parameter_common (verified by gfortran 13 codegen: flags=0,
//     unit set, filename/line set for error messages).
//   - ifort: for_backspace(params, unit, flags) is NOT callable from C++
//     — it reads the compiler-emitted stack-argument area below the call
//     frame (verified by disassembly: lea 0x10(%rbp) walks the caller's
//     stack, where ifort places the litpack value zone; a C++ caller
//     has no such zone and the walk corrupts the stack).  ifort exposes
//     no public BACKSPACE entry, so the ifort path uses the FLUSH bridge
//     (flushqq_ discards read-ahead AND lseek(2)s the descriptor to the
//     logical position) to make the kernel offset answer the logical
//     position, then publishes the rewound target through the FSEEK
//     bridge (__msportlib_d_fseek_i8) below.
extern "C" void _gfortran_st_backspace(F2cGfcStParameterCommon*) __attribute__((weak));

// gfortran REWIND entry — public GFORTRAN_8 ABI, same
// st_parameter_filepos layout as st_backspace (verified export in
// libgfortran.so; used by delegate_rewind for adopted units).
extern "C" void _gfortran_st_rewind(F2cGfcStParameterCommon*) __attribute__((weak));

inline bool _ifort_runtime_present() {
    return for_open != nullptr;
}

static_assert(sizeof(F2cGfcStParameterCommon) == 48,
              "gfortran st_parameter_common layout mismatch");
static_assert(offsetof(F2cGfcStParameterInquire, opened) == 56,
              "gfortran inquire.opened offset mismatch");
static_assert(offsetof(F2cGfcStParameterInquire, name) == 232,
              "gfortran inquire.name offset mismatch");

// ── UNFORMATTED RECL unit conversion ──
// The RECL= specifier unit for UNFORMATTED connections is
// compiler-defined: gfortran counts bytes, ifort counts 4-byte words
// (docs/compatibility.md §5).  The UnitManager stores recl internally
// in BYTES so every seek/length computation is byte-based; the value
// handed to the Fortran runtime via register_with_fortran_runtime is
// the ORIGINAL user value, which each runtime converts with its own
// unit.  INQUIRE(RECL=) divides back to the original unit.  Single
// source of truth for the conversion factor (1 consumer for storage,
// 2 for INQUIRE output).
inline int f2c_unformatted_recl_unit() {
#ifdef F2C_COMPILER_IFORT
    return 4;
#else
    return 1;
#endif
}

// ═══════════════════════════════════════════════════════════════
// The DEFINED-I/O internal unit (F2018 12.6.4.8)
//
// A defined-I/O procedure receives an INTEGER unit and transfers through it
// (``write(unit, ...)`` / ``read(unit, ...)``).  For an INTERNAL file the
// processor has no unit number: it hands the procedure a private one and
// routes the procedure's transfers into the parent's internal file.
// gfortran uses -10 for it (measured; ``runtime/f2c_dtio.h`` documents the
// observation), so this runtime registers the same number.
//
// The frame is a thread-local STACK because defined I/O nests — a
// procedure may write another object of a defined-I/O type, which calls
// that type's procedure against the SAME unit (gap_dg_pr107872:
// ``write(unit,'(dt)') this%next`` inside ``write_t``).
//
// Each WRITE statement inside the procedure formats its record into a
// private memstream (``fp``), and the builder appends the statement's text
// to ``text`` when the statement ends.  The record-break characters the
// FORMAT carries ('/' → '\n') stay in that text because they are record
// boundaries; a statement's own terminating newline does not, because
// transfers to the internal unit of a defined-I/O procedure accumulate in
// ONE record (measured on gfortran: two consecutive ``write(lun,'(a)')``
// statements leave "A: 7X" in record 1, not one record each).  The
// destination is filled by ``internal_io_end`` when the call returns.
// ═══════════════════════════════════════════════════════════════
// gfortran hands a defined-I/O procedure -10 for an internal file and ifort
// hands it -6 (both measured by printing the UNIT= dummy).  The number only
// has to match the processor a MIXED build's other side uses; a fully
// converted program is self-consistent either way.
#ifdef F2C_COMPILER_IFORT
inline constexpr int internal_unit_number = -6;
#else
inline constexpr int internal_unit_number = -10;
#endif

struct internal_io_frame {
    FILE* fp = nullptr;      // per-statement memstream (see the block above)
    char* buf = nullptr;     // its buffer, updated by fflush
    size_t size = 0;         // its current length, updated by fflush
    std::string text;        // the accumulated formatted stream
    internal_io_frame* prev = nullptr;
};

inline thread_local internal_io_frame* internal_io_top = nullptr;

// True when the active thread-local defined-I/O internal-file frame owns
// *unit*.  Under gfortran `internal_unit_number` (-10) equals the first
// NEWUNIT= value (libgfortran NEWUNIT_START), so callers must distinguish an
// active internal frame from an external Fortran NEWUNIT connection.
inline bool is_active_internal_unit(int unit) {
    return unit == internal_unit_number && internal_io_top != nullptr;
}

// The transfer stream for a defined-I/O procedure's internal unit, or
// nullptr when no frame is active (a program that writes to a unit the
// processor never handed out).
inline FILE* internal_io_transfer_fp(int unit) {
    if (!is_active_internal_unit(unit))
        return nullptr;
    return internal_io_top->fp;
}

// ── Lightweight unformatted record buffer ─────────────────────────
// Replaces std::vector<unsigned char> on UnitInfo::unf_buf so the hot
// sequential-unformatted append path compiles to a single length check +
// memcpy instead of libstdc++'s _M_range_insert (which showed as 1.10% of
// MYSTRAN C++ cycles).  `clear()` retains the allocated capacity across
// flushes, and `_grow()` allocates uninitialized bytes (no zero-fill).
struct UnfBuf {
    unsigned char* _data = nullptr;
    size_t _len = 0;
    size_t _cap = 0;

    UnfBuf() = default;
    UnfBuf(const UnfBuf& o) {
        if (o._len > 0) {
            _data = new unsigned char[o._len];
            std::memcpy(_data, o._data, o._len);
            _len = o._len;
            _cap = o._len;
        }
    }
    UnfBuf& operator=(const UnfBuf& o) {
        if (this == &o) return *this;
        if (o._len > _cap) {
            unsigned char* nd = new unsigned char[o._len];
            delete[] _data;
            _data = nd;
            _cap = o._len;
        }
        if (o._len > 0) std::memcpy(_data, o._data, o._len);
        _len = o._len;
        return *this;
    }
    UnfBuf(UnfBuf&& o) noexcept : _data(o._data), _len(o._len), _cap(o._cap) {
        o._data = nullptr;
        o._len = 0;
        o._cap = 0;
    }
    UnfBuf& operator=(UnfBuf&& o) noexcept {
        if (this == &o) return *this;
        delete[] _data;
        _data = o._data;
        _len = o._len;
        _cap = o._cap;
        o._data = nullptr;
        o._len = 0;
        o._cap = 0;
        return *this;
    }
    ~UnfBuf() { delete[] _data; }

    bool empty() const { return _len == 0; }
    size_t size() const { return _len; }
    unsigned char* data() { return _data; }
    const unsigned char* data() const { return _data; }
    void clear() { _len = 0; }
    void resize(size_t n) {
        if (n > _cap) _grow(n);
        _len = n;
    }
    void append(const void* src, size_t n) {
        if (n == 0) return;
        if (__builtin_expect(_len + n > _cap, 0)) _grow(_len + n);
        std::memcpy(_data + _len, src, n);
        _len += n;
    }

private:
    __attribute__((noinline)) void _grow(size_t need) {
        size_t ncap = _cap * 2;
        if (ncap < (size_t(1) << 16)) ncap = size_t(1) << 16;
        if (ncap < need) ncap = need;
        unsigned char* nd = new unsigned char[ncap];
        if (_len > 0) std::memcpy(nd, _data, _len);
        delete[] _data;
        _data = nd;
        _cap = ncap;
    }
};

struct UnitInfo {
    FILE* fp = nullptr;
    std::string filename;
    std::string access;      // SEQUENTIAL / DIRECT
    std::string form;        // FORMATTED / UNFORMATTED
    std::string status;      // OLD / NEW / SCRATCH / UNKNOWN
    // ── Connection-class flags (derived, set together with the strings) ──
    // The per-statement WRITE/READ paths must read these, never
    // strcasecmp the strings: a connection's form/access are fixed from
    // open to close, but a per-statement compare re-parses them every
    // time — 68M strcasecmp on MYSTRAN's heaviest deck (~0.6B cycles).
    // Assigned ONLY by set_form/set_access below; a test guard
    // (test_unit_info_connection_flags) rejects any other write site and
    // any strcasecmp of the words in write.h/io.h.
    bool is_unformatted = false;   // form == UNFORMATTED
    bool is_stream = false;        // access == STREAM
    bool is_sequential = false;    // access == SEQUENTIAL
    std::string blank;       // NULL / ZERO
    std::string position;    // ASIS / REWIND / APPEND
    int64_t recl = 0;        // record length for DIRECT access
    int nextrec = 0;         // next record number for DIRECT access
    bool is_open = false;
    bool is_internal = false;
    char* internal_buf = nullptr;
    int internal_len = 0;
    std::string action;  // READ / WRITE / READWRITE
    bool can_write_flag = true;  // cached !(action == "READ", case-insensitive)
    std::string delim;   // NONE / APOSTROPHE / QUOTE
    // True when fp was adopted from the Fortran runtime (dup+fdopen of the
    // runtime's fd).  The C++ side must not advance the shared kernel file
    // offset while reading such a stream — the gfortran runtime tracks its
    // own logical position and would REWIND/BACKSPACE against a stale view
    // (REWIND becomes a no-op, subsequent Fortran reads start mid-file).
    // Reads on adopted streams use pread at a tracked offset instead.
    bool is_adopted = false;
    bool has_fortran_connection() const { return is_adopted || registered_with_fortran; }
    // True when INQUIRE(NAME=) returned a non-empty path at adoption time
    // (false for gfortran SCRATCH connections whose INQUIRE name is blank
    // while filename holds the /proc/self/fd path).  Distinguishes a
    // named→SCRATCH reopen from an unchanged nameless SCRATCH unit.
    bool is_adopted_named = false;
    // Original Fortran-runtime fd duplicated into fp (for O(1) kcmp OFD
    // liveness checks when revalidating adopted connections on Linux).
    int adopted_src_fd = -1;
    int64_t read_offset = 0;   // pread offset for adopted streams
    // The last reposition was a REWIND and no data transfer has happened
    // since.  A sequential connection at BOF sits at character 1 (F2018
    // 12.11.1: INQUIRE(POS=) is 1-based), not at byte offset 0 — gfortran
    // answers 1 after REWIND where a raw byte offset answers 0 (round-26
    // audit O3).
    bool bof_after_rewind = false;
    // The unit's last data transfer was a READ that reported END-OF-FILE.
    //
    // BACKSPACE in that state does NOT move: the next READ still reports
    // end-of-file, and only the BACKSPACE AFTER it walks to the preceding
    // record.  Measured on gfortran 15.2 (formatted sequential, formatted
    // and list-directed reads alike; the unformatted case behaves the same):
    //
    //   read / read / read → EOF / BACKSPACE / read        → still EOF
    //   … then two more BACKSPACEs (no read between) / read → a record
    //   BACKSPACE / read (repeated)                        → always EOF
    //
    // So the position is NOT what decides it: the EOF read leaves the
    // record pointer after the last record, and one decrement lands on the
    // end of a record that was already consumed.  Both gfortran.dg tests
    // this models (backspace_5, backspace_11) carry exactly that extra
    // BACKSPACE, which is why three of them recover the third-from-last
    // record.
    //
    // Cleared by the BACKSPACE that consumes it and by every reposition
    // (REWIND, OPEN); a read that transfers data cannot follow without one.
    bool eof_read_pending = false;
    // ── Pending non-advancing record (F2018 12.6.4.5) ──
    // A READ with ADVANCE='NO' leaves the connection positioned INSIDE the
    // record it read.  The next non-advancing READ on this unit resumes
    // that record instead of loading a new one, so the record's bytes and
    // the offset reached so far must outlive the statement's builder.
    // ``nonadv_pending`` means "the next non-advancing statement resumes";
    // a formatted, list-directed, REWIND, BACKSPACE or unit-position change
    // ends it (an advancing statement consumes the rest of the record).
    bool nonadv_pending = false;
    char nonadv_buf[1024] = {0};
    int nonadv_len = 0;
    int nonadv_off = 0;
    std::string pad;     // YES / NO
    // SIGN= (F2018 12.5.6.8): "PLUS" / "SUPPRESS" / "PROCESSOR_DEFINED".
    // A connection-wide property of the OUTPUT field: SIGN='PLUS' makes a
    // non-negative numeric field carry an explicit '+' (see write.h's
    // list-directed integer arm).
    std::string sign = "PROCESSOR_DEFINED";
    // DECIMAL= (F2018 12.5.6.7): "POINT" / "COMMA" — which character is the
    // decimal separator, and hence which one cannot separate list values.
    std::string decimal;
    long unformatted_rec_end = -1;  // ftell() after last unformatted write/read; -1 = unknown
    // ── Sequential-WRITE truncate guard ──
    // Known file end (exclusive) after this unit's last sequential write.
    // The Fortran "sequential write truncates old content" semantics only
    // requires an ftruncate when a write LANDED BEFORE that end (an
    // overwrite of prior bytes); a pure append (pos == trunc_end) needs no
    // syscall — the file was never longer.  -1 = unknown (first write).
    // Reset on OPEN / REWIND / any position change (position_to /
    // sync_position_from_fortran), where the cached end is no longer valid.
    long seq_trunc_end = -1;
    // ── Pure-append formatted sequential output position ──
    // For a formatted SEQUENTIAL unit written monotonically (pure append,
    // no REWIND/BACKSPACE/overwrite), the FILE* offset after the last
    // completed statement is tracked in USERSpace by adding each
    // statement's memstream byte count.  This avoids the per-statement
    // ftell() (lseek syscall) AND lets the write finalize skip the
    // per-statement fflush() (write syscall) — gfortran does ~1 write
    // syscall per 4KB buffer-full while the C++ path was doing 2 syscalls
    // PER STATEMENT (200k writes → 400k syscalls vs Fortran's 391).
    // -1 = position unknown (first write, or after REWIND/BACKSPACE/READ/
    // position change): the slow path uses ftell+fflush+ftruncate exactly
    // as before.  Reset wherever seq_trunc_end is reset (the two must stay
    // in sync: both go to -1 on any reposition).
    long fmt_append_pos = -1;
    // ── An UNTERMINATED formatted record ──
    // Set by a write whose ADVANCE='NO' left the record open, cleared by the
    // next record-terminating write.  CLOSE of a sequential formatted unit
    // terminates it (F2018 12.6.2.3); without that the next connection to
    // the same file sees the two writes as ONE record
    // (gap_dg_advance_5's ``write(10,'(a,t1,a)',advance='no')`` followed by
    // an append).
    bool record_open = false;
    // Active defined derived-type I/O child-transfer nesting depth
    // (F2018 12.6.4.8.3).  While > 0 on this unit, child WRITE statements
    // do not advance the record on exit and ignore ADVANCE=, and formatted
    // child READ statements leave the unread tail of the current record in
    // place for the next child transfer.
    int dtio_child_depth = 0;
    // A list-directed record left OPEN (ADVANCE='NO') still owes its value
    // separator: the field writer emits one at the END of each value, which
    // only a terminating transfer may keep.  The next piece of the same
    // record writes it first — see write_builder's constructor.
    bool sep_pending = false;
    // ── Where an open record's terminator belongs ──
    // The bytes from an open record's TRANSFER CURSOR to its current END, as
    // left by an ADVANCE='NO' write whose Tn positioning put the cursor
    // inside the record.  A later WRITE that advances the record continues
    // the SAME record (F2018 12.6.2.3), so the record's length is the larger
    // of its existing tail and what that statement writes — gfortran:
    // "abcxxxxxx" plus "def" at the cursor makes "abcdefxxx"
    // (gap_dg_fmt_t_4).  -1 = no tail to pad.
    long record_pad = -1;
    // ── Sequential-UNFORMATTED write buffer ──
    // Records accumulate in this user-space buffer (mirroring libgfortran's
    // GFORTRAN_UNFORMATTED_BUFFER_SIZE buffering) and are flushed to the
    // FILE* only at sync points — buffer overflow, CLOSE/REWIND/BACKSPACE/
    // ENDFILE/FLUSH, or a following READ/formatted-WRITE on the unit.
    // Without it every unformatted record forced an fflush (a write(2)
    // syscall per record), a ~100x regression on record-heavy sequential
    // output (gap_unformatted_write).
    UnfBuf unf_buf;
    long unf_buf_file_pos = -1;  // real file offset of unf_buf[0]; -1 = unknown
    // True while an unformatted record is mid-assembly in unf_buf (between
    // a write_builder's begin_record and its destructor finalize).  While
    // active, flush_unf_buf must NOT land the buffer — a half-assembled
    // record must never reach the file (nested I/O on the same unit inside
    // a WRITE item list would otherwise flush it mid-record and corrupt
    // the marker chain).  The outer builder finalizes the record; the next
    // sync point lands it.
    bool unf_record_active = false;
    // ── Formatted sequential READ strategy ──
    // Two stream regimes need different record readers in
    // read_builder::_read_sequential_record:
    //   • NORMAL buffered stream (plain fopen): the chunked-fread +
    //     fseek-rewind reader (d6420739) makes every short record's over-read
    //     force an fseek that discards libc's read-ahead → ~1 read+lseek
    //     syscall pair per record (MYSTRAN's 2.7MB deck ~265K syscalls).
    //     fgets reads one line via libc's buffer (~1 read per 4KB) — fast.
    //   • Stream whose libc read-ahead never persists (NASTRAN's unit-5
    //     .inp, rdptr==rdend every call): fgets/fgetc refill 1 byte per char
    //     → ~45K syscalls on a 45KB deck.  The fread+rewind reader does bulk
    //     reads that bypass the broken per-char buffer — fast.
    // The regimes are told apart by whether libc retains read-ahead AFTER a
    // bulk fread: a normal stream keeps rdptr < rdend, the broken one does
    // not (fread bypasses its empty buffer).  The mode is decided once after
    // the first record read and cached.  -1 = undecided, 0 = use fread+rewind
    // (broken stream), 1 = use fgets (normal buffered stream).
    int rd_fgets_mode = -1;
    // True when this C++-opened unit was registered in the Fortran
    // runtime's unit table (register_with_fortran_runtime).  The Fortran
    // runtime may then read/write the file at any moment through its own
    // connection, which cannot see C++-side buffered bytes.  Such units
    // AGGREGATE unformatted writes in the same user-space buffer as pure-C++
    // units and land them at sync points (the pull/push in
    // sync_position_from_fortran keeps the two connections' positions
    // coherent).  NOTE: registered_with_fortran is NOT a gate for whether
    // buffering is used — _unf_use_buffer keys only on access==SEQUENTIAL;
    // it is a gate for the runtime-position pull/push and close+reopen
    // resync (sync_position_from_fortran / sync_fortran_runtime_connection).
    // (Previously these units kept a per-record syscall path; it was
    // removed because 15M fflush syscalls exceeded the 60s benchmark
    // threshold — see write_builder finalize.)
    bool registered_with_fortran = false;
    // Cached fd of the Fortran runtime's SECOND connection on this unit
    // (the one register_with_fortran_runtime opened), used by the ifort
    // pull path (sync_position_from_fortran) to read the runtime's
    // logical position off its descriptor's kernel offset after a FLUSH.
    // -1 = not located yet (scan /proc/self/fd once and cache).  The fd
    // lives until close_unit / a close+reopen (sync_fortran_runtime_
    // connection), which reset it so the next pull rescans.
    int fortran_runtime_fd = -1;
    // Optimistic "the Fortran runtime has never needed this unit's file
    // size" gate (benchmark: every formatted WRITE forced a close+reopen
    // to refresh gfortran's cached file size — 47,571 reopens per deck,
    // each ~70 fstat).  While false, position pushes use the cheap FSEEK
    // bridge (1-2 syscalls, position-correct but size-cache-stale); the
    // FIRST evidence that the Fortran side actually moved the file (pull
    // FTELL divergence) or an explicit position operation (REWIND/
    // BACKSPACE/ENDFILE/CLOSE, which Fortran may follow with an
    // overwrite that depends on the size cache) lands one reopen and
    // switches permanently to the conservative path.
    // DIRECT units are NEVER optimistic (their INQUIRE(SIZE=) contract
    // needs the reopen before the Fortran side queries —
    // gap_direct_unf_fortran_read_size_zero).
    bool fortran_touched = false;
    // Position of the last optimistic push (FSEEK bridge), -1 = none yet.
    // The pull compares the runtime's FTELL position against it to detect
    // that a native Fortran statement moved the file.
    long last_published_pos = -1;

    // The logical end-of-data offset of the sequential-unformatted buffer
    // (the file position just past unf_buf's last byte), or -1 when the
    // anchor (unf_buf_file_pos) is unknown.  Single source of truth for
    // this value — every site that needs "where does the buffered data
    // end?" reads it here instead of recomputing
    // (unf_buf_file_pos + unf_buf.size()) inline, which had drifted between
    // sync_position_from_fortran and the write_builder finalize.
    long unf_buf_end() const {
        return (unf_buf_file_pos >= 0)
            ? unf_buf_file_pos + (long)unf_buf.size()
            : -1;
    }

    // ── Connection-attribute setters ──
    // The ONLY sanctioned way to write .form/.access.  Each derives the
    // matching connection-class flag so the flags can never diverge from
    // the strings (a test guard rejects assignment sites that bypass
    // these).  Case-insensitive on purpose: callers pass user/open-time
    // spellings.
    void set_action(const char* a) {
        action = a ? a : "";
        if (!a || !*a) {
            can_write_flag = true;
            return;
        }
        if (action.size() != 4) {
            can_write_flag = true;
            return;
        }
        const char* p = action.c_str();
        for (int i = 0; i < 4; ++i, ++p) {
            char c = (*p >= 'a' && *p <= 'z') ? (char)(*p - 32) : *p;
            if (c != "READ"[i]) {
                can_write_flag = true;
                return;
            }
        }
        can_write_flag = false;
    }
    void set_form(const std::string& f) {
        form = f;
        is_unformatted = (strcasecmp(f.c_str(), "UNFORMATTED") == 0);
    }
    void set_access(const std::string& a) {
        access = a;
        is_stream = (strcasecmp(a.c_str(), "STREAM") == 0);
        is_sequential = (strcasecmp(a.c_str(), "SEQUENTIAL") == 0);
    }
};

// ── Unit lifecycle state machine ────────────────────────────────────
//
// State        | File owner      | Close authority       | Position authority           | Invalidation triggers
// -------------|-----------------|-----------------------|------------------------------|-------------------------------------------
// UNCONNECTED  | none            | runtime no-op         | none                         | OPEN / lazy adoption
// PRECONNECTED | process (0/5/6) | never fclose stdio    | shared stdio/runtime stream  | Fortran OPEN redirect (re-checked lazily)
// CPP_OWNED    | C++ UnitManager | C++ fclose + runtime  | dual: C++ FILE* + pull/push  | CLOSE / reopen with different path/SCRATCH
// ADOPTED      | Fortran runtime | runtime (C++ dup fp)  | runtime (pread + resync)     | runtime CLOSE, name/form/inode/OFD change
//
class UnitManager {
public:
    static UnitManager& instance() {
        // Guard-free fast path: `_singleton` below is constant-initialized, so
        // reading it costs a plain atomic acquire load (plain mov on x86-64)
        // with no dynamic-init check or data race on concurrent first use.
        UnitManager* p = _singleton.load(std::memory_order_acquire);
        if (__builtin_expect(p != nullptr, 1)) return *p;
        return _create();
    }

    // ── Default units (always available) ──
    // Preconnected console units (F2018 13.8.2 / ISO_FORTRAN_ENV
    // error_unit=0, input_unit=5, output_unit=6).  These accessors are the
    // single source of truth for "which unit is preconnected to which
    // stream and name" — runtime branches that previously hard-coded
    // unit==5/6/0 and the "stdin"/"stdout"/"stderr" name literals read
    // from here instead, so a future preconnected unit (or a renamed
    // stream) changes one place, not N scattered literals.  (stdin/stdout/
    // stderr are not constexpr, so the mapping is built at first use
    // rather than as a constexpr table.)
    bool is_preconnected(int unit, FILE* fp = nullptr) const {
        if (unit == 0) return !fp || fp == stderr;
        if (unit == 5) return !fp || fp == stdin;
        if (unit == 6) return !fp || fp == stdout;
        return false;
    }
    FILE* preconnected_stream(int unit) const {
        if (unit == 0) return stderr;
        if (unit == 5) return stdin;
        if (unit == 6) return stdout;
        return nullptr;
    }
    const char* preconnected_name(int unit) const {
        if (unit == 0) return "stderr";
        if (unit == 5) return "stdin";
        if (unit == 6) return "stdout";
        return nullptr;
    }

    void init_defaults();

    // ── OPEN ──
    // Register a freshly C++-opened unit with the Fortran runtime so a
    // later Fortran I/O statement (mixed build) can use the connection.
    // The converted C++ OPEN owns a FILE*; the Fortran runtime owns its
    // own unit table.  Bridging the two is required for NASTRAN patterns
    // like dsocff → dswrit (C++ OPEN unit 8, then Fortran WRITE on it).
    // Both bridges are weak symbols: pure-C++ programs link no Fortran
    // runtime and skip registration.  gfortran and ifort have separate
    // ABI entry points (see the struct definitions above).
    static void register_with_fortran_runtime(
        int unit, const char* filename, const char* access,
        const char* form, const char* status, int64_t recl,
        const char* position = nullptr) {
        // The C++ side has already created the file when STATUS='NEW',
        // so the runtime's NEW check ("file must not exist") would fail.
        // Register with UNKNOWN semantics instead — the connection is
        // what matters, not the creation mode.  REPLACE maps the same
        // way: the C++ side already applied the truncate/create via
        // fopen("w+"), and a later re-registration (sync_fortran_runtime_
        // connection close+reopen) must NOT truncate a file that now
        // holds C++-side data (gap_open_fortran_read: the REWIND-triggered
        // reopen with STATUS='REPLACE' truncated the 11-byte file to 0 →
        // Fortran READ hit EOF).  SCRATCH maps the same way: open_unit
        // already created a private temporary file (info.filename) and
        // retains info.status == "SCRATCH" for auto-delete on CLOSE,
        // while the gfortran runtime forbids a FILE specifier with
        // STATUS='SCRATCH'.  Connecting the runtime to the same temp
        // file with UNKNOWN keeps C++ and Fortran I/O on one file
        // instead of letting Fortran implicitly open fort.<unit>.
        const char* reg_status =
            (strcasecmp(status, "NEW") == 0
             || strcasecmp(status, "REPLACE") == 0
             || strcasecmp(status, "SCRATCH") == 0)
                ? "UNKNOWN" : status;
        const bool has_position = (position && *position);
        if (_gfortran_st_open) {
            F2cGfcStParameterOpen op;
            memset(&op, 0, sizeof(op));
            op.common.flags = F2C_IOPARM_OPEN_HAS_FILE
                            | F2C_IOPARM_OPEN_HAS_STATUS
                            | F2C_IOPARM_OPEN_HAS_ACCESS
                            | F2C_IOPARM_OPEN_HAS_FORM
                            | F2C_IOPARM_HAS_IOSTAT;
            // RECL_IN mirrors what the Fortran compiler emits: the bit is
            // set only when the OPEN statement carries RECL=.  gfortran's
            // new_unit rejects recl=0 with IOSTAT=5002 when RECL_IN is set,
            // which leaves the unit unconnected — a later Fortran READ on
            // it then falls back to fort.<unit> and hits EOF (mixed build,
            // gap_open_fortran_read).  ifort's for_open tolerates recl=0,
            // so only the gfortran bridge needs the guard.
            if (recl > 0) op.common.flags |= F2C_IOPARM_OPEN_HAS_RECL_IN;
            op.common.unit = unit;
            int32_t iostat = 0;
            op.common.iostat = &iostat;
            op.recl_in = recl;
            op.file = const_cast<char*>(filename);
            op.file_len = strlen(filename);
            op.status = const_cast<char*>(reg_status);
            op.status_len = strlen(reg_status);
            op.access = const_cast<char*>(access);
            op.access_len = strlen(access);
            op.form = const_cast<char*>(form);
            op.form_len = strlen(form);
            if (has_position) {
                op.common.flags |= F2C_IOPARM_OPEN_HAS_POSITION;
                op.position = const_cast<char*>(position);
                op.position_len = strlen(position);
            }
            _gfortran_st_open(&op);
        } else if (for_open) {
            // ifort internal ABI — one 4-byte litpack descriptor per
            // keyword (statement order, terminator 1) and an interleaved
            // value zone: file=[len,ptr], recl=[value], status=[len,ptr],
            // access=[len,ptr], form=[len,ptr], optional position=[len,ptr].
            // Verified against ifort 2021.4 codegen (position descriptor
            // 0x3d0438).  The unit is registered even if the flags differ
            // from what the compiler would emit for a partial keyword set —
            // the descriptors only carry keyword identity and the zone
            // carries the values.
            uint32_t litpack[7] = {
                0xd0438,   // file
                0x15010b,  // recl
                0x1a0438,  // status
                0x20438,   // access
                0xf0438,   // form
                1,         // terminator (overwritten if position is set)
                0
            };
            int64_t zone[11] = {
                (int64_t)strlen(filename), (int64_t)(intptr_t)filename,  // file
                (int64_t)recl,                                            // recl
                (int64_t)strlen(reg_status), (int64_t)(intptr_t)reg_status,  // status
                (int64_t)strlen(access), (int64_t)(intptr_t)access,      // access
                (int64_t)strlen(form), (int64_t)(intptr_t)form,          // form
                0, 0                                                      // position
            };
            if (has_position) {
                litpack[5] = 0x3d0438;  // position
                litpack[6] = 1;         // terminator
                zone[9] = (int64_t)strlen(position);
                zone[10] = (int64_t)(intptr_t)position;
            }
            alignas(8) int64_t params[8] = {0};
            for_open(params, unit, 0x12083a4ff03ULL, litpack, zone);
        }
    }

    // ── Sync the Fortran runtime connection after C++-side writes ──
    // In a mixed build the gfortran runtime keeps its own cached file
    // size (unix_stream.file_length, captured once at OPEN via fstat).
    // When the converted C++ side writes records to a DIRECT file behind
    // that connection, the cache goes stale: INQUIRE(SIZE=) answers the
    // OPEN-time size (0 for a freshly created file) and READ checks
    // "(rec-1)*recl >= ssize(u->s)" → "Non-existing record number"
    // (IOSTAT=5002), even though the bytes exist on disk.  gfortran has
    // no public API to refresh the cached size (st_flush only flushes
    // its own dirty buffer and returns early when ndirty==0), so the
    // only correct sync is close + reopen the runtime connection:
    // _gfortran_st_open re-fstats the file and picks up the real size.
    // DIRECT files carry no position state, so reopening is side-effect
    // free; ifort does not cache (it stats the physical file), so the
    // weak-symbol gate naturally limits this to gfortran builds.
    // `pos` (>= 0) additionally repositions the reopened connection:
    // SEQUENTIAL files DO carry position state, and a converted C++ write
    // that ends at `pos` must be followed by a Fortran WRITE that starts
    // there (gap_open_fortran_write_overwrite_variant: without the
    // reopen the stale file_length also breaks the truncate-after-overwrite
    // semantics — the Fortran line overwrote BOF but the C++ tail
    // survived, while pure Fortran truncates it).
    struct NativeConnectionInfo {
        bool queried = false;
        bool opened = false;
        std::string name;
        std::string form;
        std::string access;
    };

    static void _trim_fortran_pad(const char* buf, size_t len, std::string& out) {
        while (len > 0 && (buf[len - 1] == ' ' || buf[len - 1] == '\0')) --len;
        out.assign(buf, len);
    }

    static bool _is_valid_access_name(const std::string& s) {
        return s == "SEQUENTIAL" || s == "DIRECT" || s == "STREAM";
    }

    static NativeConnectionInfo _query_fortran_connection(int unit) {
        NativeConnectionInfo nc;
#ifndef _WIN32
        if (_gfortran_st_inquire) {
            char name_buf[512];
            char form_buf[32];
            char access_buf[32];
            memset(name_buf, ' ', sizeof(name_buf));
            memset(form_buf, ' ', sizeof(form_buf));
            memset(access_buf, ' ', sizeof(access_buf));
            int32_t opened = 0;
            F2cGfcStParameterInquire iq;
            memset(&iq, 0, sizeof(iq));
            iq.common.flags = F2C_IOPARM_INQUIRE_HAS_OPENED
                            | F2C_IOPARM_INQUIRE_HAS_NAME
                            | F2C_IOPARM_INQUIRE_HAS_ACCESS
                            | F2C_IOPARM_INQUIRE_HAS_FORM;
            iq.common.unit = unit;
            iq.opened = &opened;
            iq.name = name_buf;
            iq.name_len = sizeof(name_buf);
            iq.access = access_buf;
            iq.access_len = sizeof(access_buf);
            iq.form = form_buf;
            iq.form_len = sizeof(form_buf);
            _gfortran_st_inquire(&iq);
            nc.queried = true;
            nc.opened = (opened != 0);
            if (!nc.opened) return nc;
            _trim_fortran_pad(name_buf, iq.name_len, nc.name);
            std::string raw_form;
            _trim_fortran_pad(form_buf, iq.form_len, raw_form);
            if (raw_form == "FORMATTED" || raw_form == "UNFORMATTED")
                nc.form = std::move(raw_form);
            std::string raw_access;
            _trim_fortran_pad(access_buf, iq.access_len, raw_access);
            if (_is_valid_access_name(raw_access))
                nc.access = std::move(raw_access);
            return nc;
        }
        if (for_inquire) {
            std::string raw_access;
            if (_ifort_inquire_name_form_access(unit, nc.name, nc.form, raw_access)) {
                nc.queried = true;
                if (_is_valid_access_name(raw_access))
                    nc.access = std::move(raw_access);
                nc.opened = (!nc.name.empty()
                             || nc.form == "FORMATTED"
                             || nc.form == "UNFORMATTED"
                             || !nc.access.empty());
            }
        }
#else
        (void)unit;
#endif
        return nc;
    }

    static void _close_fortran_runtime_unit(int unit, const char* del_status = nullptr) {
        if (_gfortran_st_close) {
            F2cGfcStParameterClose cl;
            memset(&cl, 0, sizeof(cl));
            cl.common.unit = unit;
            int32_t iostat = 0;
            cl.common.iostat = &iostat;
            if (del_status && *del_status) {
                cl.common.flags = F2C_IOPARM_CLOSE_HAS_STATUS;
                cl.status = const_cast<char*>(del_status);
                cl.status_len = strlen(del_status);
            }
            _gfortran_st_close(&cl);
        } else if (for_close) {
            // CLOSE without an explicit STATUS keyword passes only the
            // terminator (ifort defaults to KEEP); passing the status
            // keyword with an empty value triggers forrtl severe (115).
            uint32_t litpack[2] = {1, 0};
            alignas(8) int64_t params[8] = {0};
            alignas(8) int64_t zone[2] = {0, 0};
            if (del_status && *del_status) {
                litpack[0] = 0xc0438;  // status
                litpack[1] = 1;        // terminator
                zone[0] = (int64_t)strlen(del_status);
                zone[1] = (int64_t)(intptr_t)del_status;
            }
            for_close(params, unit, 0x1208384ff00ULL, litpack, zone);
        }
    }

    static void _reset_unit_lifecycle_state(UnitInfo& u) {
        u.is_open = false;
        u.fp = nullptr;
        u.action.clear();
        u.can_write_flag = true;
        u.is_adopted = false;
        u.is_adopted_named = false;
        u.adopted_src_fd = -1;
        u.read_offset = 0;
        u.registered_with_fortran = false;
        u.fortran_runtime_fd = -1;
        u.last_published_pos = -1;
        u.fortran_touched = false;
        u.eof_read_pending = false;
        u.bof_after_rewind = false;
        u.record_open = false;
        u.dtio_child_depth = 0;
        u.record_pad = -1;
        u.unf_buf.clear();
        u.unf_buf_file_pos = -1;
    }

    void sync_fortran_runtime_connection(int unit, int64_t pos = -1) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        if (!_gfortran_st_close || !_gfortran_st_open) return;  // pure-C++ / ifort
        auto it = units_.find(unit);
        if (it == units_.end() || !it->second.is_open) return;
        const UnitInfo& info = it->second;
        _close_fortran_runtime_unit(unit);
        // Re-register with the same parameters (register_with_fortran_runtime
        // maps NEW→UNKNOWN so the already-created file is accepted).
        register_with_fortran_runtime(unit, info.filename.c_str(),
                                      info.access.c_str(), info.form.c_str(),
                                      info.status.c_str(), info.recl);
        // The runtime opened a FRESH descriptor → any cached pull fd is
        // stale; the next sync_position_from_fortran rescans.
        it->second.fortran_runtime_fd = -1;
        if (pos >= 0) {
            auto it2 = units_.find(unit);
            if (it2 != units_.end() && it2->second.fp) {
                if (it2->second.is_stream) {
                    f2c_sync_fortran_stream_position(
                        unit, it2->second.fp, pos,
                        /*for_write=*/it2->second.can_write_flag,
                        !it2->second.is_unformatted);
                } else {
                    f2c_sync_fortran_logical_position(unit, it2->second.fp, pos);
                }
            }
        }
    }

    // ── Land the optimistic state: one close+reopen, then stay conservative ──
    // Ends the FSEEK-bridge optimization for *unit*: reopens the Fortran
    // runtime's connection so gfortran's cached file size is refreshed
    // (the only API-free way — see sync_fortran_runtime_connection), and
    // flips fortran_touched so every later push takes the conservative
    // reopen path.  Called at explicit position operations (REWIND/
    // BACKSPACE/ENDFILE/CLOSE) and when the pull detects the runtime
    // moved the file.  No-op for non-registered / already-touched units.
    void _land_optimistic_sync(int unit) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        auto it = units_.find(unit);
        if (it == units_.end() || !it->second.is_open) return;
        if (it->second.fortran_touched) return;
        if (!it->second.registered_with_fortran) return;
        if (!_gfortran_st_close || !_gfortran_st_open) return;
        // Reopen with the runtime's CURRENT logical position restored:
        // a bare reopen leaves the fresh connection at BOF, which would
        // skew the position math of the explicit operation that follows
        // (backspace_unit computes its record target from the runtime
        // position — gap_open_fortran_backspace).
        int64_t cur = -1;
        if (_gfortran_ftell_i8_sub) {
            int u = unit;
            _gfortran_ftell_i8_sub(&u, &cur);
        }
        sync_fortran_runtime_connection(unit, cur >= 0 ? cur : -1);
        it->second.fortran_touched = true;
    }

    // ── Publish the C++ side's position to the Fortran runtime ──
    // Called after every converted I/O statement that moves the position
    // (WRITE finalize, REWIND, BACKSPACE) so a subsequent native Fortran
    // statement on the same unit continues from the same offset — the
    // push direction of the dual-connection position sync (see
    // sync_position_from_fortran, gap_open_fortran_write_overwrite).
    //   - registered units (opened by C++, SECOND connection in the
    //     runtime): gfortran also needs its cached file_length refreshed
    //     (truncate/INQUIRE semantics), which only close+reopen can do —
    //     sync_fortran_runtime_connection (gfortran-gated); ifort stats
    //     the physical file (no size cache) and just needs the position,
    //     so it falls through to the push below.
    //   - adopted units (opened by Fortran, shared fd): push only — the
    //     runtime owns the file and its size cache; reopening would break
    //     the shared descriptor (mirror of the read-side pread tracking).
    void _sync_fortran_record_position_unlocked(
        int unit, const UnitInfo& info, FILE* fp, int64_t pos, bool record_closed
    ) {
        if (record_closed && pos >= 0 && info.is_sequential && !info.is_unformatted
                && info.has_fortran_connection()) {
#ifndef _WIN32
            struct stat st_pre;
            int fd = fileno(fp);
            const bool pre_is_reg = (fd >= 0 && fstat(fd, &st_pre) == 0 && S_ISREG(st_pre.st_mode));
            const int64_t pre_size = pre_is_reg ? (int64_t)st_pre.st_size : -1;
            if (pre_is_reg && _gfortran_st_rewind && _gfortran_fseek_sub) {
                // Public 48-byte st_parameter_filepos REWIND bridge:
                // _gfortran_fseek_sub alone leaves libgfortran's
                // previous_nonadvancing_write flag set after native ADVANCE='NO'
                // writes, causing a later native CLOSE/REWIND/BACKSPACE to emit
                // a spurious '\n'.  Position to `pos`, call public
                // _gfortran_st_rewind (with IOSTAT, safe even on ACTION='WRITE'
                // units) to let libgfortran clear previous_nonadvancing_write,
                // trim any single phantom '\n' appended at `pos`, and restore
                // both streams to `pos`.
                f2c_sync_fortran_logical_position(unit, fp, pos);
                F2cGfcStParameterCommon fpp;
                memset(&fpp, 0, sizeof(fpp));
                static const char kF2cName[] = "f2c";
                int32_t rw_iostat = 0;
                fpp.flags = F2C_IOPARM_HAS_IOSTAT;
                fpp.unit = unit;
                fpp.filename = kF2cName;
                fpp.line = 0;
                fpp.iostat = &rw_iostat;
                _gfortran_st_rewind(&fpp);
                f2c_flush_fortran_unit(unit);
                struct stat st_post;
                if (pre_is_reg && pre_size == pos && fstat(fd, &st_post) == 0
                        && (int64_t)st_post.st_size == pos + 1) {
                    int _tmp = ftruncate(fd, (off_t)pos);
                    (void)_tmp;
                }
                f2c_sync_fortran_logical_position(unit, fp, pos);
                fseeko(fp, (off_t)pos, SEEK_SET);
                return;
            }
            f2c_sync_fortran_logical_position(unit, fp, pos);
            if (!_gfortran_fseek_sub && __msportlib_d_fseek_i8) {
                // ifort's FSEEK finalizes pending ADVANCE='NO' by writing a
                // single phantom '\n' at `pos`; trim only when size grew by
                // exactly 1 byte from `pos`.
                struct stat st_post;
                if (pre_is_reg && pre_size == pos && fstat(fd, &st_post) == 0
                        && (int64_t)st_post.st_size == pos + 1) {
                    int _tmp = ftruncate(fd, (off_t)pos);
                    (void)_tmp;
                }
            }
            return;
#endif
        }
        if (info.is_stream && pos >= 0 && info.has_fortran_connection()) {
            f2c_sync_fortran_stream_position(unit, fp, pos, /*for_write=*/true,
                                             !info.is_unformatted);
            return;
        }
        f2c_sync_fortran_logical_position(unit, fp, pos);
    }

    void sync_position_to_fortran(int unit, int64_t pos, bool record_closed = false) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        auto it = units_.find(unit);
        if (it == units_.end() || !it->second.is_open) return;
        FILE* fp = it->second.fp;
        if (!fp) return;
        if (it->second.registered_with_fortran && _gfortran_st_close && _gfortran_st_open) {
            auto& _info = it->second;
            if (!_info.fortran_touched
                    && strcasecmp(_info.access.c_str(), "SEQUENTIAL") == 0
                    && strcasecmp(_info.form.c_str(), "FORMATTED") == 0) {
                // Optimistic push (formatted SEQUENTIAL, no evidence the
                // Fortran runtime needs the size cache): publish the
                // position with the cheap FSEEK bridge — 1-2 syscalls
                // instead of close+reopen (~70 fstat per reopen).  The
                // size cache stays stale; the FIRST sign the Fortran side
                // moved the file lands one reopen and switches to the
                // conservative path (see _land_optimistic_sync).  DIRECT
                // units never take this path.
                _sync_fortran_record_position_unlocked(unit, _info, fp, pos, record_closed);
                it->second.last_published_pos = pos;
            } else {
                // DIRECT / UNFORMATTED-sequential / already-touched:
                // keep the immediate reopen (size semantics /
                // buffer-anchor invariants).
                sync_fortran_runtime_connection(unit, pos);
                it->second.last_published_pos = pos;
            }
        } else {
            // Only units backed by a live Fortran runtime connection
            // (adopted from Fortran or dual-registered with it) need the
            // sync push; plain pure-C++ units stay off the bridge even when
            // libgfortran is linked for intrinsics.
            if (it->second.has_fortran_connection())
                _sync_fortran_record_position_unlocked(unit, it->second, fp, pos, record_closed);
            // Track the published position here too (adopted / pure-C++
            // units have no second connection, but the pull path compares
            // against last_published_pos to skip its redundant fseeko —
            // without this it stayed -1 and every pull did a SEEK_SET).
            it->second.last_published_pos = pos;
        }
    }

    // ── Publish the C++ side's position after a converted READ ──
    // Read-path mirror of sync_position_to_fortran.  After a converted
    // READ consumes a record on a C++-opened unit, a later native Fortran
    // READ must continue from the same offset — but its connection holds a
    // stale read-ahead prefetch block, so a bare FSEEK of the LOGICAL
    // position would leave that block intact and the native read would
    // re-consume the C++-side record (gap_open_fortran_backspace: C++ READ
    // + Fortran READ + C++ BACKSPACE interleave).
    //
    // sync_position_to_fortran solves that with a close+reopen of the
    // runtime connection (sync_fortran_runtime_connection) — ~70 fstat
    // syscalls per call.  Reopen also refreshes gfortran's cached
    // file_length, which WRITE pushes need for truncate/INQUIRE semantics.
    // The READ push never changes file size, so that refresh is waste; all
    // the READ push needs is (a) the runtime's read-ahead discarded and
    // (b) its logical position moved — both achieved by FLUSH (discards
    // read-ahead) + FSEEK, ~2 syscalls.  This is the difference between
    // 3M+ syscalls and ~40K on a card-by-card bulk-data read (MYSTRAN
    // reads the deck line-by-line: 137K reopens on the slowest deck).
    //
    // Kept separate from sync_position_to_fortran (not folded into its
    // optimistic branch) because the two pushes have different invariants:
    // the write push MUST eventually reopen to refresh the size cache once
    // writes diverge (fortran_touched), while the read push must NEVER
    // reopen — pure reads keep the connection for the whole run.
    void sync_read_position_to_fortran(int unit, int64_t pos) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        auto it = units_.find(unit);
        if (it == units_.end() || !it->second.is_open) return;
        FILE* fp = it->second.fp;
        if (!fp) return;
        if (it->second.registered_with_fortran
                && (_gfortran_flush_i4 || flushqq_)) {
            // Discard the runtime's read-ahead so a subsequent native READ
            // does not re-consume from a stale prefetch block (the reason
            // the write push reopens); gfortran FLUSH discards read-ahead,
            // ifort FLUSH discards AND lseeks to the logical position.
            f2c_flush_fortran_unit(unit);
        }
        // Position the runtime's LOGICAL offset at the C++ read boundary.
        // gfortran: FSEEK moves unix_stream.logical_offset; ifort: the
        // FLUSH above already lseek(2)'d the descriptor, and the FSEEK is
        // then a consistent no-op.
        if (it->second.is_stream && pos >= 0 && it->second.has_fortran_connection()) {
            f2c_sync_fortran_stream_position(unit, fp, pos, /*for_write=*/false,
                                             !it->second.is_unformatted);
        } else {
            f2c_sync_fortran_logical_position(unit, fp, pos);
        }
        it->second.last_published_pos = pos;
    }

    // ── Pull the Fortran runtime's logical position into the C++ stream ──
    // Mirror of f2c_sync_fortran_logical_position: that pushes the C++
    // position into the Fortran runtime after a converted I/O statement;
    // this pulls the runtime's CURRENT logical position into the C++
    // FILE* before a converted I/O statement starts.  The two directions
    // keep ONE logical position across the two INDEPENDENT connections a
    // mixed-build unit opened by C++ carries: open_unit creates the C++
    // FILE* (its own fd) and registers a SECOND connection with the
    // Fortran runtime (register_with_fortran_runtime → _gfortran_st_open /
    // for_open).  Each fd owns its own file offset, so without the sync
    // the Fortran side always writes from offset 0 and overwrites the
    // C++-side bytes (gap_open_fortran_write_overwrite: C++ WRITE lands
    // on the f2c fd, the later Fortran WRITE clobbers it from offset 0).
    // Only units registered with the runtime (dual connections) need the
    // pull — adopted units already share ONE kernel offset, and pure-C++
    // programs link no runtime (weak symbols stay NULL).
    //   - gfortran: FTELL (_gfortran_ftell_i8_sub) answers the runtime's
    //     LOGICAL position directly (public GFORTRAN_8 ABI).
    //   - ifort: no FTELL bridge; FLUSH (flushqq_) lseek(2)s the runtime's
    //     descriptor to its logical position (verified via strace), so
    //     the runtime fd's kernel offset becomes the logical position.
    void sync_position_from_fortran(int unit);

    bool open_unit(int unit, const char* filename,
                   const char* access = "SEQUENTIAL",
                   const char* form = "FORMATTED",
                   const char* status = "UNKNOWN",
                   const char* action = nullptr,
                   const char* blank = nullptr,
                   const char* position = nullptr,
                   int64_t recl = 0,
                   const char* delim = nullptr,
                   const char* pad = nullptr,
                   const char* sign = nullptr,
                   const char* decimal = nullptr);

    // ── CLOSE ──
    bool open_newunit(int& out_unit, const char* filename,
                      const char* access = "SEQUENTIAL",
                      const char* form = "FORMATTED",
                      const char* status = "UNKNOWN",
                      const char* action = nullptr,
                      const char* blank = nullptr,
                      const char* position = nullptr,
                      int64_t recl = 0,
                      const char* delim = nullptr,
                      const char* pad = nullptr,
                      const char* sign = nullptr,
                      const char* decimal = nullptr) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        for (int u = 10; u < 10000; ++u) {
            auto it = units_.find(u);
            if (it == units_.end() || !it->second.is_open) {
                if (open_unit(u, filename, access, form, status, action,
                              blank, position, recl, delim, pad, sign, decimal)) {
                    out_unit = u;
                    return true;
                }
                return false;
            }
        }
        return false;
    }

    void close_unit(int unit, const char* del_status = nullptr) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        // Land the optimistic FSEEK state BEFORE the connection is torn
        // down: the runtime's size cache has to be current for any
        // INQUIRE/READ the Fortran side does through the (about-to-be-
        // closed) connection, and the reopen itself needs the runtime's
        // open connection.
        _land_optimistic_sync(unit);
        // The unit's Fortran-runtime connection is being torn down (either
        // path below), so any settled-sync cache entry is stale: a later
        // Fortran OPEN of the same unit creates a fresh connection that the
        // next get_fp() must adopt again (mixed build: Fortran OPEN →
        // C++ WRITE after C++ CLOSE, MYSTRAN WRITE_L1M reopen).  This is
        // the close-side mirror of the open_unit comment "A connection
        // adopted later by C++ replaces the entry, so the cache stays
        // consistent": open_unit refreshes the entry, close_unit drops it.
        _sync_attempted_units.erase(unit);
        auto it = units_.find(unit);
        if (it == units_.end() || !it->second.is_open) {
            // Unknown or already closed in the C++ UnitManager: release any
            // Fortran-runtime-owned connection without deleting a previously
            // kept file on disk.
            _close_fortran_runtime_unit(unit, del_status);
            return;
        }

        _clear_fast_slot(unit);
        // Land any buffered unformatted records before the stream closes —
        // fclose alone cannot see data still sitting in the user-space
        // record buffer.
        flush_unf_buf(unit);
        // A formatted SEQUENTIAL record left open by ADVANCE='NO' is
        // terminated by the CLOSE (F2018 12.6.2.3) — the next connection to
        // this file must see it as a complete record.
        if (it->second.record_open && it->second.fp
                && !it->second.is_unformatted) {
            if (it->second.record_pad > 0) {
                long _cur = std::ftell(it->second.fp);
                if (_cur >= 0)
                    std::fseek(it->second.fp, _cur + it->second.record_pad,
                               SEEK_SET);
            }
            std::fputc('\n', it->second.fp);
            it->second.record_open = false;
            it->second.record_pad = -1;
        }
        if (it->second.fp && it->second.fp != stdin
            && it->second.fp != stdout && it->second.fp != stderr) {
            fclose(it->second.fp);
        }
        std::string status_upper = it->second.status;
        for (auto& c : status_upper) c = toupper((unsigned char)c);
        const bool was_scratch = (status_upper == "SCRATCH");
        std::string saved_filename = it->second.filename;
        _mru_clear();
        _reset_unit_lifecycle_state(it->second);
        _recompute_adopted_count_unlocked();

        // Mixed build: release the Fortran-side connection too, so a later
        // Fortran OPEN of the same unit does not hit already_open.
        _close_fortran_runtime_unit(unit, del_status);

        // SCRATCH files or explicit STATUS='DELETE' remove the file on close.
        if (was_scratch || (del_status && strcasecmp(del_status, "DELETE") == 0)) {
            if (!saved_filename.empty() && ::access(saved_filename.c_str(), F_OK) == 0)
                remove(saved_filename.c_str());
        }
    }

    // ── Flush pending unformatted write buffer ──
    // Push a unit's buffered sequential-unformatted records to its FILE*
    // (one fwrite + one fflush, then clear).  No-op when nothing is
    // buffered.  Every sync point that must observe the buffered bytes —
    // buffer overflow, CLOSE/REWIND/BACKSPACE/ENDFILE/FLUSH, a following
    // READ or formatted WRITE on the same unit — calls this so no record
    // is stranded in user memory.
    void _flush_unf_buf_unlocked(int unit) {
        UnitInfo* _inf = _find_info_ptr_unlocked(unit);
        if (!_inf || !_inf->is_open) return;
        UnitInfo& info = *_inf;
        if (info.unf_buf.empty()) return;
        // A record is mid-assembly (nested I/O on this unit inside a WRITE
        // item list): never land a half record.  Skip; the outer builder
        // finalizes the record and a later sync point lands it.
        if (info.unf_record_active) return;
        if (info.fp) {
            // Land the buffer at its ANCHORED file offset — unf_buf_file_pos,
            // not the FILE*'s current position.  The anchor is the single
            // source of truth for where unf_buf[0] belongs on disk (captured
            // from ftell at begin_record).  In a mixed build the position
            // pull (sync_position_from_fortran) fseeko()s the FILE* to the
            // Fortran runtime's logical position — the END of the buffered
            // records, published by the previous write's finalize — before
            // every converted write; writing at that pulled position would
            // flush the records at the buffer end and leave a zero hole at
            // the anchor (gap_unf_stime_cpp_write_hole: STIME record landed
            // at offset 12 instead of 0).  After the fwrite the FILE*
            // naturally sits at anchor + size, which equals the published
            // logical position, so subsequent writes/reads stay consistent.
            long pos = info.unf_buf_file_pos;
            if (pos < 0) pos = ftell(info.fp);  // unknown anchor: current position
            fseeko(info.fp, (off_t)pos, SEEK_SET);
            fwrite(info.unf_buf.data(), 1, info.unf_buf.size(), info.fp);
            fflush(info.fp);
        }
        info.unf_buf.clear();
        info.unf_buf_file_pos = -1;
    }

    void flush_unf_buf(int unit) {
        if (UnitInfo* inf = _fast_lookup(unit)) {
            if (inf->unf_buf.empty()) return;
        }
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        _flush_unf_buf_unlocked(unit);
    }

    // ── Flush every open unit's buffered unformatted records ──
    // Fortran runtimes flush all open units at program termination; the
    // user-space unformatted buffer must land too, or records written
    // without an explicit CLOSE are silently lost.  Idempotent — a second
    // pass finds every buffer empty.
    void flush_all_unf_bufs() {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        for (auto& kv : units_) {
            if (kv.second.is_open) _flush_unf_buf_unlocked(kv.first);
        }
    }

    // ── Get FILE* ──
    FILE* get_fp(int unit);

    // ── The stream a DATA TRANSFER on *unit* writes to ──
    //
    // F2018 12.5.6.10: a unit that is not connected to a file and is
    // referenced by a data transfer is implicitly connected to a
    // processor-determined external file.  gfortran's determination is
    // ``fort.<unit>`` (measured: a bare ``write(10,'(A)') 'hello'`` with no
    // OPEN creates fort.10 holding ``hello\n``; after
    // ``close(10,status='keep')`` a later READ(10) reconnects to fort.11/10
    // the same way).  The READ/WRITE factories ask THIS entry, so a
    // converted program that never OPENs a unit still reaches the file the
    // native compiler would — without an implicit connection every such
    // transfer was silently dropped (``gap_dg_advance_1``'s
    // ``write(10,'(A)',advance='no')``).
    //
    // Deliberately NOT part of ``get_fp``: that accessor is also what REWIND,
    // BACKSPACE and FLUSH read, and connecting a unit on those would turn an
    // error into a no-op on a freshly created empty file.  Only a transfer
    // makes the connection, which is exactly what the standard says.
    FILE* _get_transfer_fp_unlocked(int unit, bool for_read = false) {
        // The DEFINED-I/O internal unit has no connection in this registry:
        // when a thread-local frame is active, its stream belongs to that
        // frame (see the internal_io_frame block above) — never implicitly
        // OPEN unit -10 as a file.  When NO frame is active, unit -10 may
        // be a native Fortran NEWUNIT= connection (libgfortran assigns -10
        // first), so fall through to get_fp(unit) to adopt it.
        if (is_active_internal_unit(unit)) return internal_io_top->fp;
        FILE* fp = _get_fp_unlocked(unit);
        if (fp) {
            if (!for_read) {
                UnitInfo* _inf = _find_info_ptr_unlocked(unit);
                if (_inf && _inf->is_open && _inf->is_adopted)
                    _sync_adopted_write_position_unlocked(unit, *_inf);
            }
            return fp;
        }
#ifdef F2C_COMPILER_IFORT
        // A NEGATIVE unit that is not the defined-I/O frame is not a
        // connection, and ifort's transfer to one goes to the preconnected
        // OUTPUT rather than being refused — `write(unit=-1,fmt=*,iostat=j)
        // "Hello"` prints " Hello" and sets j=0 (asked of ifort 2021.4
        // directly; no `fort.-1` file is created either).  The same unit is
        // still not a valid OPEN target (ifort answers 32 for
        // `open(unit=-11,...)`) and INQUIRE(UNIT=-42) is false, so this is a
        // property of the TRANSFER path only, which is why it lives here.
        // gfortran rejects the statement at COMPILE time ("UNIT number in
        // statement must be non-negative"), so its branch keeps the refusal.
        if (unit < 0) return stdout;
#endif
        // Unit 0 is the preconnected error unit and is not implicitly
        // renamable; every other preconnected unit already answered above.
        if (unit <= 0) return nullptr;
        // The connection's SHAPE is what a Fortran compiler makes for an
        // external unit: formatted, sequential, and — for STATUS='UNKNOWN'
        // + ACTION='READWRITE' — an existing file is kept (never truncated)
        // and a missing one is created.  open_unit also registers the
        // connection with the native runtime in a mixed build, so a
        // subsequent native access reaches the same stream.
        //
        // A READ-ONLY transfer is the exception, and only under ifort.
        // Measured on a 5-line program (`read(12,iostat=ios,err=25,end=20)`)
        // in a clean directory:
        //
        //   gfortran  creates fort.12, takes END=, iostat = -1
        //   ifort     creates NO file,   takes ERR=, iostat = 29
        //
        // A WRITE to the same unconnected unit creates the file under BOTH
        // compilers, so the difference is the read's, not the implicit
        // connection's.  Implicit-opening READWRITE here made the C++ the
        // third behaviour: it CREATED the file and then read it back empty,
        // reporting a bogus end-of-file where ifort reports an error
        // (measured: read_rec_iostat, red on both ifort configs only).
        // ACTION='READ' is what separates the two: fopen("r") on a missing
        // file fails, so the connection is never made and the transfer
        // reports its error.  F2018 12.11.1 makes "the unit is not connected"
        // an error condition, which is what ifort answers.
#if defined(F2C_COMPILER_IFORT)
        const char* _imp_action = for_read ? "READ" : "READWRITE";
#else
        const char* _imp_action = "READWRITE";
#endif
        open_unit(unit, nullptr, "SEQUENTIAL", "FORMATTED", "UNKNOWN",
                  _imp_action);
        UnitInfo* _inf = _find_info_ptr_unlocked(unit);
        return (_inf && _inf->is_open) ? _inf->fp : nullptr;
    }

    FILE* get_transfer_fp(int unit, bool for_read = false) {
        if (UnitInfo* inf = _fast_lookup(unit)) return inf->fp;
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        return _get_transfer_fp_unlocked(unit, for_read);
    }

    // Combined statement-entry resolvers: on the lock-free fast path
    // (non-adopted, non-registered pure-C++ units in [0, _FAST_UNIT_CAP)),
    // they return both the stream and the stable UnitInfo* with zero mutex
    // acquisitions.  Slow path acquires mu_ once.  Returns nullptr for
    // adopted / negative / unconnected units so builders keep their slow path.
    UnitInfo* _resolve_write_unit_slow(int unit, FILE*& out_fp);
    UnitInfo* _resolve_read_unit_slow(int unit, FILE*& out_fp);

    UnitInfo* resolve_write_unit(int unit, FILE*& out_fp) {
        if (UnitInfo* inf = _fast_lookup(unit)) {
            if (__builtin_expect(inf->bof_after_rewind, 0))
                inf->bof_after_rewind = false;
            out_fp = inf->fp;
            return inf;
        }
        return _resolve_write_unit_slow(unit, out_fp);
    }

    UnitInfo* resolve_read_unit(int unit, FILE*& out_fp) {
        if (UnitInfo* inf = _fast_lookup(unit)) {
            if (__builtin_expect(!inf->unf_buf.empty(), 0))
                flush_unf_buf(unit);
            if (__builtin_expect(inf->bof_after_rewind, 0))
                inf->bof_after_rewind = false;
            out_fp = inf->fp;
            return inf;
        }
        return _resolve_read_unit_slow(unit, out_fp);
    }

    // ── Sync unit 5 with the Fortran runtime ──
    // NASTRAN mixed build: the Fortran main opens unit 5 on the .inp
    // file, converted subroutines execute READ(5,...).  The C++ side
    // pre-wires unit 5 to stdin; when the gfortran runtime has
    // redirected it to a real file, adopt that file so C++ READ(5)
    // reads the same data the Fortran main opened.
    //
    // The adopted stream must SHARE the Fortran runtime's file offset:
    // reopening the file with fopen() yields an independent FILE* whose
    // offset starts at 0, so the gfortran runtime's own unit-5 stream is
    // never advanced and a later Fortran READ(5) re-reads the first
    // record (NASTRAN ffhelp D01-04-1A: C++ ffread reads unit 5, then the
    // Fortran INPUT module reads it again → "Bad value during integer
    // read").  Sharing the Fortran runtime's own descriptor (dup + fdopen,
    // unbuffered) keeps one kernel file offset for both sides.
    void _sync_fortran_stdin();

    // ── Sync an arbitrary unit with the Fortran runtime ──
    // Mixed build: the Fortran main may OPEN(UNIT=N, FILE=...) any unit;
    // converted C++ code then WRITE/READs it (NASTRAN dsocff→dswrit,
    // MYSTRAN EIG_LANCZOS F06/ERR pattern).  The C++ UnitManager does not
    // know about those connections, so get_fp() would return nullptr and
    // the converted I/O statement would silently drop the record.  Adopt
    // the Fortran-runtime connection lazily on first access, mirroring
    // _sync_fortran_stdin (unit 6's sync in get_fp delegates here too):
    //   - gfortran: query the unit via the _gfortran_st_inquire bridge
    //     (public ABI) and share the runtime's own fd by inode.
    //   - ifort: no public unit→file query ABI; fall back to the same
    //     conservative fd-table scan used for unit 5.  The scan is
    //     unambiguous only when exactly one external file is owned by the
    //     Fortran runtime at this moment; otherwise keep the unit unknown.
    // Guarded by the weak-symbol checks so pure-C++ programs (no Fortran
    // runtime linked) never adopt an unrelated file.
    //
    // After adopting the fd:
    //   - Write direction: INQUIRE(POSITION=) answers the current position
    //     STATE for formatted connections ('REWIND' after a REWIND
    //     statement, 'APPEND' at EOF, 'ASIS' otherwise); _restore_fortran_
    //     position() realigns the kernel offset so a converted C++ WRITE
    //     honors it (gap_fortran_open_cpp_write).
    //   - Read direction: seed the tracked pread offset at the Fortran
    //     runtime's LOGICAL position.  Both runtimes buffer/prefetch reads,
    //     so the shared descriptor's kernel offset is a prefetch position,
    //     not the record position:
    //       - gfortran: FTELL (_gfortran_ftell_i8_sub) reports the logical
    //         position (INQUIRE POSITION= is UNSPECIFIED for unformatted
    //         connections).
    //       - ifort: FLUSH itself lseek(2)s the descriptor to the logical
    //         position (verified via strace), so ftell() answers it.
    // The tracked offset starts there, so a converted C++ READ continues
    // from the record the Fortran side consumed last
    // (gap_unf_read_after_fortran_rewind: Fortran READs the STIME record,
    // converted C++ must read the next data record).
    void _sync_fortran_unit(int unit);

    // Record an adopted Fortran-runtime connection in the unit registry
    // (shared by the gfortran and ifort adoption paths).  settle=true
    // also marks the sync as attempted so the 1024-fd sweep is not
    // repeated on every get_fp() call.
    void _record_adopted_unit(int unit, FILE* fp, const std::string& name,
                              int64_t read_off, bool settle,
                              const std::string& form = "FORMATTED",
                              bool adopted_named = false,
                              int adopted_src_fd = -1,
                              const std::string& access = "SEQUENTIAL");

    // Check whether a cached adopted entry still matches the Fortran
    // runtime's current connection for `unit`.  The runtime owns an
    // adopted unit's lifetime and may CLOSE(unit) and/or reuse the unit
    // number (e.g. gfortran immediately reuses NEWUNIT=-10 after CLOSE)
    // without notifying C++.  Drops the stale entry and returns false
    // when the runtime reports the unit closed, connected to a different
    // file (or named<->SCRATCH transition), or reopened with a different
    // FORM=.  Must be called while holding mu_.
    bool _is_adopted_fd_alive(const UnitInfo& inf);

    bool _revalidate_adopted_unit(int unit, const UnitInfo& inf);

    // Tear down a stale adopted entry (flush pending unformatted writes
    // to the old dup'd stream, close the dup'd FILE*, clear MRU, and
    // erase the unit from units_ and _sync_attempted_units) without
    // calling the Fortran CLOSE bridge.  Must be called while holding mu_.
    void _drop_adopted_unit(int unit);

    // Write-side mirror of resync_adopted_read_offset(): libgfortran updates
    // unix_stream.logical_offset lazily without lseek(2) on REWIND/BACKSPACE/
    // FSEEK and POSITION='APPEND', and prefetches ahead on native READ.
    // Moving the shared dup()'d fd on adoption or REWIND would desync
    // libgfortran's read-ahead buffer (gap_cpp_rewind_fortran_buf_desync), so
    // only a converted C++ WRITE aligns the shared kernel fd to libgfortran's
    // authoritative logical position (FTELL) after flushing any pending
    // Fortran write buffer.
    static void _sync_adopted_write_position_unlocked(int unit, UnitInfo& info) {
#ifndef _WIN32
        if (!_gfortran_ftell_i8_sub || !info.fp) return;
        if (!info.unf_buf.empty()) return;
        f2c_flush_fortran_unit(unit);
        int64_t logical = -1;
        _gfortran_ftell_i8_sub(&unit, &logical);
        if (logical < 0) return;
        int fd = fileno(info.fp);
        if (fd < 0) return;
        off_t kpos = lseek(fd, 0, SEEK_CUR);
        if (kpos >= 0 && (int64_t)kpos != logical) {
            fseeko(info.fp, (off_t)logical, SEEK_SET);
            clearerr(info.fp);
            info.seq_trunc_end = -1;
            info.fmt_append_pos = -1;
        }
#else
        (void)unit;
        (void)info;
#endif
    }

    // Locate the one external regular file owned by the Fortran runtime
    // but not by the C++ UnitManager, by scanning the descriptor table.
    // Returns the fd when the table is unambiguous (exactly one
    // candidate), -1 otherwise — a later Fortran I/O statement still owns
    // the real streams, so guessing would break the connection it relies
    // on.  The fd (matched by st_dev/st_ino) is authoritative: the
    // pathname a runtime INQUIRE reports may already be stale (the file
    // can have been unlinked/replaced while the fd stayed valid), so the
    // scan yields the fd itself, never a re-stat'ed path.
    //
    // `target_unit` (or -1 to disable) sharpens the scan for gfortran:
    // a candidate fd whose file INQUIRE(FILE=) identifies as ANOTHER
    // connected unit is a named file owned by that unit, not the
    // nameless SCRATCH connection being adopted — exclude it.
    // gap_unf_scratch_rewind_cpp_read_2: Fortran holds the SCRATCH unit
    // AND a second named file open at once; without the exclusion the
    // scan sees two candidates and keeps the unit unknown, so every
    // converted READ reports IOSTAT=-1.  libgfortran cannot match the
    // SCRATCH fd by INQUIRE(FILE=) (its pathname is a deleted temp, no
    // connected unit claims it), so the nameless connection stays the
    // one remaining candidate and is adopted.
    int _scan_fortran_runtime_fd(int target_unit = -1);

    // gfortran-only: is `fd`'s file claimed by a connected unit OTHER
    // than `target_unit`?  Asks the runtime itself (INQUIRE(FILE=...,
    // OPENED=, NUMBER=)) rather than guessing from the pathname — the
    // runtime is the authority on unit→file ownership.  A SCRATCH fd
    // (open-time-unlinked temp) matches no unit and stays a candidate.
    bool _fd_is_other_named_unit(int fd, int target_unit) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        if (!_gfortran_st_inquire) return false;  // ifort: no such query
        std::string path = _fd_path(fd);
        if (path.empty()) return false;
        int32_t opened = 0, number = -1;
        F2cGfcStParameterInquire iq;
        memset(&iq, 0, sizeof(iq));
        iq.common.flags = F2C_IOPARM_INQUIRE_HAS_OPENED
                        | F2C_IOPARM_INQUIRE_HAS_NUMBER
                        | F2C_IOPARM_INQUIRE_HAS_FILE;
        iq.opened = &opened;
        iq.number = &number;
        iq.file = const_cast<char*>(path.c_str());
        iq.file_len = path.size();
        _gfortran_st_inquire(&iq);
        return opened && number != target_unit;
    }

    // Best-effort pathname of an open fd (from /proc/self/fd; may carry a
    // " (deleted)" suffix after the file was unlinked — kept verbatim so a
    // stale name can never be access()'d as a live path).
    std::string _fd_path(int fd) {
        char link[512];
        ssize_t n = readlink(("/proc/self/fd/" + std::to_string(fd)).c_str(),
                             link, sizeof(link) - 1);
        if (n <= 0) return std::string();
        link[n] = '\0';
        return std::string(link, n);
    }

    // True when `fd` belongs to a file the C++ UnitManager already opened
    // (any unit), matched by st_dev/st_ino like _adopt_fortran_fd.
    bool _fd_owned_by_us(int fd) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        struct stat st;
        if (fstat(fd, &st) != 0) return false;
        for (const auto& kv : units_) {
            if (!kv.second.is_open || kv.second.fp == nullptr) continue;
            int ofd = fileno(kv.second.fp);
            if (ofd < 0) continue;
            struct stat ost;
            if (fstat(ofd, &ost) == 0 &&
                ost.st_dev == st.st_dev && ost.st_ino == st.st_ino)
                return true;
        }
        return false;
    }

    // Locate the Fortran runtime's OWN fd for a C++-opened file — the
    // SECOND connection open_unit → register_with_fortran_runtime created
    // (_gfortran_st_open / for_open open their own descriptor on the same
    // file).  Matched by st_dev/st_ino against the file, excluding every
    // fd the C++ UnitManager itself opened (the primary connection).
    // Used by the ifort pull path (sync_position_from_fortran) to read
    // the runtime's logical position off its descriptor's kernel offset
    // after a FLUSH.  Returns -1 when no such fd exists.
    // The exclusion must match the C++ FILE* by FD NUMBER, not inode:
    // a C++-opened unit's SECOND connection in the runtime points at the
    // SAME file (identical st_dev/st_ino), so an inode-based exclusion
    // (_fd_owned_by_us) wrongly discards the very fd this scan looks for
    // and the ifort pull collapses to no-op (gap_open_fortran_backspace
    // on ifort: BACKSPACE computed its rewind target from the stale C++
    // offset and the next native READ re-read LINE 1).
    int _find_runtime_fd(const std::string& nm) {
        struct stat st;
        if (stat(nm.c_str(), &st) != 0 || !S_ISREG(st.st_mode)) return -1;
        // When several descriptors name the file (e.g. the CURRENT
        // register_with_fortran_runtime connection plus a STALE one whose
        // for_close never ran), the CURRENT connection is the one opened
        // most recently — the kernel hands out monotonically increasing fd
        // numbers, so the largest matching fd is the one to pull the
        // logical position from.  Returning the FIRST (lowest) match can
        // pick a leftover connection parked at the write-phase EOF; the
        // subsequent fseeko then lands the C++ stream past the data and
        // the next converted READ misreads the record
        // (gap_unf_cpp_write_clobbers_fortran_3interleave i8_ifort STIME
        // read-back DIFF).
        int best = -1;
        for (int fd = 3; fd < 1024; ++fd) {
            struct stat fst;
            if (fstat(fd, &fst) != 0) continue;
            if (!S_ISREG(fst.st_mode)) continue;
            if (_fd_is_our_stream(fd)) continue;
            if (fst.st_dev == st.st_dev && fst.st_ino == st.st_ino) best = fd;
        }
        return best;
    }

    // True when `fd` still names the file at `nm` (same st_dev/st_ino).
    // Validates the cached ifort-pull fd before lseek: a stale fd (the
    // Fortran runtime closed/reopened its connection through
    // for_close/for_open — internal ABI the C++ side does not track, so
    // the cached number may be closed or reused by an unrelated file)
    // would feed an arbitrary offset into the pull.  On mismatch the
    // caller rescans instead of trusting the cache.
    bool _fd_names_file(int fd, const std::string& nm) {
        struct stat fst, st;
        if (fstat(fd, &fst) != 0 || !S_ISREG(fst.st_mode)) return false;
        if (stat(nm.c_str(), &st) != 0 || !S_ISREG(st.st_mode)) return false;
        return fst.st_dev == st.st_dev && fst.st_ino == st.st_ino;
    }

    // True when `fd` is the descriptor of one of the C++ UnitManager's
    // own FILE* streams — exact fd-number match.  Used by
    // _find_runtime_fd: the runtime's SECOND connection on the same file
    // has a DIFFERENT fd number, so it is never excluded here.
    bool _fd_is_our_stream(int fd) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        for (const auto& kv : units_) {
            if (!kv.second.is_open || kv.second.fp == nullptr) continue;
            if (fileno(kv.second.fp) == fd) return true;
        }
        return false;
    }

    // Shared, unbuffered FILE* over a dup() of the Fortran runtime's fd
    // `fd`.  Both runtimes then read through one kernel file offset, so a
    // C++ READ(5) advances the position a later Fortran READ(5) continues
    // from.  Returns nullptr when no match.
    // The fdopen mode mirrors the descriptor's real access mode
    // (O_RDONLY/O_WRONLY/O_RDWR): a converted WRITE on an adopted unit
    // must actually reach the file (a hardcoded "r" would make glibc
    // silently drop the output, and "w" would truncate an O_WRONLY
    // descriptor).  fdopen never truncates — it only sets stream flags
    // on the already-open fd.
    FILE* _adopt_fortran_fd_fd(int fd) {
        struct stat fst;
        if (fstat(fd, &fst) != 0 || !S_ISREG(fst.st_mode)) return nullptr;
        int dupfd = dup(fd);
        if (dupfd < 0) return nullptr;
        int acc = fcntl(fd, F_GETFL) & O_ACCMODE;
        const char* mode = (acc == O_WRONLY) ? "w"
                             : (acc == O_RDWR) ? "r+"
                                               : "r";
        FILE* fp = fdopen(dupfd, mode);
        if (!fp) { close(dupfd); return nullptr; }
        setbuf(fp, NULL);  // no stdio pre-read: keep the shared offset exact
        return fp;
    }

    // Locate the Fortran runtime's fd for `nm` (matched by st_dev/st_ino)
    // and return a shared, unbuffered FILE* over a dup() of it (see
    // _adopt_fortran_fd_fd).  gfortran/ifort open external units on the
    // lowest free fd (not the unit number), so the match is by inode.
    // Returns nullptr when no fd points at the file.
    FILE* _adopt_fortran_fd(const std::string& nm, int* out_fd = nullptr) {
        struct stat st;
        if (stat(nm.c_str(), &st) != 0 || !S_ISREG(st.st_mode)) return nullptr;
        for (int fd = 3; fd < 1024; ++fd) {
            struct stat fst;
            if (fstat(fd, &fst) != 0) continue;
            if (!S_ISREG(fst.st_mode)) continue;
            if (fst.st_dev == st.st_dev && fst.st_ino == st.st_ino) {
                if (out_fd) *out_fd = fd;
                return _adopt_fortran_fd_fd(fd);
            }
        }
        return nullptr;
    }

    // ── REWIND ──
    // Fortran REWIND: position to beginning of file.
    // Returns true on success, false on error.
    bool rewind_unit(int unit) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        // REWIND is an explicit cross-side position operation: a Fortran
        // overwrite from BOF depends on the runtime's size cache (the
        // truncate-after-overwrite semantics of
        // gap_open_fortran_write_overwrite_variant) — end the optimistic
        // FSEEK state before the reposition.
        _land_optimistic_sync(unit);
        flush_unf_buf(unit);  // buffered records must precede the reposition
        FILE* fp = get_fp(unit);
        if (!fp) return false;
        clearerr(fp);
        UnitInfo& info = get_info(unit);
        if (info.is_adopted) {
            // An adopted unit's LOGICAL record position is owned by the
            // Fortran runtime; stdio rewind only resets the kernel offset,
            // leaving the runtime at the previous read's end — the next
            // converted READ re-seeds its pread offset from that stale
            // runtime position (FTELL) and lands at EOF
            // (gap_unf_cpp_rewind_stale_offset).  Delegate the rewind to
            // the runtime that owns the position (see delegate_rewind).
            return delegate_rewind(unit, info, fp);
        }
        rewind(fp);
        // Sequential-write truncate cache no longer valid after the
        // reposition — a later WRITE from BOF is an overwrite again.
        info.seq_trunc_end = -1;
        info.fmt_append_pos = -1;   // pure-append tracking likewise invalid
        info.bof_after_rewind = true;  // INQUIRE(POS=) answers 1 next
        info.eof_read_pending = false;  // a reposition clears the EOF state
        // Mixed build: a unit opened by C++ carries a SECOND connection
        // registered with the Fortran runtime (open_unit →
        // register_with_fortran_runtime).  Publish the reposition so a
        // later Fortran WRITE/READ continues from BOF instead of the
        // pre-rewind offset (mirror of the adopted path's delegate_rewind,
        // which hands the same reposition to the runtime).
        sync_position_to_fortran(unit, 0);
#if !defined(F2C_MIXED_BUILD)
        // A converted PROGRAM linked with native-Fortran subroutines
        // omits F2C_MIXED_BUILD, so sync_position_to_fortran() is a
        // no-op above (perf gate 02ea79219 for per-write/per-read I/O).
        // open_unit()/close_unit() still bridge via weak symbols, so
        // an explicit REWIND must reposition the runtime connection too.
        if (_gfortran_st_rewind) {
            F2cGfcStParameterCommon fpp;
            memset(&fpp, 0, sizeof(fpp));
            fpp.flags = 0;
            fpp.unit = unit;
            static const char kF2cName[] = "f2c";
            fpp.filename = kF2cName;
            fpp.line = 0;
            _gfortran_st_rewind(&fpp);
        } else if (_gfortran_fseek_sub) {
            int whence = 0;
            int64_t off = 0;
            int iostat = 0;
            _gfortran_fseek_sub(&unit, &off, &whence, &iostat);
            (void)iostat;
        } else if (__msportlib_d_fseek_i8) {
            __msportlib_d_fseek_i8((int64_t)unit, 0, 0);
        } else if (for_close && for_open && !info.filename.empty()) {
            // Static libifcore.a does not pull __msportlib_d_fseek_i8 for
            // a weak reference when F2C_MIXED_BUILD is undefined, whereas
            // for_open/for_close are already linked by native Fortran I/O.
            // Reopening the runtime connection resets its position to BOF
            // without deleting the file or touching C++ info.status.
            _close_fortran_runtime_unit(unit);
            register_with_fortran_runtime(unit, info.filename.c_str(),
                                          info.access.c_str(),
                                          info.form.c_str(),
                                          info.status.c_str(),
                                          info.recl);
        }
#endif
        return true;
    }

    // ── BACKSPACE ──
    // Fortran BACKSPACE: move back by one record.
    // For formatted sequential files, records are separated by newlines.
    // We scan backwards from current position-1 to find the last newline
    // (trailing the just-read record), then continue backwards to find
    // the preceding newline that starts the record boundary.
    // Finally position just after that preceding newline.
    // For unformatted sequential files there are no newlines: each record
    // is [int32 size][data][int32 size], the layout emitted and parsed by
    // write.h/io.h (gfortran -frecord-marker=4, the default).  Record
    // boundaries are recovered by walking the record chain from BOF until
    // the record containing the current position is found; the file is
    // repositioned at the start of that record (or of the preceding one
    // when positioned exactly at a record start), so the next READ
    // re-reads it from its header marker.
    // Returns true on success, false on error.
    bool backspace_unit(int unit) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        _land_optimistic_sync(unit);  // explicit position op → size cache
        flush_unf_buf(unit);  // buffered records must be on disk to re-walk
        FILE* fp = get_fp(unit);
        if (!fp) return false;
        clearerr(fp);
        UnitInfo& info = get_info(unit);
        // BACKSPACE right after an END-OF-FILE read does not move (see
        // UnitInfo::eof_read_pending): the record it would land on was
        // already consumed, so the next READ must still report end-of-file.
        // The flag is consumed here, so the NEXT BACKSPACE walks normally.
        if (info.eof_read_pending) {
            info.eof_read_pending = false;
            return true;
        }
        // Mixed build — a unit adopted from the Fortran runtime: the
        // runtime owns the LOGICAL record position and the read-ahead
        // buffer (a gfortran formatted READ prefetches whole blocks, so
        // the shared descriptor's kernel offset is a prefetch position,
        // not the record position).  Repositioning the kernel offset from
        // here would not move the runtime's logical position — the
        // BACKSPACE would be a no-op for the next native Fortran READ and
        // the record stream shifts (gap_read_ahead_backspace, the NEXTC0
        // pattern).  Delegate the rewind to the Fortran runtime that owns
        // the position (see delegate_backspace / the BACKSPACE bridge).
        if (info.is_adopted) {
            return delegate_backspace(unit, info, fp);
        }
        // Mixed build, C++-opened unit: the C++ FILE* and the unit's
        // SECOND connection in the Fortran runtime are independent.  A
        // native Fortran READ/WRITE between two converted statements
        // advances the runtime's logical position, not the C++ FILE* —
        // computing the rewind target from ftell() here would rewind
        // against a stale offset and the next native READ resumes
        // mid-file (gap_open_fortran_backspace: the C++ offset sat after
        // line 1 while the runtime had consumed lines 2/3, so BACKSPACE
        // repositioned to BOF and the last READ re-read LINE 1).  Pull
        // the runtime's CURRENT logical position into the C++ stream
        // first, mirroring the read-side pull in io.h.
        sync_position_from_fortran(unit);
        long pos = ftell(fp);
        if (pos <= 0) return true;  // At BOF is not an error
        long target = rewind_target(fp, pos, info, false);
        if (target < 0) return false;
        fseek(fp, target, SEEK_SET);
        // Reposition invalidates the sequential-write truncate cache.
        info.seq_trunc_end = -1;
        info.fmt_append_pos = -1;   // pure-append tracking likewise invalid
        info.bof_after_rewind = false;
        clearerr(fp);  // prevent ferror from triggering on err= branches
        // Mixed build: publish the repositioned offset to the unit's SECOND
        // connection in the Fortran runtime (open_unit registered it), so
        // a later Fortran READ/WRITE resumes from the backspaced record
        // instead of the pre-BACKSPACE offset.
        sync_position_to_fortran(unit, target);
        return true;
    }

    // ── ENDFILE ──
    // Fortran ENDFILE writes an endfile record at the current position
    // and positions the file after it.  Data before the endfile record
    // is preserved; data after is discarded (truncation).
    // After ENDFILE, a REWIND or BACKSPACE must precede any READ.
    void endfile_unit(int unit) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        _land_optimistic_sync(unit);  // explicit position op → size cache
        // Land buffered records first: the truncate below would otherwise
        // discard data still sitting in the user-space record buffer.
        flush_unf_buf(unit);
        FILE* fp = get_fp(unit);
        if (!fp) return;
        long pos = ftell(fp);
        if (pos < 0) return;
        int fd = fileno(fp);
        if (fd < 0) return;
        // Flush pending output before truncating
        fflush(fp);
#ifdef _WIN32
        _chsize_s(fd, pos);
#else
        if (ftruncate(fd, pos) != 0) {
            // ftruncate failed — reopen in "w+" as fallback
            auto it = units_.find(unit);
            if (it != units_.end()) {
                fclose(fp);
                fp = fopen(it->second.filename.c_str(), "w+");
                it->second.fp = fp;
            }
        }
#endif
        // Clear EOF/error flags and reposition so that
        // subsequent REWIND + READ will detect EOF correctly.
        clearerr(fp);
        fseek(fp, 0, SEEK_SET);
        get_info(unit).eof_read_pending = false;
    }

    // ── Get UnitInfo reference ──
    // The "unknown unit" answer is a MEMBER, not a function-local static: a
    // local static needs a guarded-init check on every call, which kept this
    // (otherwise trivial) accessor out of line — it showed as get_info 1.98%
    // of total CPU on the MYSTRAN suite with the MRU branch hitting every
    // time.  Same object either way, so the semantics are unchanged.
    UnitInfo& get_info(int unit) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        if (unit == _mru_unit && _mru_ptr) return *_mru_ptr;
        auto it = units_.find(unit);
        if (it == units_.end()) return _empty_info;
        _mru_unit = unit;
        _mru_ptr = &it->second;
        return it->second;
    }

    // MRU-aware lookup returning a pointer (nullptr when absent).  Hot paths
    // that only need the pointer (get_fp / flush_unf_buf) share the single
    // cached lookup instead of each doing their own unordered_map find —
    // a formatted WRITE to the same unit does 3+ finds per statement
    // otherwise (the write factory get_fp, the ctor flush_unf_buf).  The
    // map is never mutated without _mru_clear() first, so _mru_ptr stays
    // valid between calls.
    UnitInfo* _find_info_ptr_unlocked(int unit) {
        if (unit == _mru_unit && _mru_ptr) return _mru_ptr;
        auto it = units_.find(unit);
        if (it == units_.end()) return nullptr;
        _mru_unit = unit;
        _mru_ptr = &it->second;
        return _mru_ptr;
    }

    UnitInfo* _find_info_ptr(int unit) {
        if (UnitInfo* inf = _fast_lookup(unit)) return inf;
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        return _find_info_ptr_unlocked(unit);
    }

    bool is_adopted_unit(int unit) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        UnitInfo* inf = _find_info_ptr(unit);
        return inf && inf->is_open && inf->is_adopted;
    }

    bool has_adopted_units() const {
        return _adopted_count.load(std::memory_order_relaxed) > 0;
    }

    bool has_fortran_connections() const {
        return _fortran_conn_count.load(std::memory_order_relaxed) > 0;
    }

    bool registered_with_fortran(int unit) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        UnitInfo* inf = _find_info_ptr(unit);
        return inf && inf->is_open && inf->registered_with_fortran;
    }

    int64_t adopted_read_offset(int unit) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        return get_info(unit).read_offset;
    }

    void set_adopted_read_offset(int unit, int64_t off) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        get_info(unit).read_offset = off;
    }

    // True while a REWIND is the last reposition on the unit and no data
    // transfer has followed: INQUIRE(POS=) on a sequential connection then
    // answers 1 rather than the 0-based byte offset (round-26 audit O3).
    bool at_rewind_pos(int unit) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        auto it = units_.find(unit);
        return it != units_.end() && it->second.bof_after_rewind;
    }

    void clear_rewind_pos(int unit) {
        if (UnitInfo* inf = _fast_lookup(unit)) {
            if (__builtin_expect(inf->bof_after_rewind, 0))
                inf->bof_after_rewind = false;
            return;
        }
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        auto it = units_.find(unit);
        if (it != units_.end()) it->second.bof_after_rewind = false;
    }

    // Re-query the Fortran runtime's CURRENT logical position on an adopted
    // unit and republish it as the tracked pread offset.  The FSEEK bridge
    // (f2c_sync_fortran_logical_position) publishes the offset AFTER a
    // converted read to the runtime — one direction of the shared-position
    // contract.  The reverse direction, a native Fortran READ advancing the
    // runtime between two converted reads, is only visible by asking the
    // runtime again, so every converted READ re-seeds its pread offset from
    // the runtime's current logical position instead of the offset the
    // previous converted read published (gap_unf_alt_read_cpp_fortran:
    // round 2 reads at the stale offset, hitting the middle of the previous
    // data record; the native side then fails with IOSTAT 5016).
    //   - gfortran: FTELL is a pure query (stell() reports the pending
    //     unix_stream.logical_offset) — no FLUSH, which would drop the
    //     runtime's read-ahead block on every converted read.
    //   - ifort: no FTELL bridge; FLUSH itself lseek(2)s the descriptor to
    //     the logical position (same pattern as _sync_fortran_unit), so
    //     ftell() answers it.
    // Pure-C++ programs (no Fortran runtime) keep the tracked offset.
    int64_t resync_adopted_read_offset(int unit) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        auto& info = get_info(unit);
        if (!info.is_adopted) return info.read_offset;
#ifndef _WIN32
        int64_t logical = -1;
        if (_gfortran_ftell_i8_sub) {
            _gfortran_ftell_i8_sub(&unit, &logical);
        } else if (_ifort_runtime_present() && info.fp) {
            f2c_flush_fortran_unit(unit);
            // Raw fd query: glibc caches the FILE* position after fseek()
            // (e.g. delegate_backspace), so ftell() returns a stale offset
            // once native ifort moves the shared kernel descriptor.
            const int fd = fileno(info.fp);
            const off_t pos = (fd >= 0) ? lseek(fd, 0, SEEK_CUR) : -1;
            if (pos >= 0) logical = static_cast<int64_t>(pos);
        }
        if (logical >= 0) info.read_offset = logical;
#endif
        return info.read_offset;
    }

    // ── Is unit connected? ──
    bool is_connected(int unit) {
        if (_fast_lookup(unit)) return true;
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        auto it = units_.find(unit);
        return it != units_.end() && it->second.is_open;
    }

    bool is_connected_live(int unit) {
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        UnitInfo* inf = _find_info_ptr(unit);
        if (inf && inf->is_open) {
            if (inf->is_adopted) {
                if (_revalidate_adopted_unit(unit, *inf)) return true;
            } else {
                return true;
            }
        }
        NativeConnectionInfo nc = _query_fortran_connection(unit);
        return nc.queried && nc.opened;
    }

    // ── Can write to unit? ──
    // Routes through get_info (MRU-cached) so the per-statement ctor + dtor
    // can_write calls on the same unit share one unit lookup with the rest
    // of the write path, instead of each doing its own unordered_map find.
    bool can_write(int unit) {
        if (UnitInfo* inf = _fast_lookup(unit)) return inf->can_write_flag;
        std::lock_guard<std::recursive_mutex> _lk(mu_);
        UnitInfo* inf = _find_info_ptr_unlocked(unit);
        if (!inf || !inf->is_open) return false;  // unknown / closed unit
        return inf->can_write_flag;
    }

    // ── Access all units (for INQUIRE by filename) ──
    const std::unordered_map<int, UnitInfo>& all_units() const { return units_; }

    // MRU-cached probe for a connected unit (nullptr when absent).  The hot
    // I/O factories only need to TEST a flag before deciding which builder to
    // construct; going through get_info() for that made them copy a whole
    // UnitInfo by value on every WRITE (a reference is not enough to keep the
    // copy off — the empty-object answer has to come from somewhere).
    UnitInfo* find_info(int unit) { return _find_info_ptr(unit); }

private:
    // One-time construction of the singleton instance() publishes.  Still a
    // function-local static (thread-safe init) but reached at most once.
    static UnitManager& _create();

    UnitManager() { init_defaults(); }

    // Byte offset of the record start one record before the LOGICAL
    // position `pos`, or -1 on a scan error.  Shared by the pure-C++
    // backspace path (pos = ftell) and the ifort adopted-unit path
    // (pos = the logical position after a FLUSH resync): the caller
    // repositions the stream to the returned offset.
    //
    // `raw_fd` selects the scan primitive: an adopted stream is an
    // unbuffered dup of the Fortran runtime's descriptor, whose KERNEL
    // offset is the single source of truth — glibc caches the FILE*
    // position internally, so ftell/fseek report a stale offset once the
    // shared kernel offset moves behind our back (a native ifort READ on
    // the same descriptor between two converted BACKSPACEs).  Direct
    // fd lseek/read bypass that cache.  Pure-C++ FILE* streams keep the
    // stdio fseek/fgetc primitives, which track their own buffering.
    static long rewind_target(FILE* fp, long pos, const UnitInfo& info, bool raw_fd) {
        if (strcasecmp(info.form.c_str(), "UNFORMATTED") == 0 &&
            strcasecmp(info.access.c_str(), "SEQUENTIAL") == 0) {
            // O(1) fast path: Fortran unformatted sequential records carry a
            // symmetric 4-byte trailing length marker right before `pos`
            // (`[int32 len][len payload bytes][int32 len]`).  Read that trailing
            // marker at `pos - 4` and verify the matching leading marker at
            // `pos - len - 8`; only fall back to the O(N) forward walk when
            // `pos` is mid-record or the markers do not match (fixes O(N^2)
            // BACKSPACE in NJOY2016 util::skiprz on Test65/Test76/Test87).
            if (pos >= 8) {
                int32_t end_len = -1;
                int32_t start_len = -2;
                int fd_fast = raw_fd ? fileno(fp) : -1;
                bool read_end = false;
                if (raw_fd) {
                    read_end = (pread(fd_fast, &end_len, sizeof(int32_t),
                                      static_cast<off_t>(pos - 4))
                                == (ssize_t)sizeof(int32_t));
                } else {
                    if (fseeko(fp, static_cast<off_t>(pos - 4), SEEK_SET) == 0) {
                        read_end = (fread(&end_len, sizeof(int32_t), 1, fp) == 1);
                    }
                }
                if (read_end && end_len >= 0
                    && static_cast<long>(end_len) <= pos - 8) {
                    long cand = pos - static_cast<long>(end_len) - 8;
                    bool read_start = false;
                    if (raw_fd) {
                        read_start = (pread(fd_fast, &start_len, sizeof(int32_t),
                                            static_cast<off_t>(cand))
                                      == (ssize_t)sizeof(int32_t));
                    } else {
                        if (fseeko(fp, static_cast<off_t>(cand), SEEK_SET) == 0) {
                            read_start = (fread(&start_len, sizeof(int32_t), 1, fp) == 1);
                        }
                    }
                    if (read_start && start_len == end_len) {
                        return cand;
                    }
                }
            }
            long target = 0;
            long rec_start = 0;   // start of the record being walked
            long prev_start = 0;  // start of the preceding record
            bool found = false;
            int fd = raw_fd ? fileno(fp) : -1;
            if (raw_fd) lseek(fd, 0, SEEK_SET);
            else fseeko(fp, 0, SEEK_SET);
            for (;;) {
                int32_t size = 0;
                long next_start = -1;
                if (raw_fd) {
                    if (read(fd, &size, sizeof(int32_t)) != (ssize_t)sizeof(int32_t)) break;  // EOF
                    if (lseek(fd, (off_t)size, SEEK_CUR) < 0) break;
                    int32_t end_marker = 0;
                    if (read(fd, &end_marker, sizeof(int32_t)) != (ssize_t)sizeof(int32_t)) break;
                    next_start = lseek(fd, 0, SEEK_CUR);
                    if (next_start < 0) break;
                    if (pos <= next_start) {
                        target = (pos == rec_start) ? prev_start : rec_start;
                        found = true;
                        break;
                    }
                } else {
                    if (fread(&size, sizeof(int32_t), 1, fp) != 1) break;  // EOF
                    if (fseeko(fp, (off_t)size, SEEK_CUR) != 0) break;
                    int32_t end_marker = 0;
                    if (fread(&end_marker, sizeof(int32_t), 1, fp) != 1) break;
                    next_start = ftell(fp);
                    if (next_start < 0) break;
                    if (pos <= next_start) {
                        target = (pos == rec_start) ? prev_start : rec_start;
                        found = true;
                        break;
                    }
                }
                prev_start = rec_start;
                rec_start = next_start;
            }
            if (!found) target = rec_start;  // past the last record → before it
            return target;
        }
        // Formatted: scan backwards from pos-1 to find the trailing newline
        // of the current record, if any.  BACKSPACE then lands at the start
        // of the record the next READ re-reads:
        //   * positioned exactly at a record boundary (just after the
        //     preceding record's terminator): the consumed record is the
        //     one BEFORE first_nl, so rewind one more newline back;
        //   * positioned mid-record or after a final record that has NO
        //     trailing newline (EOF terminated it): the current record
        //     starts right after first_nl;
        //   * no newline before pos at all (single-record file): the
        //     record starts at BOF.
        int fd = raw_fd ? fileno(fp) : -1;
        // Backward newline search in 4 KB windows.  The historical
        // byte-at-a-time fseek+fgetc (resp. lseek+read) scan cost one
        // lseek syscall per byte — glibc fseek discards the stdio buffer
        // and lseek(2)s on every call, so scanning back over a record of
        // length L issued L syscalls.  MYSTRAN BACKSPACEs once per bulk-
        // data card (nextc20_ → backspace_unit), and each BACKSPACE that
        // lands on a record boundary rewinds to the START of the preceding
        // record (the second scan below), i.e. walks the whole ~80-byte
        // card backward: the hemisphere deck alone burned ~827K lseeks.
        // Read one window per chunk (1 fseek + 1 fread, or 1 pread with no
        // offset move) and scan it in memory instead.
        static constexpr long kRewindChunk = 4096;
        auto scan_nl_back = [&](long from) -> long {
            // Find the last '\n' strictly before `from`, or -1.  `from` is
            // the exclusive upper bound of the region scanned.
            long end = from;
            while (end > 0) {
                long lo = end - kRewindChunk;
                if (lo < 0) lo = 0;
                long len = end - lo;
                char buf[kRewindChunk];
                if (raw_fd) {
                    // pread: the scan must not move the shared descriptor's
                    // kernel offset (delegate_backspace's raw-fd path).
                    if (pread(fd, buf, (size_t)len, lo) != (ssize_t)len) return -1;
                } else {
                    if (fseek(fp, lo, SEEK_SET) != 0) return -1;
                    if (fread(buf, 1, (size_t)len, fp) != (size_t)len) {
                        clearerr(fp);
                        return -1;
                    }
                }
                for (long k = len - 1; k >= 0; --k) {
                    if (buf[k] == '\n') return lo + k;
                }
                end = lo;
            }
            return -1;
        };
        long first_nl = scan_nl_back(pos);
        if (first_nl < 0) return 0;  // single-record file: record starts at BOF
        if (pos == first_nl + 1) {
            // Record boundary: rewind to the start of the record just
            // consumed, i.e. just after the PRECEDING newline.
            long second_nl = scan_nl_back(first_nl);
            return second_nl + 1;  // just after the preceding newline
        }
        // Mid-record or after a newline-less final record: the current
        // record starts just after first_nl.
        return first_nl + 1;
    }

    // Delegate BACKSPACE to the Fortran runtime that owns an adopted
    // unit's LOGICAL record position (see the BACKSPACE bridge above).
    // Returns true when the rewind was performed.  gfortran exposes its
    // public BACKSPACE entry; ifort's for_backspace reads the compiler-
    // emitted stack-argument area below the call frame, so it is not
    // callable from C++ — the ifort path instead uses the FLUSH bridge
    // (flushqq_ lseek(2)s the shared descriptor to the logical position)
    // to make the kernel offset answer the logical position, rewinds one
    // record from there, and publishes the target through the FSEEK
    // bridge so the next native ifort READ resumes after the rewound
    // record.  After either delegate the tracked pread offset is
    // refreshed so a later converted C++ READ resumes correctly too.
    static bool delegate_backspace(int unit, UnitInfo& info, FILE* fp) {
        if (_gfortran_st_backspace) {
            F2cGfcStParameterCommon fpp;
            memset(&fpp, 0, sizeof(fpp));
            fpp.flags = 0;  // no IOSTAT: the C++ backspace_builder owns it
            fpp.unit = unit;
            // filename/line feed the runtime's error reporting if the unit
            // turns out unconnected (gfortran 13 codegen sets both).
            static const char kF2cName[] = "f2c";
            fpp.filename = kF2cName;
            fpp.line = 0;
            _gfortran_st_backspace(&fpp);
            int64_t logical = -1;
            if (_gfortran_ftell_i8_sub)
                _gfortran_ftell_i8_sub(&unit, &logical);
            if (logical >= 0) info.read_offset = logical;
            return true;
        }
        f2c_flush_fortran_unit(unit);
        // Raw fd query: glibc caches the FILE* position, which goes stale
        // once the SHARED kernel offset moves behind our back (a native
        // ifort READ on the same descriptor between converted BACKSPACEs).
        // After the FLUSH the kernel offset IS the logical position.
        long pos = lseek(fileno(fp), 0, SEEK_CUR);
        if (pos <= 0) {
            info.read_offset = 0;
            return true;  // at BOF: nothing to rewind
        }
        long target = rewind_target(fp, pos, info, true);
        if (target < 0) return false;
        // fseek (not lseek): on the unbuffered adopted stream it maps to
        // the same lseek but also re-syncs glibc's cached FILE* position.
        fseek(fp, target, SEEK_SET);
        clearerr(fp);
        info.read_offset = target;
        f2c_sync_fortran_logical_position(unit, fp, target);
        return true;
    }

    // Delegate REWIND to the Fortran runtime that owns an adopted unit's
    // LOGICAL record position (same authority as delegate_backspace).  The
    // stdio stream only rewinds the KERNEL offset; the runtime's logical
    // position stays at the previous read's end, so a later converted READ
    // re-seeds its pread offset from that stale position (FTELL) and lands
    // at EOF (gap_unf_cpp_rewind_stale_offset).  Rewinding through the
    // runtime that owns the position makes the next converted READ and any
    // native read resume at BOF together:
    //   - gfortran: _gfortran_st_rewind(st_parameter_filepos*) — public
    //     GFORTRAN_8 ABI, same st_parameter_common layout as
    //     _gfortran_st_backspace (verified export in libgfortran.so).
    //   - ifort: for_rewind is NOT callable from C++ — it reads the
    //     compiler-emitted stack-argument area below the call frame, like
    //     for_backspace (see delegate_backspace).  ifort exposes no public
    //     REWIND entry, so BOF is published through the FSEEK bridge
    //     (__msportlib_d_fseek_i8), which repositions BOTH the runtime's
    //     logical position and the shared kernel offset — the same effect
    //     as the REWIND statement (verified: a subsequent native ifort
    //     READ resumes at BOF and keeps advancing its logical position).
    //     A stdio rewind()/FLUSH here is deliberately NOT used: it moves
    //     the kernel offset behind the runtime's back, leaving the two
    //     desynced so a following native READ stops advancing the logical
    //     position (observed in the variant test).
    static bool delegate_rewind(int unit, UnitInfo& info, FILE* fp) {
        info.seq_trunc_end = -1;
        info.fmt_append_pos = -1;
        info.bof_after_rewind = true;
        info.eof_read_pending = false;
        if (_gfortran_st_rewind) {
            F2cGfcStParameterCommon fpp;
            memset(&fpp, 0, sizeof(fpp));
            fpp.flags = 0;  // no IOSTAT: the C++ rewind_builder owns it
            fpp.unit = unit;
            // filename/line feed the runtime's error reporting if the unit
            // turns out unconnected (gfortran 13 codegen sets both).
            static const char kF2cName[] = "f2c";
            fpp.filename = kF2cName;
            fpp.line = 0;
            _gfortran_st_rewind(&fpp);
            // Do NOT call rewind(fp) on the shared dup()'d fd here: when
            // offset 0 lies inside libgfortran's active read buffer,
            // _gfortran_st_rewind resets logical_offset to 0 in memory without
            // lseek(2), keeping physical_offset at the prefetched kernel
            // position.  Calling rewind(fp) would lseek the shared fd to 0
            // behind libgfortran's back so the next refill reads the file a
            // second time (gap_cpp_rewind_fortran_buf_desync).  Adopted C++
            // READs use pread(2) at info.read_offset (re-seeded via FTELL),
            // and adopted C++ WRITEs align fp to FTELL on write entry
            // (_sync_adopted_write_position_unlocked), keeping libgfortran's
            // logical_offset as the single position authority.
            clearerr(fp);
            int64_t logical = -1;
            if (_gfortran_ftell_i8_sub)
                _gfortran_ftell_i8_sub(&unit, &logical);
            info.read_offset = (logical >= 0) ? logical : 0;
            return true;
        }
        info.read_offset = 0;
        f2c_sync_fortran_logical_position(unit, fp, 0);
        return true;
    }

    std::unordered_map<int, UnitInfo> units_;
    // The "unknown unit" object get_info() hands out (its callers may write
    // through the reference, e.g. `.delim = x`), so it is one shared member
    // rather than a per-call temporary.
    UnitInfo _empty_info{};
    // Most-recently-used unit cache for get_info(): converted I/O statements
    // query the same unit's UnitInfo several times per statement (write()
    // factory unformatted check, ctor can_write/flush_unf_buf, dtor
    // trunc/get_info, sync) in tight bursts — an unordered_map hash per
    // query showed as get_info ~2-3% of hot F06-output decks.  A single-slot
    // MRU (unit + pointer into units_) hits on consecutive same-unit queries.
    // Invalidated on any units_ mutation (open_unit / close_unit / adopt),
    // where rehash could move the UnitInfo object the pointer names.
    mutable std::recursive_mutex mu_;
    std::atomic<int> _adopted_count{0};
    std::atomic<int> _fortran_conn_count{0};
    void _recompute_adopted_count_unlocked() {
        int adopted = 0;
        int fortran_conns = 0;
        for (const auto& kv : units_) {
            if (!kv.second.is_open) continue;
            if (kv.second.is_adopted) ++adopted;
            if (kv.second.has_fortran_connection()) ++fortran_conns;
        }
        _adopted_count.store(adopted, std::memory_order_relaxed);
        _fortran_conn_count.store(fortran_conns, std::memory_order_relaxed);
    }
    static constexpr int _FAST_UNIT_CAP = 1024;
    std::atomic<UnitInfo*> _fast_units[_FAST_UNIT_CAP]{};
    void _sync_fast_slot(int unit, UnitInfo* ptr) {
        if (unit < 0 || unit >= _FAST_UNIT_CAP) return;
        bool ok = ptr && ptr->is_open && !ptr->is_adopted
                  && !ptr->registered_with_fortran
                  && (!is_preconnected(unit, ptr->fp)
                      || (!_gfortran_st_inquire && !_ifort_runtime_present()));
        _fast_units[unit].store(ok ? ptr : nullptr, std::memory_order_release);
    }
    void _clear_fast_slot(int unit) {
        if (unit >= 0 && unit < _FAST_UNIT_CAP)
            _fast_units[unit].store(nullptr, std::memory_order_release);
    }
    UnitInfo* _fast_lookup(int unit) const {
        if (unit >= 0 && unit < _FAST_UNIT_CAP)
            return _fast_units[unit].load(std::memory_order_acquire);
        return nullptr;
    }
    FILE* _get_fp_unlocked(int unit);
    int _mru_unit = -1;
    UnitInfo* _mru_ptr = nullptr;
    void _mru_clear() { _mru_unit = -1; _mru_ptr = nullptr; }
    // The instance() fast-path pointer: constant-initialized atomic so
    // reading it costs a plain load on x86-64 with release/acquire safety.
    inline static std::atomic<UnitManager*> _singleton{nullptr};
    // Units for which the Fortran-runtime lazy sync (_sync_fortran_unit)
    // has SETTLED — the connection was adopted, or the gfortran INQUIRE
    // named a real file that could not be adopted, or the ifort fd-table
    // scan ran (possibly ambiguous).  Units still connected to the
    // preconnected console (stdin/stdout/stderr) or not opened by Fortran
    // are deliberately NOT cached: the Fortran side may redirect them
    // later, so the next get_fp() re-queries.  A connection adopted later
    // by C++ (open_unit) replaces the entry, so the cache stays consistent.
    std::unordered_set<int> _sync_attempted_units;
    // Set after the first ifort unit-5 fd-table scan, so a failed/ambiguous
    // sync is not re-scanned on every READ(5).  The Fortran main opens
    // unit 5 before any converted subroutine reads it, so the fd table is
    // settled by the first scan.
    bool _unit5_sync_attempted = false;
};

#if !defined(F2C_RT_EXTERN_DECL)
F2C_RT_INLINE void UnitManager::init_defaults() {
    std::lock_guard<std::recursive_mutex> _lk(mu_);
    // Unit 5 = stdin (Fortran default).  Aggregate-init then derive the
    // connection flags via the setters (the flags are the per-statement
    // fast path; the strings answer INQUIRE).
    UnitInfo u5;
    u5.fp = stdin; u5.filename = "stdin";
    u5.set_access("SEQUENTIAL"); u5.set_form("FORMATTED"); u5.status = "OLD";
    u5.is_open = true;
    units_[5] = std::move(u5);
    _sync_fast_slot(5, &units_[5]);
    // Unit 6 = stdout (Fortran default)
    UnitInfo u6;
    u6.fp = stdout; u6.filename = "stdout";
    u6.set_access("SEQUENTIAL"); u6.set_form("FORMATTED"); u6.status = "OLD";
    u6.is_open = true;
    units_[6] = std::move(u6);
    _sync_fast_slot(6, &units_[6]);
    // Unit 0 = stderr (common extension)
    UnitInfo u0;
    u0.fp = stderr; u0.filename = "stderr";
    u0.set_access("SEQUENTIAL"); u0.set_form("FORMATTED"); u0.status = "OLD";
    u0.is_open = true;
    units_[0] = std::move(u0);
    _sync_fast_slot(0, &units_[0]);
}

F2C_RT_INLINE void UnitManager::sync_position_from_fortran(int unit) {
    std::lock_guard<std::recursive_mutex> _lk(mu_);
    auto it = units_.find(unit);
    if (it == units_.end() || !it->second.is_open) return;
    if (!it->second.registered_with_fortran) return;  // adopted / pure-C++
    FILE* fp = it->second.fp;
    if (!fp) return;
    int64_t pos = -1;
    if (_gfortran_ftell_i8_sub) {
        _gfortran_ftell_i8_sub(&unit, &pos);
    } else if (flushqq_) {
        flushqq_(&unit);
        int fd = it->second.fortran_runtime_fd;
        // The cached fd is the runtime's second connection on this
        // file.  It can go stale without the C++ side knowing: a
        // native Fortran CLOSE/REOPEN of the same unit tears down and
        // recreates that connection through for_close/for_open
        // (internal ifort ABI, invisible here), so the cached number
        // may be closed or reused by an unrelated file.  lseek on a
        // stale fd pulls an arbitrary offset into the C++ stream,
        // mispositioning the next converted READ/WRITE — validate the
        // cache still names this file and rescan on mismatch.
        if (fd < 0 || !_fd_names_file(fd, it->second.filename)) {
            // Scan /proc/self/fd once and cache: the runtime's second
            // connection lives until CLOSE/reopen, so a per-call scan
            // would cost ~1024 fstat()s on every converted I/O.
            fd = _find_runtime_fd(it->second.filename);
            it->second.fortran_runtime_fd = fd;
        }
        if (fd >= 0) {
            off_t off = lseek(fd, 0, SEEK_CUR);
            if (off >= 0) {
                // ifort FLUSH semantics: flushqq_ leaves the descriptor
                // at the trailing NEWLINE of the record just consumed,
                // not at the start of the next record (gfortran's FTELL
                // bridge answers the record boundary).  A converted
                // READ starting at that newline would consume an empty
                // record, so step past a newline sitting at the offset
                // to reach the next record start.  Unformatted records
                // carry size markers (never a newline) and an EOF
                // position reads no byte, so both are unaffected.
                if (!it->second.is_unformatted) {
                    char probe = 0;
                    if (pread(fd, &probe, 1, off) == 1 && probe == '\n') off++;
                }
                pos = off;
            }
        }
    }
    if (pos >= 0) {
        // Optimistic state: the runtime's position has drifted from
        // the position the C++ pushes were published at — a native
        // Fortran statement moved the file, so land one reopen (size
        // cache refresh) and switch to the conservative path.  When
        // pos == last_published_pos the runtime never touched the
        // file and the optimization stays (benchmark: write chains
        // stay on the FSEEK bridge).
        auto& _pi = it->second;
        if (!_pi.fortran_touched && _pi.last_published_pos >= 0
                && pos != _pi.last_published_pos)
            _land_optimistic_sync(unit);
        // Mixed build: a native Fortran WRITE/READ since the last
        // converted statement may have moved the runtime's logical
        // position PAST the C++ record buffer's logical end (the
        // position its records are anchored at).  The buffered records
        // are invisible to the Fortran runtime — if they are later
        // flushed at the STALE anchor after the Fortran side appended
        // its own records at the higher position, they overwrite the
        // Fortran records (gap_unf_cpp_write_clobbers_fortran: the C++
        // STIME+RBE2 buffer flush at offset 0 clobbered the
        // native-Fortran RBE3 records).  Land the buffer at its real
        // anchor first, so this reposition starts a FRESH buffer at
        // the pulled position.  The comparison (pos == buffer_end)
        // keeps a pure-C++ sequential write chain on the accumulate
        // path (the write finalize published buffer_end to the
        // runtime, so the pull finds pos == buffer_end and nothing is
        // flushed — no per-record syscall).
        // The buffered records must land at their real anchor BEFORE
        // the reposition, otherwise a later flush would overwrite the
        // Fortran records the runtime just appended at `pos`.  Compare
        // pos to the buffer's logical end and only flush on divergence —
        // this keeps a pure-C++ sequential write chain on the accumulate
        // path (the write finalize published buffer_end to the runtime,
        // so the pull finds pos == buffer_end and nothing is flushed —
        // no per-record syscall).  The anchor (_unf_buf_file_pos) is
        // always set by _unformatted_begin_record before the buffer is
        // first populated, so _buf_end < 0 with a non-empty buffer is a
        // defensive unreachable state; the conservative choice there is
        // still to leave the buffer in place (a forced flush at the
        // pulled FILE* position was tried and regressed
        // gap_unf_cpp_write_clobbers_fortran on the read phase).
        auto& _i = it->second;
        if (!_i.unf_buf.empty() && !_i.unf_record_active) {
            long _buf_end = _i.unf_buf_end();
            if (_buf_end >= 0 && pos != _buf_end)
                flush_unf_buf(unit);
        }
        // Only reposition the C++ stream when the pulled position
        // differs from where it was last published.  In a pure-C++
        // write chain (no native Fortran I/O intervening) the runtime's
        // logical position equals last_published_pos on every pull, and
        // the C++ FILE* already sits there after the previous
        // finalize — the fseeko is a no-op that costs one lseek per
        // I/O statement (strace: 16M lseek on a MYSTRAN deck).
        if (pos != it->second.last_published_pos)
            fseeko(fp, (off_t)pos, SEEK_SET);
    }
}

F2C_RT_INLINE bool UnitManager::open_unit(int unit, const char* filename,
                                          const char* access,
                                          const char* form,
                                          const char* status,
                                          const char* action,
                                          const char* blank,
                                          const char* position,
                                          int64_t recl,
                                          const char* delim,
                                          const char* pad,
                                          const char* sign,
                                          const char* decimal) {
    // F2018 12.5.6: a unit number must be non-negative unless it was
    // assigned by NEWUNIT=.  A negative unit therefore can never name a
    // unit here — NEWUNIT has already replaced it with a free positive
    // one (``open_builder::newunit``) — so it is an error condition, not
    // a connection: refuse it instead of creating ``fort.-1``.  gfortran
    // reports IOSTAT 5002 for it, which ``open_builder::exec`` derives
    // from this false (gap_dg_pr119502).
    std::lock_guard<std::recursive_mutex> _lk(mu_);
    if (unit < 0) return false;
    const bool _is_scratch = status && strcasecmp(status, "SCRATCH") == 0;
    if (units_.count(unit) && units_[unit].is_open) {
        if (!_is_scratch && (!filename || !*filename || units_[unit].filename == filename)) {
            UnitInfo& existing = units_[unit];
            if (blank) existing.blank = blank;
            if (delim) existing.delim = delim;
            if (pad) existing.pad = pad;
            if (sign) existing.sign = sign;
            if (decimal) existing.decimal = decimal;
            if (position) {
                existing.position = position;
                if (strcasecmp(position, "REWIND") == 0) {
                    rewind_unit(unit);
                } else if (strcasecmp(position, "APPEND") == 0 && existing.fp) {
                    flush_unf_buf(unit);
                    clearerr(existing.fp);
                    fseek(existing.fp, 0, SEEK_END);
                    existing.eof_read_pending = false;
                    existing.bof_after_rewind = false;
                }
            }
            _sync_fast_slot(unit, &existing);
            return true;
        }
        close_unit(unit);
    }

    // A user-specified UNIT= is never negative (F2018 12.5.6: only a
    // NEWUNIT=-assigned unit may be).  Rejecting it here — before the
    // default file name and the fopen — keeps OPEN from creating a file
    // for a unit the program could not then address (measured:
    // ``open(-10, FILE=...)`` succeeded and created the file).
    if (unit < 0) return false;

    UnitInfo info;
    // Fortran default filename when none specified: fort.<unit>.
    //
    // A SCRATCH connection is the exception, and it is decided by
    // STATUS= — the specifier that DEFINES scratch-ness — not by whether
    // a name happens to have been filled in yet.  F2018 12.5.6 forbids
    // FILE= together with STATUS='SCRATCH', so such a connection has no
    // name at all; the branch below gives it a private temporary file.
    //
    // Handing it the default ``fort.<unit>`` instead made every
    // concurrent process in one working directory share a single file:
    // measured with gap_dg_pr17286 (``open(unit=10,status='SCRATCH')``)
    // run 64-way in one CWD, 9-12 of 192 runs took another process's
    // bytes and tripped the test's own assertion (STOP 1).  gfortran
    // answers the same program with a private ``/tmp/gfortrantmp*``
    // opened O_EXCL and unlinked at once (traced), never ``fort.10``.
    if (_is_scratch) {
        // The name is chosen HERE, before the mode selection below, and not
        // inside its STATUS branch.  F2018 12.5.6.10: with STATUS='SCRATCH'
        // the FILE= specifier shall not appear, so the processor picks the
        // name — and that is independent of ACTION=, which is what the mode
        // chain switches on.  Naming it inside the STATUS branch left
        // ``filename`` null whenever ACTION= was present (the ACTION branch
        // was taken first), so fopen(nullptr) failed and every
        // ``open(unit, status='scratch', action='readwrite')`` reported
        // iostat 5001 while gfortran connects it.
        static int _scratch_counter = 0;
        _scratch_counter++;
        info.filename = std::string("/tmp/f2c_scratch_")
                      + std::to_string(getpid()) + "_"
                      + std::to_string(_scratch_counter);
        filename = info.filename.c_str();
    } else if (!filename || !*filename) {
        info.filename = std::string("fort.") + std::to_string(unit);
        filename = info.filename.c_str();
    } else {
        info.filename = filename;
    }
    info.set_access(access);
    info.set_form(form);
    info.status = status;
    if (blank) info.blank = blank;
    if (position) info.position = position;
    // UNFORMATTED connections: normalize RECL to bytes so all seek /
    // record-padding math below is byte-based.  The ORIGINAL user
    // value is what gets registered with the Fortran runtime (each
    // runtime applies its own RECL unit); FORMATTED RECL is always
    // in characters and is stored as-is.
    info.recl = recl * (strcasecmp(form, "UNFORMATTED") == 0
                            ? f2c_unformatted_recl_unit() : 1);
    if (action) info.set_action(action);
    if (delim) info.delim = delim;
    if (pad) info.pad = pad;
    if (sign) info.sign = sign;
    if (decimal) info.decimal = decimal;

    // Determine fopen mode based on action first, then fallback to status
    const char* mode = "w";
#ifndef _WIN32
    int write_open_flags = -1;
#endif
    bool write_status_new = false;
    std::string action_lower;
    if (action) {
        action_lower = action;
        for (auto& c : action_lower) c = (c >= 'a' && c <= 'z') ? c - 32 : c;
    }
    // If action is explicitly set, use it to determine mode
    if (action_lower == "READ") {
        // Try "r" first, fall back to opening
        FILE* test_fp = fopen(filename, "r");
        if (test_fp) { fclose(test_fp); mode = "r"; }
        else { mode = "r"; }  // Will fail, which is correct for error reporting
    } else if (action_lower == "WRITE") {
        // Honor STATUS= so existing files are not truncated before POSITION=
        // (e.g. APPEND/ASIS) takes effect; matches gfortran's
        // O_WRONLY [| O_CREAT] without O_TRUNC or O_APPEND so REWIND still
        // overwrites from BOF.
        if (status && (strcasecmp(status, "REPLACE") == 0
                       || strcasecmp(status, "SCRATCH") == 0)) {
            mode = "w";
        } else if (status && strcasecmp(status, "NEW") == 0) {
            write_status_new = true;
#ifndef _WIN32
            write_open_flags = O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC;
#else
            if (filename) {
                FILE* _test = fopen(filename, "r");
                bool _exists = (_test != nullptr);
                if (_test) fclose(_test);
                if (_exists) {
                    info.is_open = false;
                    _mru_clear();
                    _clear_fast_slot(unit);
                    units_[unit] = info;
                    return false;
                }
            }
            mode = "w";
#endif
        } else if (status && strcasecmp(status, "OLD") == 0) {
#ifndef _WIN32
            write_open_flags = O_WRONLY | O_CLOEXEC;
#else
            mode = "r+";
#endif
        } else {
#ifndef _WIN32
            write_open_flags = O_WRONLY | O_CREAT | O_CLOEXEC;
#else
            if (filename) {
                FILE* test_fp = fopen(filename, "r");
                if (test_fp) { fclose(test_fp); mode = "r+"; }
                else { mode = "w"; }
            } else {
                mode = "w";
            }
#endif
        }
    } else if (action_lower == "READWRITE") {
        // r+ requires file to exist; try w+ if file does not exist
        if (filename) {
            FILE* test_fp = fopen(filename, "r");
            if (test_fp) { fclose(test_fp); mode = "r+"; }
            else { mode = "w+"; }
        } else {
            mode = "w+";
        }
    } else if (strcasecmp(status, "OLD") == 0) {
        // OLD: file must exist. fopen will fail for non-existent files.
        // For ACCESS='STREAM' with FORM='UNFORMATTED', use "rb"
        if (strcasecmp(access, "STREAM") == 0) mode = "rb";
        else mode = "r+";
    } else if (strcasecmp(status, "REPLACE") == 0) {
        // REPLACE: create new or replace existing
        if (strcasecmp(access, "STREAM") == 0) mode = "w+b";
        else mode = "w+";
    } else if (strcasecmp(status, "NEW") == 0) {
        // NEW: file must NOT exist. Check with fopen() first.
        if (filename) {
            FILE* _test = fopen(filename, "r");
            bool _exists = (_test != nullptr);
            if (_test) fclose(_test);
            if (_exists) {
                info.is_open = false;
                _mru_clear();
                _clear_fast_slot(unit);
                units_[unit] = info;
                return false;
            }
        }
        mode = "w+";
    } else if (strcasecmp(status, "SCRATCH") == 0) {
        // The temporary name is assigned above, beside the fort.<unit>
        // default — NOT here.  This branch only decides the mode, and it is
        // reachable only when ACTION= is absent (the ACTION branches are
        // taken first), so naming the file here made every
        // ACTION='READ'/'WRITE'/'READWRITE' scratch connection fail.
        info.status = "SCRATCH";
        mode = "w+";
    } else if (strcasecmp(status, "REPLACE") == 0) {
        mode = "w+";
    } else if (strcasecmp(status, "UNKNOWN") == 0 || strcasecmp(status, "") == 0 || status == nullptr) {
        // For ACCESS='STREAM', use binary mode
        if (strcasecmp(access, "STREAM") == 0) {
            FILE* test_fp2 = fopen(filename, "r");
            if (test_fp2) { fclose(test_fp2); mode = "r+b"; }
            else { mode = "w+b"; }
        } else {
            FILE* test_fp2 = fopen(filename, "r");
            if (test_fp2) { fclose(test_fp2); mode = "r+"; }
            else { mode = "w+"; }
        }
    }

    std::string fmode = mode;
    if (strcmp(form, "UNFORMATTED") == 0 && fmode.find('b') == std::string::npos) {
        // Append 'b' for binary if not already present
        fmode += "b";
    }
#ifndef _WIN32
    if (write_open_flags >= 0) {
        int fd = ::open(filename, write_open_flags, 0666);
        if (fd >= 0) {
            info.fp = fdopen(fd, fmode.c_str());
            if (!info.fp) ::close(fd);
        } else if (write_status_new && errno == EEXIST) {
            info.is_open = false;
            _mru_clear();
            _clear_fast_slot(unit);
            units_[unit] = info;
            return false;
        }
    } else {
        info.fp = fopen(filename, fmode.c_str());
    }
#else
    (void)write_status_new;
    info.fp = fopen(filename, fmode.c_str());
#endif

    if (!info.fp) {
        return false;  // OPEN failed
    }
    clearerr(info.fp);

    // Handle POSITION
    if (position) {
        if (strcasecmp(position, "APPEND") == 0) {
            fseek(info.fp, 0, SEEK_END);
        } else if (strcasecmp(position, "REWIND") == 0) {
            rewind(info.fp);
        }
    }

    info.is_open = true;
    _mru_clear();
    units_[unit] = info;

    // Mixed build: register the connection with the Fortran runtime so
    // later Fortran I/O statements on this unit succeed.  Only after
    // the C++ side owns its FILE*; registration failures are not
    // fatal (the C++ side still works standalone).  Pass the ORIGINAL
    // RECL (not the byte-normalized info.recl): each Fortran runtime
    // converts RECL with its own unit.
    register_with_fortran_runtime(unit, info.filename.c_str(),
                                  info.access.c_str(), info.form.c_str(),
                                  info.status.c_str(), recl, position);
    // The Fortran runtime now owns a connection for this unit, so a
    // later Fortran I/O statement may touch the file at any moment
    // through it.  Flag the connection so unformatted writes stay
    // per-record-visible instead of buffering (flush_unf_buf has no
    // hook into the Fortran runtime's I/O).  Pure-C++ programs link
    // no runtime → no registration.
    // A fully-converted executable (PROGRAM converted → no F2C_MIXED_
    // BUILD) has no native-Fortran I/O that could touch a C++-opened
    // unit, so the dual-connection registration (and its per-statement
    // FTELL pull) is dead weight — skip it.
#if defined(F2C_MIXED_BUILD)
    if (_gfortran_st_open || for_open)
        units_[unit].registered_with_fortran = true;
#else
    // Keep sequential/direct units off the per-statement bridge when
    // F2C_MIXED_BUILD is omitted (perf gate 02ea79219 for fully-converted
    // executables linked against libgfortran), while still marking
    // ACCESS='STREAM' units whose second connection was just opened via
    // register_with_fortran_runtime() so mixed incremental builds
    // (converted PROGRAM + native Fortran helpers) keep stream POS=
    // coherent across C++ and Fortran I/O.
    units_[unit].registered_with_fortran =
        info.is_stream && (_gfortran_st_open || for_open);
#endif
    _sync_fast_slot(unit, &units_[unit]);
    _recompute_adopted_count_unlocked();
    return true;
}

F2C_RT_INLINE UnitInfo* UnitManager::_resolve_write_unit_slow(int unit, FILE*& out_fp) {
    std::lock_guard<std::recursive_mutex> _lk(mu_);
    if (is_active_internal_unit(unit)) {
        out_fp = internal_io_top->fp;
        return nullptr;
    }
    if (unit > 0) {
        if (UnitInfo* inf = _find_info_ptr_unlocked(unit)) {
            if (inf->bof_after_rewind) inf->bof_after_rewind = false;
        }
    }
    out_fp = _get_transfer_fp_unlocked(unit, false);
    if (unit <= 0) return nullptr;
    UnitInfo* inf = _find_info_ptr_unlocked(unit);
    return (inf && inf->is_open && !inf->is_adopted) ? inf : nullptr;
}

F2C_RT_INLINE UnitInfo* UnitManager::_resolve_read_unit_slow(int unit, FILE*& out_fp) {
    std::lock_guard<std::recursive_mutex> _lk(mu_);
    if (is_active_internal_unit(unit)) {
        out_fp = internal_io_top->fp;
        return nullptr;
    }
    _flush_unf_buf_unlocked(unit);
    out_fp = _get_transfer_fp_unlocked(unit, true);
    if (unit != 0) {
        if (UnitInfo* inf = _find_info_ptr_unlocked(unit)) {
            if (inf->bof_after_rewind) inf->bof_after_rewind = false;
        }
    }
    if (unit <= 0) return nullptr;
    UnitInfo* inf = _find_info_ptr_unlocked(unit);
    return (inf && inf->is_open && !inf->is_adopted) ? inf : nullptr;
}

F2C_RT_INLINE FILE* UnitManager::_get_fp_unlocked(int unit) {
    UnitInfo* _inf = _find_info_ptr_unlocked(unit);
    if (_inf && _inf->is_open) {
        if (_inf->is_adopted) {
            // An adopted unit is owned by the Fortran runtime, which may
            // CLOSE or reopen the same unit number (e.g. NEWUNIT reuse)
            // without going through C++ close_unit/open_unit.  Revalidate
            // against the runtime before reusing the cached dup'd FILE*.
            if (!_revalidate_adopted_unit(unit, *_inf)) {
                _sync_fortran_unit(unit);
                _inf = _find_info_ptr_unlocked(unit);
                return (_inf && _inf->is_open) ? _inf->fp : nullptr;
            }
            return _inf->fp;
        }
        // Special handling: Fortran may have redirected standard units
        // via OPEN(UNIT=N, FILE=...). Check periodically.  A preconnected
        // unit whose current connection is still the preconnected stream
        // (not yet redirected) is re-synced with the Fortran runtime so
        // a later OPEN(UNIT=N, FILE=...) is observed.
        if (is_preconnected(unit, _inf->fp)) {
            // The input preconnected stream (stdin) carries Fortran
            // read-ahead state that needs its own sync path; other
            // preconnected units use the generic sync.
            if (_inf->fp == stdin)
                _sync_fortran_stdin();
            else
                _sync_fortran_unit(unit);
            // Re-check after sync
            _inf = _find_info_ptr_unlocked(unit);
            if (_inf && _inf->is_open)
                return _inf->fp;
        }
        return _inf->fp;
    }
    // Unit unknown to the C++ UnitManager: it may have been opened by
    // the Fortran runtime (mixed build — Fortran main OPENs a unit,
    // converted C++ code WRITE/READs it).  Adopt the real connection
    // lazily, mirroring the unit 5/6 sync above, so a converted
    // f2c::write(7, ...) reaches the same file the Fortran side owns.
    // Returns nullptr when the unit is genuinely not connected.
    _sync_fortran_unit(unit);
    _inf = _find_info_ptr_unlocked(unit);
    if (_inf && _inf->is_open)
        return _inf->fp;
    return nullptr;
}

F2C_RT_INLINE FILE* UnitManager::get_fp(int unit) {
    if (UnitInfo* inf = _fast_lookup(unit)) return inf->fp;
    std::lock_guard<std::recursive_mutex> _lk(mu_);
    return _get_fp_unlocked(unit);
}

F2C_RT_INLINE void UnitManager::_sync_fortran_stdin() {
    std::lock_guard<std::recursive_mutex> _lk(mu_);
    std::string nm;
    if (_gfortran_st_inquire) {  // gfortran-only: resolve the filename
        NativeConnectionInfo nc = _query_fortran_connection(5);
        if (!nc.opened) return;
        nm = std::move(nc.name);
        if (nm.empty()) return;
        if (const char* pc = preconnected_name(5)) {
            if (nm == pc) return;
        }
    }
#ifndef _WIN32
    if (!nm.empty()) {
        // Share the Fortran runtime's own fd for this file (located by
        // inode — gfortran opens it on the lowest free fd, not fd 5).
        FILE* fp = _adopt_fortran_fd(nm);
        if (fp) {
            _mru_clear();
            _clear_fast_slot(5);
            UnitInfo u5;
            u5.fp = fp; u5.filename = nm;
            u5.set_access("SEQUENTIAL"); u5.set_form("FORMATTED"); u5.status = "OLD";
            u5.is_open = true;
            units_[5] = std::move(u5);
            return;
        }
    } else if (_ifort_runtime_present()) {
        // ifort: no INQUIRE bridge (libifcore has no public unit→file
        // query).  Locate the file the Fortran runtime opened as unit 5
        // by scanning the descriptor table for the one regular external
        // file the C++ UnitManager does not already own.  Fortran
        // preconnects unit 5 to stdin; once the Fortran main has done
        // OPEN(5, FILE=...) the redirected file is the only external
        // input at the moment a converted subroutine first reads it
        // (the mixed-build gap test: data.txt).  When the fd table is
        // ambiguous (several candidate files) keep stdin rather than
        // guess — a later Fortran READ(5) still owns the real stream.
        // Guarded by the ifort-runtime marker so a pure-C++ program
        // (no Fortran runtime linked) never adopts an unrelated file.
        // The scan runs once: the Fortran main opens unit 5 before any
        // converted subroutine reads it, so the fd table is settled by
        // the first READ(5).
        if (_unit5_sync_attempted) return;
        _unit5_sync_attempted = true;
        int cand_fd = _scan_fortran_runtime_fd(5);
        if (cand_fd >= 0) {
            FILE* fp = _adopt_fortran_fd_fd(cand_fd);
            if (fp) {
                _mru_clear();
                _clear_fast_slot(5);
                UnitInfo u5i;
                u5i.fp = fp; u5i.filename = _fd_path(cand_fd);
                u5i.set_access("SEQUENTIAL"); u5i.set_form("FORMATTED"); u5i.status = "OLD";
                u5i.is_open = true;
                units_[5] = std::move(u5i);
                return;
            }
        }
    }
#endif
    // Fallback (no shared fd found): verify the file is openable before
    // adopting it — open_unit() closes the current connection first, so
    // a failed fopen would leave unit 5 disconnected.  Keep stdin as
    // the fallback.  Reopening yields an independent offset, which is
    // only correct when the Fortran side never reads unit 5 again.
    if (nm.empty()) return;
    FILE* test_fp = fopen(nm.c_str(), "r");
    if (!test_fp) return;
    fclose(test_fp);
    open_unit(5, nm.c_str(), "SEQUENTIAL", "FORMATTED", "UNKNOWN");
}

F2C_RT_INLINE void UnitManager::_sync_fortran_unit(int unit) {
    std::lock_guard<std::recursive_mutex> _lk(mu_);
    if (_sync_attempted_units.count(unit)) return;  // adopted / scan settled
    std::string nm;
    // Connection FORM= (FORMATTED/UNFORMATTED).  Default "FORMATTED":
    // the ifort path has no form query before the fd-table scan, and
    // the gfortran INQUIRE below overwrites this with the REAL answer
    // for every connected unit (including nameless SCRATCH — verified
    // gfortran answers "UNFORMATTED" for a SCRATCH UNFORMATTED unit).
    std::string form = "FORMATTED";
    std::string access = "SEQUENTIAL";
    if (_gfortran_st_inquire) {
        NativeConnectionInfo nc = _query_fortran_connection(unit);
        if (!nc.opened) return;
        nm = std::move(nc.name);
        if (!nc.form.empty()) form = std::move(nc.form);
        if (!nc.access.empty()) access = std::move(nc.access);
        if (is_preconnected(unit)) {
            if (!nm.empty()) {
                if (const char* pc = preconnected_name(unit))
                    if (nm == pc) return;
            } else {
                return;
            }
        }
    } else if (!_ifort_runtime_present()) {
        return;  // pure-C++ program: no Fortran runtime to sync with
    }
#ifndef _WIN32
    if (!nm.empty()) {
        int src_fd = -1;
        FILE* fp = _adopt_fortran_fd(nm, &src_fd);
        if (!fp) {
            // Path → inode match failed: the INQUIRE name is only the
            // CURRENT pathname, and after OPEN the file may have been
            // unlinked/replaced while the Fortran runtime's fd still
            // points at the OPEN-time file (the runtimes' REPLACE
            // creates a fresh inode, leaving the old one alive under
            // the open fd).  Fall back to the same conservative
            // fd-table scan used for ifort: the one external regular
            // file owned by the runtime right now is this unit's
            // connection (ambiguous → keep the unit unknown).
            int cand_fd = _scan_fortran_runtime_fd(unit);
            if (cand_fd >= 0) {
                src_fd = cand_fd;
                fp = _adopt_fortran_fd_fd(cand_fd);
            }
        }
        if (fp) {
            // Do not move the shared kernel fd on adoption: libgfortran
            // prefetches ahead on READ and updates logical_offset lazily on
            // REWIND, so seeking fp here would desync an active read buffer.
            // Adopted C++ READs use pread(2) at read_offset (seeded from
            // FTELL below) and adopted C++ WRITEs align fp to FTELL on write
            // entry (_sync_adopted_write_position_unlocked).
            f2c_flush_fortran_unit(unit);
            int64_t _logical_pos = -1;
            if (_gfortran_ftell_i8_sub)
                _gfortran_ftell_i8_sub(&unit, &_logical_pos);
            long _kpos = ftell(fp);
            _record_adopted_unit(unit, fp, nm,
                                 _logical_pos >= 0 ? _logical_pos
                                                   : (_kpos >= 0 ? _kpos : 0),
                                 false, form, true, src_fd, access);
        }
        // INQUIRE named a real Fortran-owned file: a failed inode
        // adoption is a process-level anomaly, not a retryable state
        // (the file would still not match on the next attempt), so
        // settle permanently rather than re-query on every get_fp().
        _sync_attempted_units.insert(unit);  // settled (adopted or failed)
        return;
    }
    // Nameless-connection / ifort path: a gfortran SCRATCH (empty
    // INQUIRE name) falls through to here too; for ifort there is no
    // gfortran-style INQUIRE bridge, but the INQUIRE statement's own
    // entry (for_inquire) answers the unit's NAME — even for a SCRATCH
    // connection (named=.FALSE. yet NAME= gives the real /tmp path,
    // verified against ifort 2021.4).  Adopt the runtime's fd by
    // inode like any named file; fall back to the descriptor-table
    // scan (same heuristics as unit 5) when the unit is nameless or
    // not connected.
    std::string inq_name;
    std::string inq_form;
    std::string inq_access;
    if (_ifort_inquire_name_form_access(unit, inq_name, inq_form, inq_access)) {
        if (inq_form == "FORMATTED" || inq_form == "UNFORMATTED")
            form = inq_form;
        if (_is_valid_access_name(inq_access))
            access = inq_access;
    }
    if (!inq_name.empty()) {
        // Preconnected console names (mirror of the gfortran guard
        // above): a unit still wired to the console must keep its
        // default stream — never adopt a file that merely shares the
        // preconnected stream's name.  Not cached, so a later Fortran
        // OPEN(6, FILE=...) is still seen.
        if (const char* pc = preconnected_name(unit))
            if (inq_name == pc) return;
        int src_fd = -1;
        FILE* fp = _adopt_fortran_fd(inq_name, &src_fd);
        if (fp) {
            f2c_flush_fortran_unit(unit);
            long _pos = ftell(fp);
            _record_adopted_unit(unit, fp, inq_name,
                                 _pos >= 0 ? _pos : 0, true, form, true, src_fd,
                                 access);
            return;
        }
    }
    // Preconnected console units (0/5/6) keep their default wiring when
    // the runtime reports no redirect — never guess them from the fd
    // table: an unrelated Fortran file left open by the program would
    // become the "one external candidate" and swallow WRITE(6) output
    // (gap_unf_scratch_rewind_cpp_read_2: after the SCRATCH unit is
    // adopted, sidefile.bin was the only remaining fd and got adopted
    // as unit 6).  Mirrors the gfortran nm.empty() guard above; also
    // NOT cached, so a later Fortran OPEN(6, FILE=...) is still seen.
    if (is_preconnected(unit)) return;
    int cand_fd = _scan_fortran_runtime_fd(unit);
    if (cand_fd >= 0) {
        FILE* fp = _adopt_fortran_fd_fd(cand_fd);
        if (fp) {
            f2c_flush_fortran_unit(unit);
            long _pos = ftell(fp);
            // Carry the form queried above (gfortran INQUIRE answers
            // FORM= for nameless SCRATCH connections too): the fd-scan
            // adoption is the SCRATCH path, and UnitInfo.form is the
            // authority f2c::write/read auto-detection + INQUIRE(FORM=)
            // read — dropping it here defaults a SCRATCH UNFORMATTED
            // connection to "FORMATTED" (gap_unf_fortran_open_scratch_
            // variant: converted INQUIRE(FORM=) must answer
            // "UNFORMATTED" on an adopted SCRATCH unit).
            _record_adopted_unit(unit, fp, _fd_path(cand_fd),
                                 _pos >= 0 ? _pos : 0, false, form, false, cand_fd,
                                 access);
        }
    }
    // The scan ran (possibly ambiguous): settle so the 1024-fd sweep is
    // not repeated on every get_fp() call.
    _sync_attempted_units.insert(unit);
#endif
}

F2C_RT_INLINE void UnitManager::_drop_adopted_unit(int unit) {
    auto it = units_.find(unit);
    if (it != units_.end()) {
        if (it->second.is_adopted && it->second.is_open && it->second.fp) {
            flush_unf_buf(unit);
            it = units_.find(unit);
            if (it != units_.end() && it->second.fp)
                fclose(it->second.fp);
        }
        _mru_clear();
        _clear_fast_slot(unit);
        if (it != units_.end())
            units_.erase(it);
    }
    _recompute_adopted_count_unlocked();
    _sync_attempted_units.erase(unit);
}

F2C_RT_INLINE bool UnitManager::_is_adopted_fd_alive(const UnitInfo& inf) {
#ifndef _WIN32
    // Same-path reopen / delete+recreate detection: inode identity catches
    // delete+recreate; kernel OFD identity (Linux kcmp KCMP_FILE) catches
    // same-inode close+reopen (e.g. gfortran reusing NEWUNIT=-10).
    if (inf.is_adopted_named && inf.fp) {
        int afd = fileno(inf.fp);
        struct stat cur_st, path_st;
        if (afd >= 0 && fstat(afd, &cur_st) == 0
                && stat(inf.filename.c_str(), &path_st) == 0
                && (path_st.st_dev != cur_st.st_dev
                    || path_st.st_ino != cur_st.st_ino)) {
            return false;
        }
    }
#if defined(__linux__) && defined(SYS_kcmp)
    if (inf.fp) {
        int afd = fileno(inf.fp);
        if (afd >= 0) {
            pid_t pid = getpid();
            if (inf.adopted_src_fd >= 0 && inf.adopted_src_fd != afd
                    && !_fd_is_our_stream(inf.adopted_src_fd)
                    && syscall(SYS_kcmp, pid, pid, KCMP_FILE, afd,
                               inf.adopted_src_fd) == 0) {
                return true;
            }
            if (syscall(SYS_kcmp, pid, pid, KCMP_FILE, afd, afd) == 0) {
                for (int fd = 3; fd < 1024; ++fd) {
                    if (fd == afd || _fd_is_our_stream(fd)) continue;
                    struct stat st;
                    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode)) continue;
                    if (syscall(SYS_kcmp, pid, pid, KCMP_FILE, afd, fd) == 0)
                        return true;
                }
                return false;
            }
        }
    }
#endif
    return true;
#else
    (void)inf;
    return true;
#endif
}

F2C_RT_INLINE bool UnitManager::_revalidate_adopted_unit(int unit,
                                                         const UnitInfo& inf) {
#ifndef _WIN32
    NativeConnectionInfo nc = _query_fortran_connection(unit);
    if (_gfortran_st_inquire) {
        if (!nc.opened) {
            _drop_adopted_unit(unit);
            return false;
        }
        const bool form_changed =
            (nc.form == "FORMATTED" && inf.is_unformatted)
            || (nc.form == "UNFORMATTED" && !inf.is_unformatted);
        const bool access_changed = !nc.access.empty()
            && strcasecmp(nc.access.c_str(), inf.access.c_str()) != 0;
        const bool name_changed = !nc.name.empty()
            ? (!inf.is_adopted_named || inf.filename != nc.name)
            : inf.is_adopted_named;
        if (form_changed || access_changed || name_changed) {
            _drop_adopted_unit(unit);
            return false;
        }
    } else if (nc.queried) {
        if (nc.name.empty()) {
            if (inf.is_adopted_named) {
                _drop_adopted_unit(unit);
                return false;
            }
        } else {
            const bool name_changed = (nc.name != inf.filename);
            const bool form_changed =
                (nc.form == "FORMATTED" && inf.is_unformatted)
                || (nc.form == "UNFORMATTED" && !inf.is_unformatted);
            const bool access_changed = !nc.access.empty()
                && strcasecmp(nc.access.c_str(), inf.access.c_str()) != 0;
            if (name_changed || form_changed || access_changed) {
                _drop_adopted_unit(unit);
                return false;
            }
        }
    }
    if (!_is_adopted_fd_alive(inf)) {
        _drop_adopted_unit(unit);
        return false;
    }
    return true;
#else
    (void)unit;
    (void)inf;
    return true;
#endif
}

F2C_RT_INLINE void UnitManager::_record_adopted_unit(int unit, FILE* fp, const std::string& name,
                                                     int64_t read_off, bool settle,
                                                     const std::string& form,
                                                     bool adopted_named,
                                                     int adopted_src_fd,
                                                     const std::string& access) {
    std::lock_guard<std::recursive_mutex> _lk(mu_);
    _mru_clear();
    _clear_fast_slot(unit);
    UnitInfo u;
    u.fp = fp; u.filename = name;
    u.set_access(access.empty() ? "SEQUENTIAL" : access); u.set_form(form); u.status = "OLD";
    u.is_open = true;
    u.is_adopted = true;
    u.is_adopted_named = adopted_named;
    u.adopted_src_fd = adopted_src_fd;
    u.read_offset = read_off;
    units_[unit] = std::move(u);
    _recompute_adopted_count_unlocked();
    if (settle) _sync_attempted_units.insert(unit);
}

F2C_RT_INLINE int UnitManager::_scan_fortran_runtime_fd(int target_unit) {
    std::lock_guard<std::recursive_mutex> _lk(mu_);
    int candidate = -1;
    for (int fd = 3; fd < 1024; ++fd) {
        struct stat fst;
        if (fstat(fd, &fst) != 0) continue;
        if (!S_ISREG(fst.st_mode)) continue;
        if (_fd_owned_by_us(fd)) continue;  // C++ UnitManager's own file
        if (target_unit != 0 && _fd_is_other_named_unit(fd, target_unit))
            continue;  // gfortran: another connected unit owns this file
        if (candidate != -1) return -1;  // ambiguous → keep unit unknown
        candidate = fd;
    }
    return candidate;
}

F2C_RT_INLINE UnitManager& UnitManager::_create() {
    // Heap-allocated on purpose: never destroyed at exit.  The
    // process-exit flush (_f2c_flush_unf_bufs_at_exit) runs after the
    // main-program static teardown would have destroyed a stack/Meyers
    // singleton, so the manager must outlive every exit hook.
    static UnitManager* mgr = new UnitManager();
    _singleton.store(mgr, std::memory_order_release);
    return *mgr;
}

#endif  // !F2C_RT_EXTERN_DECL

// Convenience global accessor
inline UnitManager& units() { return UnitManager::instance(); }

// ── C++ I/O statement preamble: flush the Fortran runtime's buffered
// data AND pull its logical position into the C++ stream ──
// Every converted WRITE/READ factory calls this before building its
// statement.  Flushing mirrors the Fortran-side visibility requirement
// (write.h factory docs); pulling realigns the C++ FILE* of a unit the
// converted C++ opened (open_unit registered a SECOND connection with
// the Fortran runtime) with the runtime's CURRENT logical position, so
// a converted statement continues where a preceding Fortran statement
// stopped — the pull direction of the dual-connection position sync
// (see UnitManager::sync_position_from_fortran).  Adopted units and
// pure-C++ programs are no-ops (registered_with_fortran is false /
// weak symbols stay NULL).
inline void f2c_sync_position_from_fortran(int unit) {
    // When a defined-I/O internal-file frame is active for this unit, it is
    // this runtime's own frame, not a connection either compiler's runtime
    // knows: flushing it there would flush an unrelated native unit -10.
    if (is_active_internal_unit(unit)) return;
#if !defined(F2C_MIXED_BUILD)
    // Pure-C++ / converted-PROGRAM session: keep the per-statement FLUSH off
    // the pure-C++ hot path (preserving perf gate 02ea79219), while still
    // flushing and syncing whenever at least one adopted or Fortran-registered
    // unit is live.
    if (!UnitManager::instance().has_fortran_connections()) return;
#endif
    f2c_flush_fortran_unit(unit);
    UnitManager::instance().sync_position_from_fortran(unit);
}

// ── Process-exit flush ──
// Fortran runtimes flush all open units when the program terminates; the
// user-space unformatted write buffer must land at exit too, or records
// written without an explicit CLOSE are silently lost (real programs END
// without CLOSE; the old per-record path flushed on every write).  A
// static destructor runs once per TU (the header is included in every
// translation unit) and is idempotent — later passes find every buffer
// already empty.
static __attribute__((destructor)) void _f2c_flush_unf_bufs_at_exit() {
    UnitManager::instance().flush_all_unf_bufs();
}

} // namespace f2c
