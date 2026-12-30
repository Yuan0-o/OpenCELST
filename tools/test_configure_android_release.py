import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

from tools import configure_android_release as car


SAMPLE_KTS = """android {
    namespace = "cv.opencelst.app"
    buildTypes {
        release {
            signingConfig = signingConfigs.getByName("release")
        }
    }
}
"""

SAMPLE_GROOVY = """android {
    namespace 'cv.opencelst.app'
    buildTypes {
        release {
            signingConfig signingConfigs.release
        }
    }
}
"""


def _encode_uleb128(value: int) -> bytes:
    out = bytearray()
    while True:
        b = value & 0x7F
        value >>= 7
        if value:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _build_minimal_dex(descriptors: list[str]) -> bytes:
    """Build a minimal syntactically valid DEX buffer for string_ids/type_ids parsing."""
    header_size = 112
    n = len(descriptors)
    string_ids_off = header_size
    type_ids_off = string_ids_off + n * 4
    data_off = type_ids_off + n * 4

    string_data = bytearray()
    string_offsets: list[int] = []
    for desc in descriptors:
        string_offsets.append(data_off + len(string_data))
        raw = desc.encode("utf-8")
        string_data.extend(_encode_uleb128(len(desc)))
        string_data.extend(raw)
        string_data.append(0)

    header = bytearray(header_size)
    header[0:8] = b"dex\n035\x00"
    struct.pack_into("<II", header, 56, n, string_ids_off)
    struct.pack_into("<II", header, 64, n, type_ids_off)

    string_ids = b"".join(struct.pack("<I", off) for off in string_offsets)
    type_ids = b"".join(struct.pack("<I", idx) for idx in range(n))
    return bytes(header) + string_ids + type_ids + bytes(string_data)


