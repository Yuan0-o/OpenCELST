import tempfile
import unittest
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
            self.assertIn("webviewflutter", pg_text)
            self.assertIn("media_kit_video", pg_text)
            self.assertIn("-keep class in.alexmercerind.** { *; }", pg_text)
            self.assertNotIn("`", pg_text)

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
            self.assertIn("useLegacyPackaging true", out)


if __name__ == "__main__":
    unittest.main()
