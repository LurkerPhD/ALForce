"""Default build system: mixed Fortran/C++ Makefile generation.

Projects that set ``"build_system": "makefile"`` use this builder.
Projects with custom build systems provide their own commands.
"""

from __future__ import annotations
from pathlib import Path

from conveyor.project import ProjectConfig, Submodule


# ── PCH rules (shared by all Makefiles) ──

def _pch_rules(build_dir: Path, cxxflags: str, default_goal: str) -> str:
    """Return Makefile snippet for precompiled header."""
    runtime_dir = _find_runtime_dir()
    return f"""# ── Precompiled header (Eigen/Dense is large) ──
.DEFAULT_GOAL := {default_goal}
PCH = $(BUILD_DIR)/runtime/common.h.gch

$(BUILD_DIR)/runtime/common.h: {runtime_dir}/runtime/common.h
\t@mkdir -p $(@D)
\tcp $< $@

$(PCH): $(BUILD_DIR)/runtime/common.h
\t$(CXX) $(CXXFLAGS) -x c++-header -c {runtime_dir}/runtime/common.h -o $@

"""


# ── Root Makefile (libfcom.so) ──

def root_makefile(config: ProjectConfig, build_dir: Path) -> str:
    """Makefile for the root shared library (COMMON blocks)."""
    bd = build_dir.resolve()
    bin_dir = bd / "bin"
    pch = _pch_rules(bd, config.cxx_flags, "all")
    return f"""# Root Makefile — COMMON block shared library
DELETE = rm -f
CXX = {config.cxx_compiler}
CXXFLAGS += {config.cxx_flags} -I$(RUNTIME_DIR) -I$(RUNTIME_DIR)/runtime -I$(BUILD_DIR) -fPIC
RUNTIME_DIR = {_find_runtime_dir()}
BUILD_DIR = {bd}
BIN_DIR = {bin_dir}

{pch}.SUFFIXES:
.PHONY: all clean

all: $(BIN_DIR)/libfcom.so

common_blocks.o: common_blocks.cpp $(PCH)
\t$(CXX) $(CXXFLAGS) -c -o $@ $<

$(BIN_DIR)/libfcom.so: common_blocks.o | $(BIN_DIR)
\t$(CXX) -shared -o $@ $<

$(BIN_DIR):
\t@mkdir -p $(BIN_DIR)

clean:
\t-$(DELETE) common_blocks.o
\t-$(DELETE) $(BIN_DIR)/libfcom.so
"""


# ── Library Makefile (e.g. libnastran.a) ──

def library_makefile(config: ProjectConfig, sub: str, build_sub_dir: Path,
                     bare_stems: set[str], converted: set[str]) -> str:
    """Makefile for a submodule that produces a static library."""
    fc = config.fortran_compiler
    cxx = config.cxx_compiler
    bd = build_sub_dir.parent.resolve()

    all_stems = sorted(bare_stems)
    f_objs = [f"{s}.o" for s in all_stems if s not in converted]
    cpp_objs = [f"{s}.o" for s in all_stems if s in converted]
    all_objs = f_objs + cpp_objs

    # Fortran rules
    rules_f = "\n".join(
        f"{s}.o: {s}.f\n\t$(FC) $(FFLAGS) -c -o $@ $<"
        for s in all_stems if s not in converted
    ) if f_objs else "# (no Fortran sources)"

    # C++ rules
    rules_cpp = "\n".join(
        f"{s}.o: {s}.cpp $(PCH)\n\t$(CXX) $(CXXFLAGS) -c -o $@ $<"
        for s in all_stems if s in converted
    ) if cpp_objs else "# (no C++ sources)"

    pch = _pch_rules(bd, config.cxx_flags, "default")

    submod = config.submodule(sub)
    target = submod.target or f"lib{sub}.a"

    return f"""# {sub} Library Makefile — mixed Fortran / C++
DELETE = rm -f
FC = {fc}
CXX = {cxx}
FFLAGS += {config.fortran_flags}
CXXFLAGS += {config.cxx_flags} -I$(RUNTIME_DIR) -I$(RUNTIME_DIR)/runtime -I$(BUILD_DIR) -I$(BUILD_DIR)/f2c_temp -lstdc++
AR = ar
MOD = cr
RUNTIME_DIR = {_find_runtime_dir()}
BUILD_DIR = {bd}

ALL_OBJS = {' '.join(all_objs)}

{pch}default: {target}
all: {target}

{target}: $(ALL_OBJS)
\t$(AR) $(MOD) -o $@ $(ALL_OBJS)

{rules_f}

{rules_cpp}

.PHONY: clean distclean
distclean: clean
\t-$(DELETE) {target}
clean:
\t-$(DELETE) *.o
"""


# ── Objects Makefile (e.g. BD objects) ──