def _write_synthetic_apk(path: Path, descriptors: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("classes.dex", _build_minimal_dex(descriptors))
        zf.writestr("resources.arsc", b"arsc")
        zf.writestr("res/as.png", b"png")


class ConfigureAndroidReleaseTests(unittest.TestCase):
    def test_patches_kts_and_writes_proguard_rules(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            gradle = root / "android" / "app" / "build.gradle.kts"
            gradle.parent.mkdir(parents=True)
            gradle.write_text(SAMPLE_KTS, encoding="utf-8")
            car.configure_android_release(root)
            out = gradle.read_text(encoding="utf-8")
            self.assertIn("isMinifyEnabled = true", out)
            self.assertIn("isShrinkResources = true", out)
            self.assertIn("proguard-android-optimize.txt", out)
            self.assertIn("useLegacyPackaging = true", out)
            pg = root / "android" / "app" / "proguard-rules.pro"
            self.assertTrue(pg.is_file())
            pg_text = pg.read_text(encoding="utf-8")
            self.assertIn("-repackageclasses 'o'", pg_text)
            self.assertIn("-renamesourcefileattribute SourceFile", pg_text)
            self.assertIn("-allowaccessmodification", pg_text)
            self.assertIn("android.util.Log", pg_text)
            self.assertNotIn("LineNumberTable", pg_text)
            self.assertIn("webviewflutter", pg_text)
            self.assertIn("media_kit_video", pg_text)
            self.assertIn("-keep class in.alexmercerind.** { *; }", pg_text)
            self.assertIn("-keep class rikka.shizuku.** { *; }", pg_text)
            self.assertNotIn("`", pg_text)

    def test_hardens_android_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            gradle = root / "android" / "app" / "build.gradle.kts"
            gradle.parent.mkdir(parents=True)
            gradle.write_text(SAMPLE_KTS, encoding="utf-8")
            manifest = root / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(
                '<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n'
                '    <application android:label="OpenCELST" android:allowBackup="true" android:debuggable="true">\n'
                '    </application>\n'
                '</manifest>\n',
                encoding="utf-8",
            )
            car.configure_android_release(root)
            out = manifest.read_text(encoding="utf-8")
            self.assertIn('android:allowBackup="false"', out)
            self.assertNotIn('android:allowBackup="true"', out)
            self.assertNotIn('android:debuggable="true"', out)

            # Inject when allowBackup attribute is absent
            manifest.write_text(
                '<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n'
                '    <application android:label="OpenCELST">\n'
                '    </application>\n'
                '</manifest>\n',
                encoding="utf-8",
            )
            car.configure_android_release(root)
            out2 = manifest.read_text(encoding="utf-8")
            self.assertIn('android:allowBackup="false"', out2)

    def test_patches_groovy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            gradle = root / "android" / "app" / "build.gradle"
            gradle.parent.mkdir(parents=True)
            gradle.write_text(SAMPLE_GROOVY, encoding="utf-8")
            car.configure_android_release(root)
            out = gradle.read_text(encoding="utf-8")
            self.assertIn("minifyEnabled true", out)
            self.assertIn("shrinkResources true", out)
            self.assertIn("proguard-android-optimize.txt", out)
            self.assertIn("useLegacyPackaging true", out)

    def test_flips_explicit_false_flags_kts_and_groovy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            kts = root / "android" / "app" / "build.gradle.kts"
            kts.parent.mkdir(parents=True)
            kts.write_text(
                'android {\n'
                '    buildTypes {\n'
                '        getByName("release") {\n'
                '            // }\n'
                '            isMinifyEnabled = false\n'
                '            isShrinkResources = false\n'
                '            if (true) { println("nested }") }\n'
                '        }\n'
                '    }\n'
                '}\n',
                encoding="utf-8",
            )
            car.configure_android_release(root)
            out = kts.read_text(encoding="utf-8")
            self.assertIn("isMinifyEnabled = true", out)
            self.assertIn("isShrinkResources = true", out)
            self.assertNotIn("isMinifyEnabled = false", out)
            self.assertNotIn("isShrinkResources = false", out)
            self.assertIn("proguard-rules.pro", out)
            self.assertIn("proguard-android-optimize.txt", out)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            groovy = root / "android" / "app" / "build.gradle"
            groovy.parent.mkdir(parents=True)
            groovy.write_text(
                "android {\n"
                "    buildTypes {\n"
                "        release {\n"
                "            minifyEnabled false\n"
                "            shrinkResources = false\n"
                "        }\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            car.configure_android_release(root)
            out = groovy.read_text(encoding="utf-8")
            self.assertIn("minifyEnabled true", out)
            self.assertIn("shrinkResources true", out)
            self.assertNotIn("minifyEnabled false", out)
            self.assertNotIn("shrinkResources = false", out)
            self.assertIn("proguard-rules.pro", out)

    def test_adds_missing_proguard_when_flags_already_true(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            kts = root / "android" / "app" / "build.gradle.kts"
            kts.parent.mkdir(parents=True)
            kts.write_text(
                "android {\n"
                "    buildTypes {\n"
                "        release {\n"
                "            isMinifyEnabled = true\n"
                "            isShrinkResources = true\n"
                "        }\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            car.configure_android_release(root)
            out = kts.read_text(encoding="utf-8")
            self.assertIn("proguard-android-optimize.txt", out)
            self.assertIn("proguard-rules.pro", out)

    def test_missing_release_block_raises(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            kts = root / "android" / "app" / "build.gradle.kts"
            kts.parent.mkdir(parents=True)
            kts.write_text("android { namespace = \"cv.opencelst.app\" }\n", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                car.configure_android_release(root)

    def test_verify_android_r8_pass_and_failure_modes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            kts = root / "android" / "app" / "build.gradle.kts"
            kts.parent.mkdir(parents=True)
            kts.write_text(SAMPLE_KTS, encoding="utf-8")
            manifest = root / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(
                '<manifest><application android:label="OpenCELST"/></manifest>\n',
                encoding="utf-8",
            )
            car.configure_android_release(root)

            apk_dir = root / "build" / "app" / "outputs" / "flutter-apk"
            apk_path = apk_dir / "app-arm64-v8a-release.apk"
            _write_synthetic_apk(apk_path, ["Lo/a;", "Lcv/opencelst/app/MainActivity;"])

            mapping = root / "build" / "app" / "outputs" / "mapping" / "release" / "mapping.txt"
            mapping.parent.mkdir(parents=True)
            mapping.write_text("com.example.Foo -> o.a:\n", encoding="utf-8")

            msgs = car.verify_android_r8(root)
            self.assertEqual(len(msgs), 1)
            self.assertIn("[r8 verify OK]", msgs[0])
            self.assertIn("repackaged Lo/*=1", msgs[0])

            # Empty mapping.txt fails
            mapping.write_text("", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "mapping"):
                car.verify_android_r8(root)

            # Missing mapping.txt fails
            mapping.unlink()
            with self.assertRaisesRegex(RuntimeError, "mapping"):
                car.verify_android_r8(root)

            # Restore mapping, test DEX lacking Lo/* fails
            mapping.write_text("com.example.Foo -> o.a:\n", encoding="utf-8")
            _write_synthetic_apk(apk_path, ["Lcv/opencelst/app/MainActivity;"])
            with self.assertRaisesRegex(RuntimeError, "Lo/"):
                car.verify_android_r8(root)

            # Restore valid APK, test isShrinkResources = false fails
            _write_synthetic_apk(apk_path, ["Lo/a;", "Lcv/opencelst/app/MainActivity;"])
            kts.write_text(
                kts.read_text(encoding="utf-8").replace(
                    "isShrinkResources = true",
                    "isShrinkResources = false",
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(RuntimeError, "isShrinkResources = false"):
                car.verify_android_r8(root)


if __name__ == "__main__":
    unittest.main()
