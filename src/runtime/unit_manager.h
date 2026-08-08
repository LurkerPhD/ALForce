// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — Unit Manager (file unit registry)
//
// Fortran uses integer unit numbers (6=stdout, 5=stdin, etc.)
// to refer to files. This singleton manages the mapping.
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cctype>
#include <cerrno>
#include <cstdint>
#include <cstddef>
#include <unordered_map>
#include <string>
#ifdef _WIN32
#include <io.h>
#else
#include <unistd.h>
#include <sys/stat.h>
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
#define F2C_IOPARM_INQUIRE_HAS_NAME   (1 << 22)

extern "C" void _gfortran_st_inquire(F2cGfcStParameterInquire*) __attribute__((weak));

static_assert(sizeof(F2cGfcStParameterCommon) == 48,
              "gfortran st_parameter_common layout mismatch");
static_assert(offsetof(F2cGfcStParameterInquire, opened) == 56,
              "gfortran inquire.opened offset mismatch");
static_assert(offsetof(F2cGfcStParameterInquire, name) == 232,
              "gfortran inquire.name offset mismatch");

struct UnitInfo {
    FILE* fp = nullptr;
    std::string filename;
    std::string access;      // SEQUENTIAL / DIRECT
    std::string form;        // FORMATTED / UNFORMATTED
    std::string status;      // OLD / NEW / SCRATCH / UNKNOWN
    std::string blank;       // NULL / ZERO
    std::string position;    // ASIS / REWIND / APPEND
    int recl = 0;            // record length for DIRECT access
    int nextrec = 0;         // next record number for DIRECT access
    bool is_open = false;
    bool is_internal = false;
    char* internal_buf = nullptr;
    int internal_len = 0;
    std::string action;  // READ / WRITE / READWRITE
    std::string delim;   // NONE / APOSTROPHE / QUOTE
    std::string pad;     // YES / NO
    long unformatted_rec_end = -1;  // ftell() after last unformatted write/read; -1 = unknown
};

class UnitManager {
public:
    static UnitManager& instance() {
        static UnitManager mgr;
        return mgr;
    }

    // ── Default units (always available) ──
    void init_defaults() {
        // Unit 5 = stdin (Fortran default)
        units_[5] = UnitInfo{stdin, "stdin", "SEQUENTIAL", "FORMATTED", "OLD"};
        units_[5].is_open = true;
        // Unit 6 = stdout (Fortran default)
        units_[6] = UnitInfo{stdout, "stdout", "SEQUENTIAL", "FORMATTED", "OLD"};
        units_[6].is_open = true;
        // Unit 0 = stderr (common extension)
        units_[0] = UnitInfo{stderr, "stderr", "SEQUENTIAL", "FORMATTED", "OLD"};
        units_[0].is_open = true;
    }

