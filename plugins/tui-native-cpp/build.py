#!/usr/bin/env python3
# Copyright 2026 tobi-hq Contributors
# SPDX-License-Identifier: Apache-2.0
"""Cross-platform zero-dependency builder for plugins/tui-native-cpp.

Detects available C++20 toolchains:
- Windows: MSVC cl.exe (via active env, vcvars64.bat under VS 18/2026/2022, or vswhere)
  with static CRT (/MT) preferred, falling back to MinGW g++ (-static) or clang++
- macOS / Linux: g++ preferred, falling back to clang++
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC_DIR = ROOT / "src"
SOURCES = [
    SRC_DIR / name
    for name in (
        "main.cpp",
        "server_discovery.cpp",
        "rpc_client.cpp",
        "inline_app.cpp",
        "fullscreen_app.cpp",
        "fullscreen_commands.cpp",
        "fullscreen_mouse.cpp",
        "fullscreen_ops.cpp",
        "fullscreen_render.cpp",
    )
]
BUILD_DIR = ROOT / "build"
BIN_DIR = ROOT / "bin"
TARGET = BIN_DIR / ("tobi-tui-native.exe" if sys.platform == "win32" else "tobi-tui-native")

KNOWN_MINGW_GXX = [
    Path(r"D:\Program Files\RedPanda-Cpp\mingw64\bin\g++.exe"),
    Path(r"C:\msys64\mingw64\bin\g++.exe"),
    Path(r"C:\mingw64\bin\g++.exe"),
]

KNOWN_VCVARS64 = [
    Path(
        r"C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
    ),
    Path(r"C:\Program Files\Microsoft Visual Studio\18\Community\VC\Auxiliary\Build\vcvars64.bat"),
    Path(
        r"C:\Program Files\Microsoft Visual Studio\18\Professional\VC\Auxiliary\Build\vcvars64.bat"
    ),
    Path(r"C:\Program Files\Microsoft Visual Studio\18\Enterprise\VC\Auxiliary\Build\vcvars64.bat"),
    Path(
        r"C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
    ),
    Path(
        r"C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"
    ),
    Path(
        r"C:\Program Files\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvars64.bat"
    ),
    Path(
        r"C:\Program Files\Microsoft Visual Studio\2022\Enterprise\VC\Auxiliary\Build\vcvars64.bat"
    ),
]


def _find_gxx() -> str | None:
    env_cxx = os.environ.get("CXX", "").strip()
    if env_cxx and "g++" in Path(env_cxx).name.lower():
        found = shutil.which(env_cxx) or (env_cxx if Path(env_cxx).is_file() else None)
        if found:
            return found
    on_path = shutil.which("g++")
    if on_path:
        return on_path
    if sys.platform == "win32":
        for cand in KNOWN_MINGW_GXX:
            if cand.is_file():
                return str(cand)
    return None


def _find_clangxx() -> str | None:
    env_cxx = os.environ.get("CXX", "").strip()
    if env_cxx and "clang" in Path(env_cxx).name.lower():
        found = shutil.which(env_cxx) or (env_cxx if Path(env_cxx).is_file() else None)
        if found:
            return found
    return shutil.which("clang++")


def _find_vcvars64() -> Path | None:
    for cand in KNOWN_VCVARS64:
        if cand.is_file():
            return cand
    vswhere = Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe")
    if vswhere.is_file():
        res = subprocess.run(
            [
                str(vswhere),
                "-latest",
                "-products",
                "*",
                "-requires",
                "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                "-property",
                "installationPath",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            install_root = Path(res.stdout.strip().splitlines()[0])
            vcvars = install_root / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
            if vcvars.is_file():
                return vcvars
    return None


def _latest_header_mtime() -> float:
    headers = list(SRC_DIR.glob("*.hpp"))
    if not headers:
        return 0.0
    return max(p.stat().st_mtime for p in headers)


def _needs_rebuild(src: Path, obj: Path, latest_hdr: float, clean: bool) -> bool:
    if clean or not obj.is_file():
        return True
    obj_mtime = obj.stat().st_mtime
    return obj_mtime < max(src.stat().st_mtime, latest_hdr)


def _build_incremental_cxx(
    compiler: str, kind: str, link_flags: list[str], clean: bool = False
) -> int:
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    obj_dir = BUILD_DIR / f"obj-{kind}"
    if clean and obj_dir.exists():
        shutil.rmtree(obj_dir, ignore_errors=True)
    obj_dir.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    comp_dir = str(Path(compiler).resolve().parent)
    env["PATH"] = comp_dir + os.pathsep + env.get("PATH", "")

    latest_hdr = _latest_header_mtime()
    objs: list[Path] = []
    rebuilt = 0
    for src in SOURCES:
        obj = obj_dir / f"{src.stem}.o"
        objs.append(obj)
        if _needs_rebuild(src, obj, latest_hdr, clean):
            cmd = [
                compiler,
                "-c",
                "-std=c++20",
                "-O2",
                "-Wall",
                "-Wextra",
                f"-I{SRC_DIR}",
                str(src),
                "-o",
                str(obj),
            ]
            print(f"[build] [{kind}] compiling {src.name}")
            res = subprocess.run(cmd, cwd=str(ROOT), env=env, check=False)
            if res.returncode != 0:
                return res.returncode
            rebuilt += 1

    if rebuilt > 0 or not TARGET.is_file():
        link_cmd = [compiler, *(str(o) for o in objs), "-o", str(TARGET), *link_flags]
        print(f"[build] linking with {kind} ({compiler}) -> {TARGET}")
        res = subprocess.run(link_cmd, cwd=str(ROOT), env=env, check=False)
        return res.returncode

    print(f"[build] [{kind}] all objects up to date -> {TARGET}")
    return 0


def _build_with_gxx(compiler: str, clean: bool = False) -> int:
    link_flags = (
        ["-static", "-static-libgcc", "-static-libstdc++", "-pthread", "-lws2_32", "-s"]
        if sys.platform == "win32"
        else ["-pthread"]
    )
    return _build_incremental_cxx(compiler, "gxx", link_flags, clean=clean)


def _build_with_clangxx(compiler: str, clean: bool = False) -> int:
    link_flags = (
        ["-static", "-pthread", "-luser32", "-lws2_32"] if sys.platform == "win32" else ["-pthread"]
    )
    return _build_incremental_cxx(compiler, "clangxx", link_flags, clean=clean)


def _build_with_msvc(clean: bool = False) -> int:
    if sys.platform != "win32":
        print("[build] MSVC is only supported on Windows", file=sys.stderr)
        return 1
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    obj_dir = BUILD_DIR / "obj-msvc"
    if clean and obj_dir.exists():
        shutil.rmtree(obj_dir, ignore_errors=True)
    obj_dir.mkdir(parents=True, exist_ok=True)
    obj_dir_arg = obj_dir.as_posix().rstrip("/") + "/"

    cl_on_path = shutil.which("cl.exe")
    if cl_on_path:
        cmd = [
            cl_on_path,
            "/nologo",
            "/MP",
            "/std:c++20",
            "/O2",
            "/EHsc",
            "/MT",
            "/utf-8",
            "/W4",
            f"/I{SRC_DIR}",
            f"/Fo{obj_dir_arg}",
            f"/Fe{TARGET}",
            *(str(s) for s in SOURCES),
            "user32.lib",
            "ws2_32.lib",
        ]
        print(f"[build] compiling with active MSVC ({cl_on_path}) -> {TARGET}")
        res = subprocess.run(cmd, cwd=str(ROOT), check=False)
        return res.returncode

    vcvars = _find_vcvars64()
    if vcvars is None:
        print("[build] MSVC vcvars64.bat not found", file=sys.stderr)
        return 1

    src_args = " ".join(f'"{s}"' for s in SOURCES)
    raw_cmd = (
        f'cmd.exe /d /s /c ""{vcvars}" >nul && '
        f"cl.exe /nologo /MP /std:c++20 /O2 /EHsc /MT /utf-8 /W4 "
        f'/I"{SRC_DIR}" /Fo"{obj_dir_arg}" /Fe"{TARGET}" {src_args} user32.lib ws2_32.lib"'
    )
    print(f"[build] compiling with MSVC ({vcvars}) -> {TARGET}")
    res = subprocess.run(raw_cmd, cwd=str(ROOT), check=False)
    return res.returncode


def _ensure_medium_integrity(target: Path) -> None:
    """Prevent Windows MIC demotion to Low Integrity inside sandboxed repos."""
    if sys.platform != "win32" or not target.is_file():
        return
    subprocess.run(
        ["icacls", str(target), "/setintegritylevel", "Medium"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Tobi Native C++20 TUI")
    parser.add_argument(
        "--compiler",
        choices=["auto", "g++", "msvc", "clang++"],
        default="auto",
        help="Preferred compiler backend (default: auto)",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Remove cached object files before compiling",
    )
    args = parser.parse_args(argv)

    if args.clean and BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR, ignore_errors=True)

    if args.compiler == "g++":
        gxx = _find_gxx()
        if not gxx:
            print("[build] g++ not found", file=sys.stderr)
            return 1
        rc = _build_with_gxx(gxx, clean=args.clean)
    elif args.compiler == "msvc":
        rc = _build_with_msvc(clean=args.clean)
    elif args.compiler == "clang++":
        cxx = _find_clangxx()
        if not cxx:
            print("[build] clang++ not found", file=sys.stderr)
            return 1
        rc = _build_with_clangxx(cxx, clean=args.clean)
    elif sys.platform == "win32":
        if shutil.which("cl.exe") or _find_vcvars64():
            rc = _build_with_msvc(clean=args.clean)
        elif gxx := _find_gxx():
            rc = _build_with_gxx(gxx, clean=args.clean)
        elif clangxx := _find_clangxx():
            rc = _build_with_clangxx(clangxx, clean=args.clean)
        else:
            print(
                "[build] No supported C++20 compiler found (checked MSVC, g++, clang++)",
                file=sys.stderr,
            )
            return 1
    else:
        gxx = _find_gxx()
        if gxx:
            rc = _build_with_gxx(gxx, clean=args.clean)
        else:
            clangxx = _find_clangxx()
            if clangxx:
                rc = _build_with_clangxx(clangxx, clean=args.clean)
            else:
                print(
                    "[build] No supported C++20 compiler found (checked g++, clang++)",
                    file=sys.stderr,
                )
                return 1

    if rc == 0 and TARGET.is_file():
        _ensure_medium_integrity(TARGET)
        size_kb = TARGET.stat().st_size / 1024.0
        print(f"[build] success: {TARGET} ({size_kb:.1f} KiB)")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
