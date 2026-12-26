#!/usr/bin/env python3
"""Builds the ANGLE machopo links, for the machine this runs on.

    python machopo/build.py           # all of it
    python machopo/build.py --fetch   # only what it is built from and with

It leaves `machopo/out/mangle-<target>.tar.gz`, what a release holds for one
platform, and the same unpacked next to it:

    lib/            everything in one static library, `mangle`
    bindings.rs     bindgen's bindings of `machopo/bindings.h`
    link.txt        the system's libraries it needs, one a line
    BUILD.txt       what it was built from and with
    LICENSES.txt    of everything that is in it

ANGLE is built by its own build files, with the versions of GN, ninja, clang
and its dependencies that its `DEPS` names, but not with `gclient` and
depot_tools, which fetch far more. It has one backend: Vulkan on Linux, Metal
on macOS, Direct3D 11 on Windows.

It brings a libc++, abseil and zlib of its own, and so does the V8 that machopo
links too. So every name the library defines gets a prefix, but the functions
of EGL and OpenGL ES, and the script stops if one was left without. Then
`smoke.rs` is linked with what was packed, and draws.

It needs Python 3.10, git, rustc and the bindgen CLI, with a libclang for it;
on macOS also Xcode and its Metal toolchain, on Windows Visual Studio and the
Windows SDK.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
WORK = HERE / "work"
OUT = HERE / "out"
TOOLS = WORK / "tools"
WINDOWS = sys.platform == "win32"
MACOS = sys.platform == "darwin"
LINUX = sys.platform == "linux"
EXE = ".exe" if WINDOWS else ""

# The submodules that ANGLE's build files name for what is built here.
SUBMODULES = [
    "build",
    "buildtools",
    "testing",
    "third_party/abseil-cpp",
    "third_party/astc-encoder/src",
    "third_party/libc++/src",
    "third_party/libc++abi/src",
    "third_party/llvm-libc/src",
    "third_party/rust",
    "third_party/zlib",
    "tools/clang",
]
if LINUX:
    SUBMODULES += [
        "third_party/spirv-headers/src",
        "third_party/spirv-tools/src",
        "third_party/vulkan-headers/src",
        "third_party/vulkan-loader/src",
        "third_party/vulkan_memory_allocator",
    ]

# GN's arguments (`gn args --list` has them all).
ARGS: dict[str, bool | int | str] = {
    "is_debug": False,
    "is_official_build": True,
    "is_component_build": False,
    "symbol_level": 0,
    # Profiles that only Google has; and objects that any linker reads.
    "chrome_pgo_phase": 0,
    "use_thin_lto": False,
    "is_cfi": False,
    "clang_use_chrome_plugins": False,
    "treat_warnings_as_errors": False,
    "use_siso": False,
    "use_remoteexec": False,
    "enable_rust": False,
    "angle_build_tests": False,
    "angle_has_frame_capture": False,
    "angle_enable_cl": False,
    "angle_enable_gl": False,
    "angle_enable_null": False,
    "angle_enable_perfetto": False,
    "angle_enable_wgpu": False,
    "angle_enable_vulkan": LINUX,
    # Asking Vulkan what GPU there is, which the other backends don't.
    "angle_build_vulkan_system_info": LINUX,
    "angle_enable_metal": MACOS,
    "angle_enable_d3d11": WINDOWS,
}
if LINUX:
    ARGS |= {
        # Debian's, that Chromium is built with: what is linked with this runs
        # on any system with a glibc as old as its, whatever built it.
        "use_sysroot": True,
        # The system's loader, wherever it is, and not one next to the program.
        "angle_use_custom_libvulkan": False,
        "angle_enable_swiftshader": False,
        "angle_enable_vulkan_validation_layers": False,
        "angle_enable_vulkan_api_dump_layer": False,
        # No window is drawn to by ANGLE, only what another device shares.
        "angle_use_wayland": False,
        "angle_use_x11": False,
        "angle_use_vulkan_display": False,
        "use_glib": False,
        "use_libpci": False,
    }
if MACOS:
    ARGS |= {"use_system_xcode": True}
if WINDOWS:
    ARGS |= {"compute_build_timestamp": "//machopo/timestamp.py"}

# Where GN starts from instead of ANGLE's own build file, and the Python that
# its scripts run in instead of one that `gclient` gets.
GN_STARTS = ["--root-target=//machopo", "--root-pattern=//machopo:*", f"--script-executable={sys.executable}"]

# Set in front of every name that the library defines, but the functions bound.
PREFIX = "mangle_"
# These neither: what the compiler tells Windows' linker names them in words, and
# those aren't renamed. V8 may have them as well: they are made for the linker to
# take any one of, and a name that isn't can't be added here.
TOLD_TO_LINKER = {"?__empty_global_delete@@YAXPEAX_K@Z", "_Avx2WmemEnabledWeakValue"} if WINDOWS else set()
BINDGEN = "0.73.2"


class Failure(Exception):
    """What stops the build, said without a traceback."""


def run(command: list[str | Path], *, cwd: Path = ROOT, env: dict[str, str] | None = None, log: Path | None = None) -> str:
    """Runs `command` and gives what it printed; what it printed last, and a
    `Failure`, if it fails. With `log`, all of it is kept there."""
    done = subprocess.run(
        [str(part) for part in command], cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace"
    )
    if log:
        log.write_text(done.stdout, encoding="utf-8", newline="\n")
    if done.returncode != 0:
        tail = "\n".join(done.stdout.splitlines()[-40:])
        raise Failure(f"{tail}\n{Path(command[0]).name} failed ({done.returncode})" + (f"; all of it is in {log}" if log else ""))
    return done.stdout


def rust_target() -> str:
    machine = {"AMD64": "x86_64", "arm64": "aarch64"}.get(platform.machine(), platform.machine())
    system = "pc-windows-msvc" if WINDOWS else "apple-darwin" if MACOS else "unknown-linux-gnu"
    target = f"{machine}-{system}"
    if target not in {"x86_64-pc-windows-msvc", "aarch64-apple-darwin", "x86_64-unknown-linux-gnu"}:
        raise Failure(f"{target} isn't built")
    return target


def read_deps() -> dict:
    """What `DEPS`, which is Python, comes to."""
    scope: dict = {"Str": str}
    scope["Var"] = lambda name: str(scope["vars"][name])
    exec(compile((ROOT / "DEPS").read_text(encoding="utf-8"), "DEPS", "exec"), scope)
    return scope


def fetch_tool(deps: dict, path: str, program: str) -> Path:
    """`program` of the package that `DEPS` has at `path`, from Chromium's
    package server, as `gclient` gets it."""
    package = deps["deps"][path]["packages"][0]
    machine = "arm64" if platform.machine() in {"arm64", "aarch64"} else "amd64"
    system = "windows" if WINDOWS else "mac" if MACOS else "linux"
    name = package["package"].replace("${{arch}}", machine).replace("${{platform}}", f"{system}-{machine}")
    folder = TOOLS / f"{program}-{re.sub(r'[^0-9A-Za-z.]+', '-', package['version'])}"
    file = folder / f"{program}{EXE}"
    if not file.exists():
        url = f"https://chrome-infra-packages.appspot.com/dl/{name}/+/{package['version']}"
        with urllib.request.urlopen(url) as reply:
            packed = zipfile.ZipFile(io.BytesIO(reply.read()))
        folder.mkdir(parents=True, exist_ok=True)
        file.write_bytes(packed.read(f"{program}{EXE}"))
        file.chmod(0o755)
    return file


def fetch() -> tuple[Path, Path, Path]:
    """Gets the submodules and the tools; gives GN, ninja and clang's folder."""
    run(["git", "submodule", "update", "--init", "--depth", "1", "--jobs", "8", *SUBMODULES])
    deps = read_deps()
    host = "win" if WINDOWS else "mac" if MACOS else "linux64"
    llvm = ROOT / "third_party/llvm-build/Release+Asserts"
    with ThreadPoolExecutor() as pool:
        gn = pool.submit(fetch_tool, deps, f"buildtools/{host}", "gn")
        ninja = pool.submit(fetch_tool, deps, "third_party/ninja", "ninja")
        sysroot = pool.submit(run, [sys.executable, "build/linux/sysroot_scripts/install-sysroot.py", "--arch=amd64"]) if LINUX else None
        # clang first: it empties the folder that `llvm-nm` goes in too.
        for package in ["clang", "objdump"]:
            run([sys.executable, "tools/clang/scripts/update.py", "--package", package])
        if sysroot:
            sysroot.result()

    # What `gclient`'s hooks write, and the build files read.
    known = deps["vars"]
    lines = []
    for name in deps["gclient_gn_args"]:
        value = known[name]
        lines.append(f"{name} = {str(value).lower() if isinstance(value, bool) else f'"{value}"'}\n")
    (ROOT / deps["gclient_gn_args_file"]).write_text("".join(lines), newline="\n")
    (ROOT / "build/util/LASTCHANGE").write_text("LASTCHANGE=0\n", newline="\n")
    (ROOT / "build/util/LASTCHANGE.committime").write_text(run(["git", "log", "-1", "--format=%ct"]), newline="\n")
    return gn.result(), ninja.result(), llvm / "bin"


