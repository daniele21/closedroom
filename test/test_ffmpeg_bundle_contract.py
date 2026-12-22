from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
import wave
import struct

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import stage_ffmpeg as media


class FFmpegClosureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.nodes: dict[Path, media.MachO] = {}

    def add(self, name, deps=(), rpaths=(), *, library=True):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
        self.nodes[path] = media.MachO(
            tuple(map(str, deps)),
            tuple(map(str, rpaths)),
            str(path) if library else None,
        )
        return path

    def inspect(self, path):
        return self.nodes[path]

    def test_parse_load_commands_distinguishes_id_and_weak_dependencies(self):
        output = """sample.dylib:
Mach header
Load command 0
      cmd LC_ID_DYLIB
  cmdsize 56
     name /host/path/lib fixture.dylib (offset 24)
Load command 1
      cmd LC_REEXPORT_DYLIB
  cmdsize 56
     name @rpath/libavutil.61.dylib (offset 24)
Load command 2
      cmd LC_LOAD_WEAK_DYLIB
  cmdsize 56
     name /usr/lib/libSystem.B.dylib (offset 24)
Load command 3
      cmd LC_RPATH
  cmdsize 48
     path @loader_path/../lib (offset 12)
"""
        actual = media.parse_macho_load_commands(output)
        self.assertEqual(actual.install_id, "/host/path/lib fixture.dylib")
        self.assertEqual(actual.dependencies, (
            "@rpath/libavutil.61.dylib", "/usr/lib/libSystem.B.dylib"
        ))
        self.assertEqual(actual.rpaths, ("@loader_path/../lib",))
        with self.assertRaisesRegex(media.BundleError, "unreadable"):
            media.parse_macho_load_commands("Load command 0\ncmd LC_LOAD_DYLIB\n")

    def test_transitive_loader_and_inherited_rpath_closure_not_stale_cache(self):
        avutil = self.add("new/libavutil.61.0.0.dylib", ["/usr/lib/libSystem.B.dylib"])
        self.add("old/libavutil.61.0.0.dylib")
        alias = self.root / "new/libavutil.61.dylib"
        alias.symlink_to(avutil)
        device = self.add("new/libavdevice.63.dylib", ["@rpath/libavutil.61.dylib"])
        ffmpeg = self.add("bin/ffmpeg", ["@rpath/libavdevice.63.dylib"],
                          ["@executable_path/../new"], library=False)
        plan = media.plan_closure(ffmpeg, self.inspect)
        self.assertEqual({node.source for node in plan}, {ffmpeg, device, avutil})
        self.assertEqual(plan[0].targets["@rpath/libavdevice.63.dylib"], device)
        self.assertEqual(media.private_reference(ffmpeg, ffmpeg, device),
                         "@loader_path/closedroom_ffmpeg/libavdevice.63.dylib")
        self.assertEqual(media.private_reference(device, ffmpeg, avutil),
                         "@loader_path/libavutil.61.0.0.dylib")

    def test_missing_and_ambiguous_dependencies_are_fatal(self):
        ffmpeg = self.add("bin/ffmpeg", ["/not-a-real-homebrew-library.dylib"], library=False)
        with self.assertRaisesRegex(media.BundleError, "missing dependency"):
            media.plan_closure(ffmpeg, self.inspect)
        a = self.add("a/libavutil.dylib")
        b = self.add("b/libavutil.dylib")
        self.nodes[ffmpeg] = media.MachO(("@rpath/libavutil.dylib",),
                                        (str(a.parent), str(b.parent)))
        with self.assertRaisesRegex(media.BundleError, "ambiguous dependency"):
            media.plan_closure(ffmpeg, self.inspect)

    def test_conflicting_basenames_rejected_even_with_different_source_paths(self):
        a = self.add("a/libFoo.dylib")
        b = self.add("b/libfoo.dylib")
        ffmpeg = self.add("bin/ffmpeg", [a, b], library=False)
        with self.assertRaisesRegex(media.BundleError, "conflicting library basename"):
            media.plan_closure(ffmpeg, self.inspect)

    def test_cyclic_library_graph_terminates_without_duplicate_nodes(self):
        a = self.add("lib/a.dylib")
        b = self.add("lib/b.dylib", [a])
        self.nodes[a] = media.MachO((str(b),), (), str(a))
        ffmpeg = self.add("bin/ffmpeg", [a], library=False)
        plan = media.plan_closure(ffmpeg, self.inspect)
        self.assertEqual({item.source for item in plan}, {a, b, ffmpeg})
        self.assertEqual(len(plan), 3)

    def test_rewriter_uses_exact_paths_and_propagates_tool_failure(self):
        a = self.add("lib/a.dylib")
        ffmpeg = self.add("bin/ffmpeg", [a], [str(a.parent)], library=False)
        node = media.plan_closure(ffmpeg, self.inspect)[0]
        with mock.patch.object(media, "_run") as run:
            media.rewrite_dependency(node, ffmpeg, self.root / "copy")
            run.assert_called_once_with(
                "install_name_tool", "-change", str(a),
                "@loader_path/closedroom_ffmpeg/a.dylib",
                "-delete_rpath", str(a.parent), str(self.root / "copy")
            )
        with mock.patch.object(media, "_run", side_effect=media.BundleError("rewrite failed")):
            with self.assertRaisesRegex(media.BundleError, "rewrite failed"):
                media.rewrite_dependency(node, ffmpeg, self.root / "copy")

    def test_final_layout_rejects_external_missing_and_extra_edges(self):
        lib = self.add("bundle/closedroom_ffmpeg/lib.dylib", ["/usr/lib/libSystem.B.dylib"])
        ffmpeg = self.add("bundle/ffmpeg",
                          ["@loader_path/closedroom_ffmpeg/lib.dylib"], library=False)
        self.nodes[lib] = media.MachO(
            ("/usr/lib/libSystem.B.dylib",), (), "@loader_path/lib.dylib"
        )
        bundle = ffmpeg.parent
        media.verify_layout(bundle, self.inspect)
        self.nodes[ffmpeg] = media.MachO(("@rpath/lib.dylib",))
        with self.assertRaisesRegex(media.BundleError, "unbundled dependency"):
            media.verify_layout(bundle, self.inspect)
        self.nodes[ffmpeg] = media.MachO(("@loader_path/closedroom_ffmpeg/missing.dylib",))
        with self.assertRaisesRegex(media.BundleError, "missing private dependency"):
            media.verify_layout(bundle, self.inspect)
        self.nodes[ffmpeg] = media.MachO(("@loader_path/closedroom_ffmpeg/lib.dylib",))
        self.add("bundle/closedroom_ffmpeg/stale.dylib")
        with self.assertRaisesRegex(media.BundleError, "unreferenced binaries"):
            media.verify_layout(bundle, self.inspect)
        (bundle / media.LIB_DIRECTORY / "stale.dylib").unlink()
        self.nodes[lib] = media.MachO((), ("@loader_path",), "@loader_path/lib.dylib")
        with self.assertRaisesRegex(media.BundleError, "residual LC_RPATH"):
            media.verify_layout(bundle, self.inspect)

    def test_new_staging_directory_required_even_if_stale_binary_exists(self):
        ffmpeg = self.add("src/ffmpeg", library=False)
        stage = self.root / "stale-stage"
        stage.mkdir()
        (stage / "ffmpeg").write_text("old")
        with mock.patch.object(media, "plan_closure", return_value=[
            media.Dependency(ffmpeg, media.MachO(()), {})
        ]):
            with self.assertRaises(FileExistsError):
                media.stage_ffmpeg(ffmpeg, stage)
        self.assertEqual((stage / "ffmpeg").read_text(), "old")

    def test_embedding_never_overwrites_pyinstaller_media(self):
        self.add("stage/ffmpeg", library=False)
        (self.root / "stage" / media.LIB_DIRECTORY).mkdir()
        self.add("frameworks/ffmpeg", library=False)
        with mock.patch.object(media, "verify_layout"):
            with self.assertRaisesRegex(media.BundleError, "refusing to overwrite"):
                media.embed_ffmpeg(self.root / "stage", self.root / "frameworks")