def objects_makefile(config: ProjectConfig, sub: str, build_sub_dir: Path,
                     bare_stems: set[str], converted: set[str]) -> str:
    """Makefile for a submodule that just compiles objects (no linking)."""
    fc = config.fortran_compiler
    cxx = config.cxx_compiler
    bd = build_sub_dir.parent.resolve()

    all_stems = sorted(bare_stems)

    rules_f = "\n".join(
        f"{s}.o: {s}.f\n\t$(FC) $(FFLAGS) -c -o $@ $<"
        for s in all_stems if s not in converted
    ) if any(s not in converted for s in all_stems) else "# (no Fortran sources)"

    rules_cpp = "\n".join(
        f"{s}.o: {s}.cpp $(PCH)\n\t$(CXX) $(CXXFLAGS) -c -o $@ $<"
        for s in all_stems if s in converted
    ) if any(s in converted for s in all_stems) else "# (no C++ sources)"

    pch = _pch_rules(bd, config.cxx_flags, "default")

    all_objs = " ".join(f"{s}.o" for s in sorted(all_stems))

    return f"""# {sub} Archive Makefile — mixed Fortran / C++
DELETE = rm -f
FC = {fc}
CXX = {cxx}
FFLAGS += {config.fortran_flags}
CXXFLAGS += {config.cxx_flags} -I$(RUNTIME_DIR) -I$(RUNTIME_DIR)/runtime -I$(BUILD_DIR) -I$(BUILD_DIR)/f2c_temp
RUNTIME_DIR = {_find_runtime_dir()}
BUILD_DIR = {bd}

ALL_OBJS = {all_objs}

{pch}default: all
all: $(ALL_OBJS)

{rules_f}

{rules_cpp}

.PHONY: clean distclean
clean:
\t-$(DELETE) *.o
"""


# ── Executable Makefile (e.g. MDS) ──

def executable_makefile(config: ProjectConfig, sub: str, build_sub_dir: Path,
                        deps: dict[str, list[str]], bare_stems: set[str],
                        converted: set[str]) -> str:
    """Makefile for a submodule that produces executables."""
    fc = config.fortran_compiler
    cxx = config.cxx_compiler
    bd = build_sub_dir.parent.resolve()
    submod = config.submodule(sub)

    all_stems = sorted(bare_stems)

    # Fortran rules
    rules_f = "\n".join(
        f"{s}.o: {s}.f\n\t$(FC) $(FFLAGS) -c -o $@ $<"
        for s in all_stems if s not in converted
    ) if any(s not in converted for s in all_stems) else "# (no Fortran sources)"

    # C++ rules
    rules_cpp = "\n".join(
        f"{s}.o: {s}.cpp $(PCH)\n\t$(CXX) $(CXXFLAGS) -c -o $@ $<"
        for s in all_stems if s in converted
    ) if any(s in converted for s in all_stems) else "# (no C++ sources)"

    has_cxx = bool(converted)
    ldflags = "-lstdc++" if has_cxx else ""
    fcom = "-L$(BUILD_DIR)/bin -lfcom -Wl,-rpath,$(BUILD_DIR)/bin"

    pch = _pch_rules(bd, config.cxx_flags, "default")

    # Main executable target
    target = submod.target or "main"
    main_src = submod.main_program or f"{target}.f90"

    # Collect explicit object lists + dependency objects
    obj_list = " ".join(submod.objects + submod.extra_sources)

    # Gather dependency objects from other submodules
    dep_objs = ""
    for dep_sub, dep_names in deps.items():
        for d in dep_names:
            dep_objs += f" ../{dep_sub}/{d}"

    # Gather library archives from library-type submodules
    lib_archives = ""
    for lib_sub, lib_mod in config.submodules.items():
        if lib_mod.type == "library" and lib_sub != sub:
            lib_target = lib_mod.target or f"lib{lib_sub}.a"
            lib_archives += f" $(BUILD_DIR)/{lib_sub}/{lib_target}"

    return f"""# {sub} Executables Makefile — mixed Fortran / C++
DELETE = rm -f
FC = {fc}
CXX = {cxx}
FFLAGS += {config.fortran_flags}
CXXFLAGS += {config.cxx_flags} -I$(RUNTIME_DIR) -I$(RUNTIME_DIR)/runtime -I$(BUILD_DIR) -I$(BUILD_DIR)/f2c_temp
RUNTIME_DIR = {_find_runtime_dir()}
BUILD_DIR = {bd}
LDFLAGS = {ldflags}
FCOMLIB = {fcom}
LIBS = {lib_archives}

{pch}default: {target}
all: {target}

{target}: {main_src} {obj_list}{dep_objs}
\t$(FC) $(FFLAGS) -o $@ $< {obj_list}{dep_objs} $(LIBS) $(FCOMLIB) $(LDFLAGS)

{rules_f}

{rules_cpp}

.PHONY: clean distclean
distclean: clean
\t-$(DELETE) {target}
clean:
\t-$(DELETE) *.o
"""


# ── Makefile regeneration ──

def regenerate_all(config: ProjectConfig, build_dir: Path,
                   converted: set[str]) -> None:
    """Write Makefiles for root + all submodules with current converted set."""
    bare_stems = {Path(s.split("/")[-1]).stem for s in converted}
    bd = build_dir.resolve()

    for sub in config.submodules:
        (bd / sub).mkdir(parents=True, exist_ok=True)

    # Root Makefile
    (bd / "Makefile").write_text(root_makefile(config, bd))

    # Submodule Makefiles
    for sub, submod in config.submodules.items():
        sub_bare = {
            p.stem for p in (bd / sub).glob("*.f")
        } if (bd / sub).exists() else bare_stems
        content = ""
        if submod.type == "library":
            content = library_makefile(config, sub, bd / sub, sub_bare, bare_stems)
        elif submod.type == "objects":
            content = objects_makefile(config, sub, bd / sub, sub_bare, bare_stems)
        elif submod.type == "executables":
            deps = {}
            for dname, _dmod in config.submodules.items():
                if dname != sub and _dmod.objects:
                    deps[dname] = _dmod.objects
            content = executable_makefile(config, sub, bd / sub, deps,
                                          sub_bare, bare_stems)
        if content:
            (bd / sub / "Makefile").write_text(content)


def _find_runtime_dir() -> str:
    """Locate src/ directory (contains runtime/)."""
    return str(Path(__file__).resolve().parent.parent / "src")