def build(gn: Path, ninja: Path, folder: Path) -> Path:
    """Builds the library in `folder`, and gives its file."""
    folder.mkdir(parents=True, exist_ok=True)
    text = {True: "true", False: "false"}
    args = [f"{name} = {text[value] if isinstance(value, bool) else value if isinstance(value, int) else f'"{value}"'}\n" for name, value in ARGS.items()]
    (folder / "args.gn").write_text("".join(args), newline="\n")
    printed = run([gn, "gen", folder, *GN_STARTS], log=WORK / "gn.log")
    if "has no effect" in printed:
        raise Failure(f"{printed}\nan argument isn't one of GN's any more")
    run([ninja, "-C", folder, "machopo:mangle"], log=WORK / "ninja.log")
    return folder / "obj/machopo" / library_file()


def library_file() -> str:
    return "mangle.lib" if WINDOWS else "libmangle.a"


def defined(nm: Path, library: Path) -> set[str]:
    """The names that `library` has for others to link, as they are written:
    on macOS with the underscore that C's have."""
    printed = subprocess.run([nm, "--defined-only", "--extern-only", "--format=just-symbols", library], capture_output=True, encoding="utf-8")
    if printed.returncode != 0:
        raise Failure(printed.stderr)
    return {line for line in printed.stdout.splitlines() if line and not line.endswith(":")}