    // ── OPEN ──
    bool open_unit(int unit, const char* filename,
                   const char* access = "SEQUENTIAL",
                   const char* form = "FORMATTED",
                   const char* status = "UNKNOWN",
                   const char* action = nullptr,
                   const char* blank = nullptr,
                   const char* position = nullptr,
                   int recl = 0,
                   const char* delim = nullptr,
                   const char* pad = nullptr) {
        if (units_.count(unit) && units_[unit].is_open) {
            close_unit(unit);
        }

        UnitInfo info;
        // Fortran default filename when none specified: fort.<unit>
        if (!filename || !*filename) {
            info.filename = std::string("fort.") + std::to_string(unit);
            filename = info.filename.c_str();
        } else {
            info.filename = filename;
        }
        info.access = access;
        info.form = form;
        info.status = status;
        if (blank) info.blank = blank;
        if (position) info.position = position;
        info.recl = recl;
        if (action) info.action = action;
        if (delim) info.delim = delim;
        if (pad) info.pad = pad;

        // Determine fopen mode based on action first, then fallback to status
        const char* mode = "w";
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
            mode = "w";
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
                    units_[unit] = info;
                    return false;
                }
            }
            mode = "w+";
        } else if (strcasecmp(status, "SCRATCH") == 0) {
            // SCRATCH: auto-generated temp file name if none provided
            if (!filename || !*filename) {
                static int _scratch_counter = 0;
                _scratch_counter++;
                info.filename = std::string("/tmp/f2c_scratch_") + std::to_string(getpid()) + "_" + std::to_string(_scratch_counter);
                filename = info.filename.c_str();
            }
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

        if (strcmp(form, "UNFORMATTED") == 0) {
            // Append 'b' for binary if not already present
            std::string fmode = mode;
            if (fmode.find('b') == std::string::npos)
                fmode += "b";
            info.fp = fopen(filename, fmode.c_str());
        } else {
            info.fp = fopen(filename, mode);
        }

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
        units_[unit] = info;
        return true;
    }

    // ── CLOSE ──
    void close_unit(int unit, const char* del_status = nullptr) {
        auto it = units_.find(unit);
        if (it == units_.end()) return;

        if (it->second.fp && it->second.fp != stdin
            && it->second.fp != stdout && it->second.fp != stderr) {
            fclose(it->second.fp);
        }
        it->second.is_open = false;
        it->second.fp = nullptr;

        // SCRATCH files: auto-delete on close
        std::string status_upper = it->second.status;
        for (auto& c : status_upper) c = toupper((unsigned char)c);
        if (status_upper == "SCRATCH" ||
            (del_status && strcasecmp(del_status, "DELETE") == 0)) {
            if (!it->second.filename.empty() && ::access(it->second.filename.c_str(), F_OK) == 0)
                remove(it->second.filename.c_str());
        }
    }

    // ── Get FILE* ──
    FILE* get_fp(int unit) {
        auto it = units_.find(unit);
        if (it != units_.end() && it->second.is_open) {
            // Special handling: Fortran may have redirected standard units
            // via OPEN(UNIT=N, FILE=...). Check periodically.
            if (unit == 5 && it->second.fp == stdin) {
                _sync_fortran_stdin();
                // Re-check after sync
                it = units_.find(unit);
                if (it != units_.end() && it->second.is_open)
                    return it->second.fp;
            }
            if (unit == 6 && it->second.fp == stdout) {
                _sync_fortran_stdout();
                // Re-check after sync
                it = units_.find(unit);
                if (it != units_.end() && it->second.is_open)
                    return it->second.fp;
            }
            return it->second.fp;
        }
        return nullptr;
    }

    // ── Sync unit 5 with the Fortran runtime ──
    // NASTRAN mixed build: the Fortran main opens unit 5 on the .inp
    // file, converted subroutines execute READ(5,...).  The C++ side
    // pre-wires unit 5 to stdin; when the gfortran runtime has
    // redirected it to a real file, adopt that file so C++ READ(5)
    // reads the same data the Fortran main opened.
    void _sync_fortran_stdin() {
        if (!_gfortran_st_inquire) return;  // not linked with gfortran
        char name_buf[512];
        memset(name_buf, ' ', sizeof(name_buf));
        int32_t opened = 0;
        F2cGfcStParameterInquire iq;
        memset(&iq, 0, sizeof(iq));
        iq.common.flags = F2C_IOPARM_INQUIRE_HAS_OPENED | F2C_IOPARM_INQUIRE_HAS_NAME;
        iq.common.unit = 5;
        iq.opened = &opened;
        iq.name = name_buf;
        iq.name_len = sizeof(name_buf);
        _gfortran_st_inquire(&iq);
        if (!opened) return;
        // Trim Fortran blank padding.
        size_t len = iq.name_len;
        while (len > 0 && name_buf[len - 1] == ' ') --len;
        std::string nm(name_buf, len);
        // Preconnected unit 5 still points at stdin → nothing to adopt.
        if (nm.empty() || nm == "stdin" || nm == "stdout" || nm == "stderr") return;
        // Verify the file is openable before adopting it — open_unit()
        // closes the current connection first, so a failed fopen would
        // leave unit 5 disconnected.  Keep stdin as the fallback.
        FILE* test_fp = fopen(nm.c_str(), "r");
        if (!test_fp) return;
        fclose(test_fp);
        // Fortran redirected unit 5 to a real file → adopt it.
        open_unit(5, nm.c_str(), "SEQUENTIAL", "FORMATTED", "UNKNOWN");
    }

    // ── Sync C stdout with Fortran's unit 6 ──
    // NASTRAN does OPEN(UNIT=6, FILE='basename.out'), redirecting
    // Fortran writes. C++ stdout still points to the pipe.
    // This function finds the Fortran-opened file and creates a
    // new FILE* for it that the C++ unit manager can use.
    void _sync_fortran_stdout() {
        #ifndef _WIN32
        // After Fortran OPEN(6, FILE='xxx.out'), the Fortran runtime
        // opens fd 6 for the output file (standard unit-to-fd mapping).
        // Check fd 6 first — it's the most specific match.
        struct stat st6;
        if (fstat(6, &st6) == 0 && S_ISREG(st6.st_mode)) {
            // Use the existing fd directly to avoid FILE* duplication
            // conflicts with the gfortran runtime's stdio buffer.
            FILE* fp = fdopen(6, "a");
            if (fp) {
                // Disable buffering to avoid conflicts with Fortran's
                // separate stdio buffer on the same file descriptor.
                setbuf(fp, NULL);
                units_[6] = UnitInfo{fp, "fortran_unit_6",
                                     "SEQUENTIAL", "FORMATTED", "OLD"};
                units_[6].is_open = true;
                return;
            }
        }
        #endif
    }

    // ── REWIND ──
    // Fortran REWIND: position to beginning of file.
    // Returns true on success, false on error.
    bool rewind_unit(int unit) {
        FILE* fp = get_fp(unit);
        if (!fp) return false;
        clearerr(fp);
        rewind(fp);
        return true;
    }

    // ── BACKSPACE ──
    // Fortran BACKSPACE: move back by one record.
    // For formatted sequential files, records are separated by newlines.
    // We scan backwards from current position-1 to find the last newline
    // (trailing the just-read record), then continue backwards to find
    // the preceding newline that starts the record boundary.
    // Finally position just after that preceding newline.
    // Returns true on success, false on error.
    bool backspace_unit(int unit) {
        FILE* fp = get_fp(unit);
        if (!fp) return false;
        clearerr(fp);
        long pos = ftell(fp);
        if (pos <= 0) return true;  // At BOF is not an error
        // Step 1: scan backwards from pos-1 to find the trailing newline
        // of the current record (if any)
        long first_nl = -1;
        long i;
        for (i = pos - 1; i >= 0; i--) {
            fseek(fp, i, SEEK_SET);
            int c = fgetc(fp);
            if (c == '\n') { first_nl = i; break; }
            if (ferror(fp)) { clearerr(fp); return false; }
        }
        // Step 2: continue scanning backwards from first_nl-1 to find
        // the preceding newline (start of this record's boundary)
        long second_nl = -1;
        for (i = first_nl - 1; i >= 0; i--) {
            fseek(fp, i, SEEK_SET);
            int c = fgetc(fp);
            if (c == '\n') { second_nl = i; break; }
            if (ferror(fp)) { clearerr(fp); return false; }
        }
        // Position just after the preceding newline (or at beginning)
        fseek(fp, second_nl + 1, SEEK_SET);
        clearerr(fp);  // prevent ferror from triggering on err= branches
        return true;
    }

    // ── ENDFILE ──
    // Fortran ENDFILE writes an endfile record at the current position
    // and positions the file after it.  Data before the endfile record
    // is preserved; data after is discarded (truncation).
    // After ENDFILE, a REWIND or BACKSPACE must precede any READ.
    void endfile_unit(int unit) {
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
    }

    // ── Get UnitInfo reference ──
    UnitInfo& get_info(int unit) {
        static UnitInfo empty;
        auto it = units_.find(unit);
        if (it != units_.end()) return it->second;
        return empty;
    }

    // ── Is unit connected? ──
    bool is_connected(int unit) {
        auto it = units_.find(unit);
        return it != units_.end() && it->second.is_open;
    }

    // ── Can write to unit? ──
    bool can_write(int unit) {
        auto it = units_.find(unit);
        if (it == units_.end() || !it->second.is_open) return false;
        std::string& act = it->second.action;
        if (act.empty()) return true;  // no action set → assume writable
        std::string a;
        for (char c : act) a += (c >= 'a' && c <= 'z') ? c - 32 : c;
        return a != "READ";
    }

    // ── Access all units (for INQUIRE by filename) ──
    const std::unordered_map<int, UnitInfo>& all_units() const { return units_; }

private:
    UnitManager() { init_defaults(); }
    std::unordered_map<int, UnitInfo> units_;
};

// Convenience global accessor
inline UnitManager& units() { return UnitManager::instance(); }

} // namespace f2c
