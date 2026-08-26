// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — COMMON Block Manager
//
// COMMON blocks are Fortran's global shared-memory mechanism.
// Multiple source files declaring the same named COMMON block
// share the same physical memory region. This manager provides:
//
//   1. declare<T>("name") — C++ owns this COMMON block
//   2. link("name", ptr)  — Fortran owns this COMMON block
//   3. get<T>("name")     — typed access to a registered block
//   4. BLOCK DATA init    — deferred initialization hooks
//
// Usage for fully-converted projects:
//   (codegen emits extern structs directly, no registry needed)
//
// Usage for mixed Fortran/C++ projects:
//   extern "C" { extern f2c_common_foobar foobar_; }
//   f2c::common_registry::link("foobar", &foobar_);
//   auto& cb = f2c::common_registry::get<f2c_common_foobar>("foobar");
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cstdint>
#include <cstddef>
#include <cstdio>
#include <cstdlib>
#include <unordered_map>
#include <string>
#include <vector>
#include <functional>

namespace f2c {

// ── Type-erased COMMON block descriptor ─────────────────────────
struct CommonBlockDescriptor {
    std::string name;          // COMMON block name ("" for blank common)
    void*       memory;        // pointer to the block's memory
    size_t      size;          // total size in bytes
    bool        owned_by_cpp;  // true = C++ allocated, false = Fortran linked
    bool        is_saved;      // SAVE semantics (COMMON blocks are always SAVEd;
                              //  this is a semantic marker, not a mechanism:
                              //  the block's persistence comes from the
                              //  registry singleton owning the memory, not
                              //  from any path that reads this flag)

    // Optional initializer (for BLOCK DATA)
    std::function<void()> blockdata_init;
    bool blockdata_done = false;
};

// ── Registry singleton ─────────────────────────────────────────

class CommonRegistry {
public:
    static CommonRegistry& instance() {
        static CommonRegistry reg;
        return reg;
    }

    // ── declare: C++ allocates and owns this COMMON block ──
    // Returns pointer to the zero-initialized block.
    template<typename T>
    T* declare(const std::string& name) {
        if (blocks_.count(name)) {
            auto& existing = blocks_[name];
            if (existing.owned_by_cpp) {
                return static_cast<T*>(existing.memory);
            }
            // Conflict: already linked to Fortran symbol
            fprintf(stderr, "[f2c] COMMON /%s/: already linked to Fortran, "
                    "cannot declare C++ ownership\n", name.c_str());
            return nullptr;
        }

        CommonBlockDescriptor desc;
        desc.name = name;
        desc.size = sizeof(T);
        desc.owned_by_cpp = true;
        desc.is_saved = true;  // COMMON blocks are always SAVEd

        // Allocate and zero-initialize
        T* ptr = new T{};
        desc.memory = static_cast<void*>(ptr);

        blocks_[name] = desc;
        return ptr;
    }

    // ── link: Fortran owns this COMMON block, C++ just references it ──
    // ptr should point to the Fortran COMMON symbol (e.g. &foobar_).
    template<typename T>
    bool link(const std::string& name, T* ptr) {
        if (blocks_.count(name)) {
            auto& existing = blocks_[name];
            if (!existing.owned_by_cpp) {
                // Already linked — update pointer (may be re-link)
                existing.memory = static_cast<void*>(ptr);
                existing.size = sizeof(T);
                return true;
            }
            // Conflict: already declared C++ ownership
            fprintf(stderr, "[f2c] COMMON /%s/: already owned by C++, "
                    "cannot link Fortran symbol\n", name.c_str());
            return false;
        }

        CommonBlockDescriptor desc;
        desc.name = name;
        desc.memory = static_cast<void*>(ptr);
        desc.size = sizeof(T);
        desc.owned_by_cpp = false;
        desc.is_saved = true;

        blocks_[name] = desc;
        return true;
    }

    // ── get: typed access to a registered COMMON block ──
    template<typename T>
    T& get(const std::string& name) {
        auto it = blocks_.find(name);
        if (it == blocks_.end()) {
            fprintf(stderr, "[f2c] COMMON /%s/: not registered. "
                    "Call declare<T>() or link() first.\n", name.c_str());
            std::abort();
        }
        return *static_cast<T*>(it->second.memory);
    }