def bind(functions: set[str], out: Path) -> None:
    """The bindings, of every constant, and of the `functions` that
    `bindings.h` declares: OpenGL ES 1's, which WebGL has none of, it doesn't."""
    bindgen = shutil.which("bindgen")
    version = run([bindgen, "--version"]).split()[-1] if bindgen else "not on the PATH"
    if version != BINDGEN:
        raise Failure(f"bindgen is {version}: `cargo install bindgen-cli --version {BINDGEN} --locked`")
    run(
        [
            bindgen,
            HERE / "bindings.h",
            # In one, or Windows finds the command too long.
            *("--allowlist-function", "|".join(sorted(functions))),
            *("--allowlist-var", "(EGL|GL)_.*"),
            "--no-layout-tests",
            "--use-core",
            # The oldest Rust with the 2024 edition.
            "--rust-target=1.85",
            "--rust-edition=2024",
            "--formatter=prettyplease",
            "--output",
            out,
            "--",
            f"-I{ROOT / 'include'}",
            f"--target={rust_target()}",
            # They are in the library, and not in a DLL.
            "-DKHRONOS_STATIC=1",
        ]
    )


def in_c(name: str) -> str:
    """`name` as C writes it: Mach-O has an underscore in front."""
    return name.removeprefix("_") if MACOS else name


def prefixed(name: str) -> str:
    # The underscore stays in front, or no C could name it.
    return f"_{PREFIX}{name[1:]}" if MACOS and name.startswith("_") else f"{PREFIX}{name}"


