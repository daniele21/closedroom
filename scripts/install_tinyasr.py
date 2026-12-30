"""Explicit, build-time TinyASR installation. No downloads during inference."""
import argparse
import ctypes
import gzip
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

REV = "c2e03f26442ab2e4b9e14c3919a85eede2f86d84"
FILES = {
    "en-es-it-pt.tzf": "93d31b5893148bc52012611ad0075fd84d1b51eee5b32bac8fca39fa1c8afdf3",
    "silero_vad.onnx": "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="Local tinyasr Git repository containing the pinned revision")
    args = parser.parse_args()
    cache = Path(__file__).resolve().parents[1] / ".cache"
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        root = Path(tmp)
        repo = args.source or root / "repository"
        paths = ["Cargo.toml", "LICENSE", "src", *("models/" + key + ".gz" for key in FILES)]
        if not args.source:
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            git = ["git", "-C", str(repo)]
            subprocess.run([*git, "remote", "add", "origin", "https://github.com/dkaraush/tinyasr.git"], check=True)
            subprocess.run([*git, "config", "remote.origin.promisor", "true"], check=True)
            subprocess.run([*git, "config", "remote.origin.partialclonefilter", "blob:none"], check=True)
            subprocess.run([*git, "fetch", "--depth=1", "--filter=blob:none", "origin", REV], check=True)
            # Archive on a partial clone prefetches *every* language model.
            # A path-limited checkout fetches only our source and two assets.
            subprocess.run([*git, "checkout", REV, "--", *paths], check=True)
            root = repo
        else:
            # Never compile uncommitted changes from the caller's repository.
            archive = root / "src.tar"
            subprocess.run(["git", "-C", str(repo), "archive", "-o", str(archive), REV, *paths], check=True)
            subprocess.run(["tar", "-xf", str(archive), "-C", str(root)], check=True)
        out = root / "assets"
        out.mkdir()
        for name, digest in FILES.items():
            dest = out / name
            with gzip.open(root / "models" / (name + ".gz")) as src, dest.open("wb") as target:
                shutil.copyfileobj(src, target)
            if hashlib.sha256(dest.read_bytes()).hexdigest() != digest:
                raise RuntimeError(f"Unexpected TinyASR artifact: {name}")
        subprocess.run(["cargo", "rustc", "--offline", "--release", "--lib", "--features", "c-api",
                        "--crate-type", "cdylib", "--target-dir", str(root / "target")], cwd=root, check=True)
        lib = "libtinyasr.dylib" if sys.platform == "darwin" else "libtinyasr.so"
        shutil.copy2(root / "target" / "release" / lib, out / lib)
        if ctypes.CDLL(str(out / lib)).tinyasr_version() != 10:
            raise RuntimeError("Unexpected TinyASR ABI")
        shutil.copy2(root / "LICENSE", out / "LICENSE")
        folder = cache / "tinyasr"
        folder.mkdir(exist_ok=True)
        for name in (*FILES, "LICENSE", lib):
            (out / name).replace(folder / name)
        print(f"TinyASR INT4 installed in {folder}. Rebuild any packaged app.")


if __name__ == "__main__":
    main()