    // ── has: check if a COMMON block is registered ──
    bool has(const std::string& name) const {
        return blocks_.count(name) > 0;
    }

    // ── get_raw: untyped access (for codegen when type is unknown) ──
    void* get_raw(const std::string& name) {
        auto it = blocks_.find(name);
        if (it == blocks_.end()) return nullptr;
        return it->second.memory;
    }

    size_t get_size(const std::string& name) const {
        auto it = blocks_.find(name);
        if (it == blocks_.end()) return 0;
        return it->second.size;
    }

    // ── register_blockdata: deferred BLOCK DATA initialization ──
    void register_blockdata(const std::string& common_name,
                            std::function<void()> init_fn) {
        if (blocks_.count(common_name)) {
            blocks_[common_name].blockdata_init = std::move(init_fn);
        } else {
            // Store for later when the block is registered
            pending_blockdata_[common_name].push_back(std::move(init_fn));
        }
    }

    // ── init_all_blockdata: run all pending BLOCK DATA initializers ──
    // Called once at the start of main().
    void init_all_blockdata() {
        // First, apply any pending initializers to now-registered blocks
        for (auto& [name, inits] : pending_blockdata_) {
            if (blocks_.count(name) && !blocks_[name].blockdata_done) {
                for (auto& init : inits) {
                    init();
                }
                blocks_[name].blockdata_done = true;
            }
        }

        // Then run in-place initializers
        for (auto& [name, desc] : blocks_) {
            if (desc.blockdata_init && !desc.blockdata_done) {
                desc.blockdata_init();
                desc.blockdata_done = true;
            }
        }
    }

    // ── iterate: visit all registered COMMON blocks ──
    template<typename Fn>
    void for_each(Fn&& fn) const {
        for (const auto& [name, desc] : blocks_) {
            fn(name, desc);
        }
    }

    // ── dump: debug print all COMMON blocks ──
    void dump() const {
        fprintf(stderr, "[f2c] Registered COMMON blocks (%zu):\n", blocks_.size());
        for (const auto& [name, desc] : blocks_) {
            fprintf(stderr, "  /%s/  size=%zu  %s  save=%s\n",
                    name.empty() ? "(blank)" : name.c_str(),
                    desc.size,
                    desc.owned_by_cpp ? "C++" : "Fortran",
                    desc.is_saved ? "yes" : "no");
        }
    }

private:
    CommonRegistry() = default;
    std::unordered_map<std::string, CommonBlockDescriptor> blocks_;
    std::unordered_map<std::string, std::vector<std::function<void()>>> pending_blockdata_;
};

// ── Convenience free functions ─────────────────────────────────

inline CommonRegistry& common_registry() {
    return CommonRegistry::instance();
}

// Shortcuts for common patterns
template<typename T>
T& f2c_common_get(const std::string& name) {
    return CommonRegistry::instance().get<T>(name);
}

template<typename T>
T* f2c_common_declare(const std::string& name) {
    return CommonRegistry::instance().declare<T>(name);
}

template<typename T>
bool f2c_common_link(const std::string& name, T* ptr) {
    return CommonRegistry::instance().link<T>(name, ptr);
}

// ── Raw COMMON block buffer wrapper (byte-level offset access) ──
//
// Wraps an extern "C" char array (the Fortran ABI symbol) and provides
// typed offset-based access.  The symbol (e.g. com_, myblock_) is a global
// extern "C" char[N] that matches Fortran's COMMON block memory layout.
//
// Usage in generated code:
//   extern "C" char com_[8];       // COMMON /com/ (8 bytes)
//   f2c::common_block _com_block_(com_, sizeof(com_));
//   f2c_integer& num = _com_block_.at<f2c_integer>(0);
//
struct common_block {
    char* data;
    size_t size;

    common_block() : data(nullptr), size(0) {}
    common_block(char* d, size_t s) : data(d), size(s) {}

    // Typed access at byte offset (read/write via reference)
    template<typename T>
    T& at(size_t byte_offset) {
        return *reinterpret_cast<T*>(data + byte_offset);
    }

    template<typename T>
    const T& at(size_t byte_offset) const {
        return *reinterpret_cast<const T*>(data + byte_offset);
    }
};

} // namespace f2c