def rename(tools: Path, built: Path, library: Path, bindings: Path) -> None:
    """Writes `built` as `library`, with the prefix on every name but those of
    the functions that `bindings` then has: what is built of EGL and OpenGL ES."""
    nm = tools / f"llvm-nm{EXE}"
    names = defined(nm, built)
    told = re.findall(rb'/(?:include|export|alternatename):"?([!#-~]+)', built.read_bytes(), re.I) if WINDOWS else []
    unknown = {name for said in told for name in re.split("[=,]", said.decode("ascii"))} & names - TOLD_TO_LINKER
    if unknown:
        raise Failure(f"the linker is told of these by name, and so would find them no more: {sorted(unknown)}")
    objcopy = tools / f"llvm-objcopy{EXE}"
    if not objcopy.exists():
        # Chromium has none for Windows; Rust has it under another name.
        objcopy = Path(run(["rustc", "--print", "target-libdir"]).strip()).parent / f"bin/rust-objcopy{EXE}"
    bind({in_c(name) for name in names if re.fullmatch(r"(egl|gl)[A-Z]\w*", in_c(name))}, bindings)
    bound = set(re.findall(r"pub fn (\w+)", bindings.read_text(encoding="utf-8")))
    # Objective-C's classes are looked for by these names, which the linker knows.
    kept = {name for name in names if in_c(name) in bound or name in TOLD_TO_LINKER or (MACOS and name.startswith("_OBJC_"))}
    table = WORK / "rename.txt"
    table.write_text("".join(f"{name} {prefixed(name)}\n" for name in sorted(names - kept)), encoding="utf-8", newline="\n")
    run([objcopy, f"--redefine-syms={table}", built, library])
    left = {name for name in defined(nm, library) if PREFIX not in name and in_c(name) not in bound and "OBJC" not in name}
    left -= TOLD_TO_LINKER
    if left:
        raise Failure(f"names that weren't given the prefix: {sorted(left)[:20]}")


def sources(ninja: Path, folder: Path, built: Path) -> set[Path]:
    """The files of the checkout that `built` was compiled from: the headers,
    as some of what it is made of is nothing else, and any source has some."""
    asked = run([ninja, "-C", folder, "-t", "query", built.relative_to(folder).as_posix()])
    # What it only waits for isn't in it.
    objects = {line.strip() for line in asked.splitlines() if line.strip().endswith((".o", ".obj")) and "|" not in line}
    names: set[str] = set()
    taken = False
    for line in run([ninja, "-C", folder, "-t", "deps"]).splitlines():
        if line.startswith(" "):
            if taken:
                names.add(line.strip())
        elif line:
            name = line.split(": #deps")[0]
            taken = name in objects
            objects.discard(name)
    if objects:
        raise Failure(f"ninja doesn't know what these were made from: {sorted(objects)[:5]}")
    found = {Path(os.path.normpath(folder / name)) for name in names}
    return {path for path in found if path.is_relative_to(ROOT) and not path.is_relative_to(WORK)}


def licenses(files: set[Path]) -> str:
    """The licenses of `files`: for each, that of the nearest folder with one."""
    # The compiler's and the system's own headers, and what only builds.
    outside = [ROOT / name for name in ("build", "third_party/llvm-build", "tools", "testing", "buildtools")]
    found: dict[Path, str] = {}
    for folder in {file.parent for file in files}:
        if any(folder.is_relative_to(path) for path in outside):
            continue
        for place in [folder, *folder.parents]:
            if texts := [path for path in sorted(place.glob("*")) if re.fullmatch(r"(LICENSE|COPYING)(\.\w+)?", path.name)]:
                found[place] = "\n".join(path.read_text(encoding="utf-8", errors="replace").strip() for path in texts)
                break
            if place.parent.name == "third_party" or place == ROOT:
                raise Failure(f"{folder} has no license that this finds")
    parts = []
    for place, text in sorted(found.items()):
        name = "ANGLE" if place == ROOT else place.relative_to(ROOT).as_posix()
        parts.append(f"{'=' * 78}\n{name}\n{'=' * 78}\n\n{text}\n")
    return "\n".join(parts)


