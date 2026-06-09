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
#include <unordered_map>
#include <string>

namespace f2c {

struct UnitInfo {
    FILE* fp = nullptr;
    std::string filename;
    std::string access;      // SEQUENTIAL / DIRECT
    std::string form;        // FORMATTED / UNFORMATTED
    std::string status;      // OLD / NEW / SCRATCH / UNKNOWN
    std::string blank;       // NULL / ZERO
    std::string position;    // ASIS / REWIND / APPEND
    int recl = 0;            // record length for DIRECT access
    bool is_open = false;
    bool is_internal = false;
    char* internal_buf = nullptr;
    int internal_len = 0;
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
                   const char* blank = nullptr,
                   const char* position = nullptr,
                   int recl = 0) {
        if (units_.count(unit) && units_[unit].is_open) {
            close_unit(unit);
        }

        UnitInfo info;
        info.filename = filename;
        info.access = access;
        info.form = form;
        info.status = status;
        if (blank) info.blank = blank;
        if (position) info.position = position;
        info.recl = recl;

        // Determine fopen mode
        const char* mode = "w";
        if (strcmp(status, "OLD") == 0) mode = "r+";
        else if (strcmp(status, "NEW") == 0) mode = "w";
        else if (strcmp(status, "SCRATCH") == 0) mode = "w+";
        else if (strcmp(status, "REPLACE") == 0) mode = "w";
        else if (strcmp(status, "UNKNOWN") == 0) {
            // UNKNOWN: try r+ (no truncate) first, fall back to w (create new)
            FILE* test_fp = fopen(filename, "r");
            if (test_fp) { fclose(test_fp); mode = "r+"; }
            else { mode = "w"; }
        }

        if (strcmp(form, "UNFORMATTED") == 0) {
            // Append 'b' for binary
            std::string bmode = std::string(mode) + "b";
            info.fp = fopen(filename, bmode.c_str());
        } else {
            info.fp = fopen(filename, mode);
        }

        if (!info.fp) {
            return false;  // OPEN failed
        }

        // Handle POSITION
        if (position) {
            if (strcmp(position, "APPEND") == 0) {
                fseek(info.fp, 0, SEEK_END);
            } else if (strcmp(position, "REWIND") == 0) {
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

        if (del_status && strcmp(del_status, "DELETE") == 0) {
            remove(it->second.filename.c_str());
        }
    }

    // ── Get FILE* ──
    FILE* get_fp(int unit) {
        auto it = units_.find(unit);
        if (it != units_.end() && it->second.is_open) {
            return it->second.fp;
        }
        return nullptr;
    }

    // ── REWIND ──
    void rewind_unit(int unit) {
        FILE* fp = get_fp(unit);
        if (fp) rewind(fp);
    }

    // ── BACKSPACE ──
    void backspace_unit(int unit) {
        FILE* fp = get_fp(unit);
        if (fp) fseek(fp, -1L, SEEK_CUR);
    }

    // ── ENDFILE ──
    void endfile_unit(int unit) {
        FILE* fp = get_fp(unit);
        if (fp) {
            fclose(fp);
            // Reopen for writing (truncate)
            auto it = units_.find(unit);
            if (it != units_.end()) {
                fp = fopen(it->second.filename.c_str(), "w");
                it->second.fp = fp;
            }
        }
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

private:
    UnitManager() { init_defaults(); }
    std::unordered_map<int, UnitInfo> units_;
};

// Convenience global accessor
inline UnitManager& units() { return UnitManager::instance(); }

} // namespace f2c
