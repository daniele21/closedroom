#!/usr/bin/env python3
"""Stage a fresh, private arm64 FFmpeg Mach-O closure.

FFmpeg runs as an independent process. Keep its dynamic libraries out of
PyInstaller's flattened dependency collection so Python extension modules
cannot replace an FFmpeg library (and vice versa). No cached dylib is a
valid input: every build follows the current executable's actual load commands.
"""
from __future__ import annotations

import argparse
import collections
import dataclasses
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

LIB_DIRECTORY = "closedroom_ffmpeg"
SYSTEM_PREFIXES = ("/usr/lib/", "/System/Library/")
LOAD_COMMANDS = {
    "LC_LOAD_DYLIB",
    "LC_LOAD_WEAK_DYLIB",
    "LC_REEXPORT_DYLIB",
    "LC_LOAD_UPWARD_DYLIB",
    "LC_LAZY_LOAD_DYLIB",
}


class BundleError(RuntimeError):
    """The build cannot prove a complete, unambiguous dependency closure."""


@dataclasses.dataclass(frozen=True)
class MachO:
    dependencies: tuple[str, ...]
    rpaths: tuple[str, ...] = ()
    install_id: str | None = None


@dataclasses.dataclass(frozen=True)
class Dependency:
    source: Path
    info: MachO
    # Original load command -> system path or canonical private library.
    targets: dict[str, Path]