class FFmpegBuildContractTests(unittest.TestCase):
    def test_media_closure_is_not_flattened_by_pyinstaller_and_decode_precedes_install(self):
        build = (ROOT / "build.sh").read_text()
        spec = (ROOT / "ClosedRoom.spec").read_text()
        self.assertNotIn('str(ffmpeg_bin)', spec)
        self.assertNotIn('lib_dir.glob("*.dylib")', spec)
        self.assertNotIn('FFMPEG_LIB_DIR=', build)
        stage_call = build.index('scripts/stage_ffmpeg.py" stage')
        pyinstaller = build.index("build_venv/bin/pyinstaller")
        embed_call = build.index('scripts/stage_ffmpeg.py" embed')
        sign = build.index('codesign --verify --strict --verbose=2 "$APP_PATH"')
        decode = build.index('scripts/smoke_packaged_app.py" --app "$APP_PATH" --media-only')
        install = build.index('ditto "$APP_PATH" "/Applications/$APP_BUNDLE_NAME"')
        self.assertLess(stage_call, pyinstaller)
        self.assertLess(pyinstaller, embed_call)
        self.assertLess(embed_call, sign)
        self.assertLess(sign, decode)
        self.assertLess(decode, install)


@unittest.skipUnless(
    sys.platform == "darwin" and os.uname().machine == "arm64"
    and all(shutil.which(x) for x in ("ffmpeg", "otool", "install_name_tool", "lipo")),
    "native FFmpeg staging requires Apple Silicon and build tools",
)
class MacFFmpegPrivateClosureTests(unittest.TestCase):
    def test_native_staging_and_embedding(self):
        """Inspect the actual host's FFmpeg closure without signing or building an app."""
        with tempfile.TemporaryDirectory(prefix="closedroom-ffmpeg-test-") as temp:
            root = Path(temp).resolve()
            stage = root / "stage"
            media.stage_ffmpeg(Path(shutil.which("ffmpeg")), stage)
            frameworks = root / "Frameworks"
            frameworks.mkdir()
            media.embed_ffmpeg(stage, frameworks)
            media.verify_layout(frameworks)

    @unittest.skipUnless(
        os.getenv("CLOSEDROOM_TEST_NATIVE_FFMPEG_DECODE") == "1"
        and os.getenv("GITHUB_ACTIONS") != "true" and shutil.which("codesign"),
        "opt-in local Mac only; shared CI must not sign/build an app",
    )
    def test_native_signed_pcm_decode_in_private_directory(self):
        """Optional local-only decode of the actual staged closure before full app build."""
        with tempfile.TemporaryDirectory(prefix="closedroom-ffmpeg-test-") as temp:
            root = Path(temp).resolve()
            stage = root / "stage"
            media.stage_ffmpeg(Path(shutil.which("ffmpeg")), stage)
            # install_name_tool invalidates the old signature; all copied code
            # is signed in the real build and here with isolated ad-hoc signing.
            frameworks = root / "Frameworks"
            frameworks.mkdir()
            media.embed_ffmpeg(stage, frameworks)
            for binary in sorted((frameworks / media.LIB_DIRECTORY).iterdir()):
                subprocess.run(["codesign", "--force", "--sign", "-", str(binary)],
                               check=True, capture_output=True, timeout=30)
            ffmpeg = frameworks / "ffmpeg"
            subprocess.run(["codesign", "--force", "--sign", "-", str(ffmpeg)],
                           check=True, capture_output=True, timeout=30)
            media.verify_layout(frameworks)
            wav = root / "test.wav"
            samples = [345, -487, 123, 521] * 4000
            expected = struct.pack(f"<{len(samples)}h", *samples)
            with wave.open(str(wav), "wb") as stream:
                stream.setnchannels(1)
                stream.setsampwidth(2)
                stream.setframerate(16000)
                stream.writeframes(expected)
            env = {k: v for k, v in os.environ.items() if not k.startswith("DYLD_")}
            env["PATH"] = "/usr/bin:/bin"
            result = subprocess.run(
                [str(ffmpeg), "-nostdin", "-v", "error", "-i", str(wav),
                 "-threads", "0", "-f", "s16le", "-ac", "1",
                 "-acodec", "pcm_s16le", "-ar", "16000", "-"],
                env=env, capture_output=True, check=True, timeout=30,
            )
            self.assertEqual(result.stdout, expected)


if __name__ == "__main__":
    unittest.main()