def system_libraries(gn: Path, folder: Path) -> list[str]:
    """What the library needs of the system's, by name, from what the build
    files say."""
    printed = run([gn, "desc", folder, "//machopo:mangle", "--format=json", *GN_STARTS])
    said = json.loads(printed[printed.index("{") :])["//machopo:mangle"]
    # The compiler's own functions, which Rust has too.
    libraries = {name.removesuffix(".lib") for name in said.get("libs", []) if "clang_rt" not in name}
    flags = said.get("ldflags", [])
    frameworks = {name for flag, name in zip(flags, flags[1:]) if flag in {"-framework", "-weak_framework"}}
    frameworks |= {name.removesuffix(".framework") for what in ("frameworks", "weak_frameworks") for name in said.get(what, [])}
    return sorted(libraries, key=str.lower) + [f"framework={name}" for name in sorted(frameworks)]


def pack(gn: Path, ninja: Path, tools: Path, folder: Path, built: Path) -> Path:
    """The release's folder and its archive, of what was built in `folder`."""
    name = f"mangle-{rust_target()}"
    out = OUT / name
    if out.exists():
        shutil.rmtree(out)
    (out / "lib").mkdir(parents=True)
    rename(tools, built, out / "lib" / library_file(), out / "bindings.rs")
    (out / "link.txt").write_text("".join(f"{lib}\n" for lib in system_libraries(gn, folder)), newline="\n")
    (out / "LICENSES.txt").write_text(licenses(sources(ninja, folder, built)), encoding="utf-8", newline="\n")
    changed = run(["git", "status", "--porcelain", "--ignore-submodules=none"]).strip()
    facts = {
        "source": "https://github.com/machopo/mangle",
        "commit": run(["git", "rev-parse", "HEAD"]).strip() + (" and changes not committed" if changed else ""),
        "target": rust_target(),
        "compiler": run([tools / ("clang-cl.exe" if WINDOWS else "clang"), "--version"]).splitlines()[0].strip(),
        "gn": gn.parent.name,
        "bindgen": BINDGEN,
        "arguments": (folder / "args.gn").read_text().replace("\n", ", ").removesuffix(", "),
    }
    (out / "BUILD.txt").write_text("".join(f"{key}: {value}\n" for key, value in facts.items()), newline="\n")
    archive = OUT / f"{name}.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for path in sorted(out.rglob("*")):
            if path.is_file():
                tar.add(path, path.relative_to(out).as_posix())
    return archive


def smoke(archive: Path) -> str:
    """Links `smoke.rs` with what `archive` holds, and runs it."""
    unpacked = WORK / "smoke"
    if unpacked.exists():
        shutil.rmtree(unpacked)
    with tarfile.open(archive) as tar:
        tar.extractall(unpacked, filter="data") if hasattr(tarfile, "data_filter") else tar.extractall(unpacked)
    program = unpacked / f"smoke{EXE}"
    libraries = ["static=mangle", *(unpacked / "link.txt").read_text().split()]
    # As machopo links it: with LLVM's linker, and of the C runtimes Rust's.
    libraries += ["-Clinker=rust-lld", "-Clink-arg=/NODEFAULTLIB:libcmt.lib"] if WINDOWS else []
    link = [part if part.startswith("-") else f"-l{part}" for part in libraries]
    env = os.environ | {"MANGLE_BINDINGS": str(unpacked / "bindings.rs")}
    run(["rustc", "--edition=2024", "-O", HERE / "smoke.rs", "-o", program, "-L", f"native={unpacked / 'lib'}", *link], env=env)
    return run([program])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fetch", action="store_true", help="only get what it is built from and with")
    args = parser.parse_args()
    target = rust_target()
    WORK.mkdir(exist_ok=True)
    # Visual Studio as it is installed, and not the one that only Google has.
    os.environ["DEPOT_TOOLS_WIN_TOOLCHAIN"] = "0"
    print(f"{target}: fetch", flush=True)
    gn, ninja, tools = fetch()
    if args.fetch:
        return
    print("build", flush=True)
    folder = WORK / "build"
    built = build(gn, ninja, folder)
    print("pack", flush=True)
    archive = pack(gn, ninja, tools, folder, built)
    print(f"{archive.name}: {archive.stat().st_size:,} bytes", flush=True)
    print(smoke(archive), end="")


if __name__ == "__main__":
    try:
        main()
    except Failure as failure:
        sys.exit(f"{failure}")
