# mangle: ANGLE, as machopo links it

This is a fork of [ANGLE](https://angleproject.org), not a project of its own:
the name says whose fork it is, and everything outside `machopo/` is ANGLE's.
This repository isn't Google's and isn't endorsed by it.

| | |
| --- | --- |
| Upstream | https://github.com/google/angle (the project's mirror; remote `upstream`, fetch only) |
| Fork | https://github.com/machopo/mangle (remote `origin`) |
| Branch | `machopo`, from upstream's `chromium/8195` (`afee95e898`), of Chrome 160 |
| License | ANGLE's (`LICENSE`), and so is what `machopo/` adds; `LICENSES.txt` in a release has those of everything in it |
| Used by | [machopo](https://github.com/machopo/machopo), a browser, which links the static library of this fork's releases |

## Why a fork

machopo draws WebGL with ANGLE. The fork is where that is built ahead of time,
so that building machopo takes neither GN nor Chromium's clang, and where a fix
can go that upstream hasn't released. ANGLE itself releases nothing: whoever
uses it builds it.

## Local modifications

None to ANGLE's own files. What the fork adds:

| File | What it is |
| --- | --- |
| `machopo/build.py` | Fetches, builds, renames, packs and checks one platform; GN's arguments are in it |
| `machopo/BUILD.gn` | The one library, for GN |
| `machopo/timestamp.py` | The build's time, for GN on Windows |
| `machopo/bindings.h` | The headers `bindgen` reads |
| `machopo/smoke.rs` | Draws with what was packed, and compares |
| `.github/workflows/machopo-release.yml` | Builds every platform, and makes a release of a tag |

## What is in a release

One static library, with ANGLE's EGL and OpenGL ES in it and all that they
need but the system's libraries, which `link.txt` lists. One backend for each
platform: Vulkan on Linux, Metal on macOS, Direct3D 11 on Windows.

ANGLE brings a libc++, abseil and zlib of its own, and V8, which machopo links
too, brings its own of all three, in other versions. So every name that the
library defines begins with `mangle_`, but for EGL's and OpenGL ES 3.2's
functions, those of their extensions, and Objective-C's classes. LLVM's
`objcopy` renames them after the build, in the library's own references too. The
sources aren't changed for it, and the build stops if a name was left without.
On Windows the compiler also tells the linker of names in words, which aren't
renamed: those are left, too (`TOLD_TO_LINKER` in `build.py`).

On macOS the lowest layer of C++ (`__cxa_*`, the exceptions' types) isn't in the
library: Chromium uses the system's there.

## Building

```
python machopo/build.py
```

It gets what it is built from (some of ANGLE's submodules) and with (GN, ninja
and clang, in the versions that ANGLE's `DEPS` names), 1.5 GB with what it builds, and
says what else is missing. On every platform: Python 3.10, git, Rust, and the version of
`bindgen-cli` it names, with a `libclang`. Then:

- **Windows**: Visual Studio with the C++ tools, and the Windows SDK of
  `SDK_VERSION` in `build/vs_toolchain.py`. The clone must keep its line
  endings: `git clone -c core.autocrlf=false -c core.longpaths=true`.
- **macOS** (Apple silicon): Xcode 26 and its Metal toolchain
  (`xcodebuild -downloadComponent MetalToolchain`).
- **Linux**: a Vulkan driver, to draw with at the end.

`machopo/out/mangle-<target>/` is then what machopo can be pointed at instead
of a release.

## Releases

Pushing a tag `machopo-v<Chromium's branch>-<n>` builds the three and makes a
release of them, if all are built and draw right:

| File | Built on | With |
| --- | --- | --- |
| `mangle-x86_64-pc-windows-msvc.tar.gz` | `windows-2025` | the C runtime as a static library, as Chromium does; machopo links Rust's instead |
| `mangle-aarch64-apple-darwin.tar.gz` | `macos-26` | Xcode 26.6 |
| `mangle-x86_64-unknown-linux-gnu.tar.gz` | `ubuntu-24.04` | Chromium's Debian sysroot, so for any glibc since its |

machopo names the SHA-256 of each, so a release isn't changed once it is out;
the workflow won't replace one. To release:

1. Commit to `machopo` and push it. Running the workflow by hand
   (`machopo-release`, "Run workflow") builds without releasing.
2. `git tag machopo-v8195-<n+1> && git push origin machopo-v8195-<n+1>`.
3. When it is done, move machopo to the tag and its new hashes.

GitHub cancels a job that no runner took in 15 minutes, which macOS' often are:
"Re-run failed jobs" keeps the others' builds.

## Updating ANGLE

The fork follows the branch of Chrome's Extended Stable, which gets fixes picked
from `main` for as long as that Chrome is supported, and takes them once a
month; one that is being exploited isn't waited with. Which branch that is:
`angle_branch` of the milestone at https://chromiumdash.appspot.com/branches.

1. `git fetch upstream chromium/8195`, then
   `git rebase --onto FETCH_HEAD <the commit in the table above> machopo`,
   after a tag of the old tip if no release has one. To the next branch: the
   same, with its name.
2. `python machopo/build.py`. If GN stops at a file that isn't there, a
   submodule is missing from `SUBMODULES`.
3. Update the branch and the commit in the table above, and release.

What was fixed: `git log <old>..<new>`; what was picked begins with `[M160]`.