def _run(*args: str) -> str:
    try:
        return subprocess.run(
            args, check=True, capture_output=True, text=True, timeout=60
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        stderr = getattr(exc, "stderr", None) or str(exc)
        raise BundleError(f"{args[0]} failed: {stderr.strip()}") from exc


def parse_macho_load_commands(output: str) -> MachO:
    """Parse LC_* fields explicitly; LC_ID_DYLIB is not a dependency edge."""
    dependencies: list[str] = []
    rpaths: list[str] = []
    install_id = None
    blocks = re.split(r"^Load command \d+\s*$", output, flags=re.MULTILINE)
    for block in blocks[1:]:
        command = re.search(r"^\s*cmd\s+(LC_\w+)\s*$", block, re.MULTILINE)
        if not command:
            continue
        name = command.group(1)
        if name not in LOAD_COMMANDS | {"LC_ID_DYLIB", "LC_RPATH"}:
            continue
        field = "path" if name == "LC_RPATH" else "name"
        value = re.search(
            rf"^\s*{field}\s+(.+?)\s+\(offset\s+\d+\)\s*$",
            block,
            re.MULTILINE,
        )
        if not value:
            raise BundleError(f"unreadable {name} load command")
        target = value.group(1)
        if name == "LC_RPATH":
            rpaths.append(target)
        elif name == "LC_ID_DYLIB":
            if install_id is not None:
                raise BundleError("multiple LC_ID_DYLIB load commands")
            install_id = target
        else:
            dependencies.append(target)
    if len(blocks) == 1:
        raise BundleError("no Mach-O load commands")
    return MachO(tuple(dependencies), tuple(rpaths), install_id)


def read_macho(path: Path) -> MachO:
    return parse_macho_load_commands(_run("otool", "-arch", "arm64", "-l", str(path)))


def is_system(path: str | Path) -> bool:
    # Apple's shared-cache libraries need not exist as files on disk.
    return str(path).startswith(SYSTEM_PREFIXES)


def expand_path(reference: str, loader: Path, executable: Path) -> Path:
    for marker, directory in (
        ("@loader_path", loader.parent),
        ("@executable_path", executable.parent),
    ):
        if reference == marker:
            return directory
        if reference.startswith(marker + "/"):
            return directory / reference[len(marker) + 1 :]
    if reference.startswith("/"):
        return Path(reference)
    raise BundleError(f"unsupported dependency path {reference!r} in {loader}")


def resolve_target(
    reference: str, loader: Path, executable: Path, rpaths: tuple[Path, ...]
) -> Path:
    if reference.startswith("@rpath/"):
        candidates = [
            directory / reference[len("@rpath/") :] for directory in rpaths
        ]
    else:
        candidates = [expand_path(reference, loader, executable)]
    matches: set[Path] = set()
    for candidate in candidates:
        # Normalize lexical ".." even for system-library paths in dyld's cache.
        candidate = Path(os.path.normpath(candidate))
        if is_system(candidate):
            matches.add(candidate)
        else:
            candidate = candidate.resolve()
            if is_system(candidate) or candidate.is_file():
                matches.add(candidate)
    if not matches:
        raise BundleError(f"missing dependency {reference!r} in {loader}")
    if len(matches) != 1:
        raise BundleError(f"ambiguous dependency {reference!r} in {loader}: {sorted(matches)}")
    return matches.pop()


def plan_closure(
    source: Path, inspect: Callable[[Path], MachO] = read_macho
) -> list[Dependency]:
    """Resolve the actual dependency graph, including inherited LC_RPATHs."""
    source = source.resolve(strict=True)
    if not source.is_file():
        raise BundleError(f"FFmpeg is not a regular file: {source}")
    queue = collections.deque([(source, ())])
    infos: dict[Path, MachO] = {}
    closure: dict[Path, Dependency] = {}
    visited: set[tuple[Path, tuple[Path, ...]]] = set()
    names: dict[str, Path] = {}
    while queue:
        path, inherited = queue.popleft()
        if path not in infos:
            infos[path] = inspect(path)
        info = infos[path]
        rpaths = tuple(sorted(set(inherited) | {
            expand_path(value, path, source).resolve() for value in info.rpaths
        }))
        identity = (path, rpaths)
        if identity in visited:
            continue
        visited.add(identity)
        targets = {
            reference: resolve_target(reference, path, source, rpaths)
            for reference in info.dependencies
        }
        previous = closure.get(path)
        if previous is not None and previous.targets != targets:
            raise BundleError(f"dependency resolution changes across loader chains: {path}")
        closure[path] = Dependency(path, info, targets)

        if path != source:
            # Bundle destinations live on commonly case-insensitive APFS.
            key = path.name.casefold()
            other = names.setdefault(key, path)
            if other != path:
                raise BundleError(f"conflicting library basename: {other} vs {path}")
            if info.install_id is None:
                raise BundleError(f"private library has no LC_ID_DYLIB: {path}")
        elif info.install_id is not None:
            raise BundleError(f"FFmpeg is a library, not an executable: {path}")

        for target in targets.values():
            if not is_system(target):
                queue.append((target, rpaths))
    return [closure[source], *(
        closure[path] for path in sorted(closure) if path != source
    )]


def private_reference(source: Path, executable: Path, target: Path) -> str:
    if is_system(target):
        return str(target)
    if target == executable:
        raise BundleError("FFmpeg dependency graph refers to executable as a library")
    prefix = f"{LIB_DIRECTORY}/" if source == executable else ""
    return f"@loader_path/{prefix}{target.name}"


def copy_arm64(source: Path, destination: Path) -> None:
    architectures = _run("lipo", "-archs", str(source)).split()
    if "arm64" not in architectures:
        raise BundleError(f"missing arm64 Mach-O slice: {source}")
    if architectures == ["arm64"]:
        shutil.copy2(source, destination)
    else:
        _run("lipo", "-thin", "arm64", str(source), "-output", str(destination))
    # install_name_tool must be able to modify this copy, never the source.
    destination.chmod(0o755)


def rewrite_dependency(dependency: Dependency, executable: Path, destination: Path) -> None:
    args = ["install_name_tool"]
    for original, target in dependency.targets.items():
        replacement = private_reference(dependency.source, executable, target)
        if original != replacement:
            args.extend(["-change", original, replacement])
    if dependency.info.install_id is not None:
        args.extend(["-id", f"@loader_path/{dependency.source.name}"])
    # No host-dependent runpath search may survive in the standalone closure.
    for rpath in dict.fromkeys(dependency.info.rpaths):
        args.extend(["-delete_rpath", rpath])
    if len(args) > 1:
        _run(*args, str(destination))


def verify_layout(
    directory: Path, inspect: Callable[[Path], MachO] = read_macho
) -> None:
    """Reject missing, mutable-path, or foreign dependency edges after rewriting."""
    executable = directory / "ffmpeg"
    libraries = directory / LIB_DIRECTORY
    if (
        not executable.is_file() or executable.is_symlink()
        or not libraries.is_dir() or libraries.is_symlink()
    ):
        raise BundleError("missing private FFmpeg layout")
    root = directory.resolve(strict=True)
    candidates = list(libraries.iterdir())
    libs = {
        path.resolve(strict=True) for path in candidates
        if path.is_file() and not path.is_symlink()
    }
    if len(libs) != len(candidates):
        raise BundleError("unexpected files or symlinks in private FFmpeg library directory")
    executable = executable.resolve(strict=True)
    reachable: set[Path] = set()
    pending = [executable]
    while pending:
        path = pending.pop()
        if path in reachable:
            continue
        reachable.add(path)
        info = inspect(path)
        if info.rpaths:
            raise BundleError(f"FFmpeg Mach-O contains residual LC_RPATH: {path.name}")
        if path == executable:
            if info.install_id is not None:
                raise BundleError("FFmpeg executable has LC_ID_DYLIB")
        elif info.install_id != f"@loader_path/{path.name}":
            raise BundleError(f"unexpected private library install id: {path.name}")
        prefix = f"@loader_path/{LIB_DIRECTORY}/" if path == executable else "@loader_path/"
        for reference in info.dependencies:
            if is_system(reference):
                continue
            if not reference.startswith(prefix):
                raise BundleError(f"unbundled dependency {reference!r}: {path.name}")
            name = reference[len(prefix):]
            if not name or Path(name).name != name or name in {".", ".."}:
                raise BundleError(f"invalid private dependency {reference!r}: {path.name}")
            destination = (root / LIB_DIRECTORY / name).resolve()
            if destination not in libs:
                raise BundleError(f"missing private dependency {reference!r}: {path.name}")
            pending.append(destination)
    if reachable != {executable} | libs:
        raise BundleError("private FFmpeg closure contains unreferenced binaries")


def stage_ffmpeg(source: Path, directory: Path) -> None:
    """Write only into a new directory and ensure the graph is self-contained."""
    closure = plan_closure(source)
    executable = closure[0].source
    # Refuse to reuse a directory, even if nominally empty. The caller owns a
    # unique temporary workspace and can clean it on all exit paths.
    directory.mkdir()
    libs = directory / LIB_DIRECTORY
    libs.mkdir()
    for dependency in closure:
        destination = (
            directory / "ffmpeg"
            if dependency.source == executable
            else libs / dependency.source.name
        )
        copy_arm64(dependency.source, destination)
        rewrite_dependency(dependency, executable, destination)
    verify_layout(directory)
    print(f"FFmpeg staged with {len(closure) - 1} private dylibs")


def embed_ffmpeg(directory: Path, frameworks: Path) -> None:
    """Keep FFmpeg separate from PyInstaller's binary analysis and flattening."""
    verify_layout(directory)
    if not frameworks.is_dir():
        raise BundleError(f"missing PyInstaller Frameworks directory: {frameworks}")
    for name in ("ffmpeg", LIB_DIRECTORY):
        if (frameworks / name).exists() or (frameworks / name).is_symlink():
            raise BundleError(f"PyInstaller unexpectedly collected {name}; refusing to overwrite")
    shutil.copy2(directory / "ffmpeg", frameworks / "ffmpeg")
    shutil.copytree(directory / LIB_DIRECTORY, frameworks / LIB_DIRECTORY)
    verify_layout(frameworks)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    stage = subparsers.add_parser("stage")
    stage.add_argument("--source", type=Path, required=True)
    stage.add_argument("--directory", type=Path, required=True)
    embed = subparsers.add_parser("embed")
    embed.add_argument("--directory", type=Path, required=True)
    embed.add_argument("--frameworks", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == "stage":
            stage_ffmpeg(args.source, args.directory)
        else:
            embed_ffmpeg(args.directory, args.frameworks)
    except (BundleError, OSError) as exc:
        raise SystemExit(f"FFmpeg packaging failed: {exc}") from exc


if __name__ == "__main__":
    main()
