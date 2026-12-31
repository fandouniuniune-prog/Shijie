import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("check_python_reqs", Path(__file__).with_name("check-python-reqs.py"))
reqs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reqs)

ROOT = Path(__file__).resolve().parents[2]

GRADLE = '''    defaultConfig {
        minSdk 24
        python {
            pip {
                install "lxml"
                // 版本只由 requirements-lock.txt 一份决定
                install 'pycryptodome'
            }
        }
    }
    productFlavors {
        universal {
            ndk {
                abiFilters "armeabi-v7a", "arm64-v8a"
            }
        }
    }
'''


class ReadingTheRepositoryTests(unittest.TestCase):
    def test_min_sdk_and_abis(self):
        self.assertEqual(reqs.parse_target(GRADLE), (24, ["armeabi-v7a", "arm64-v8a"]))

    def test_roots_come_from_the_pip_block_only(self):
        # 注释里出现的 install 字样不能算数
        self.assertEqual(reqs.parse_roots(GRADLE), ["lxml", "pycryptodome"])

    def test_missing_abi_filters_is_an_error(self):
        with self.assertRaises(SystemExit):
            reqs.parse_target("minSdk 24\n")

    def test_lock_ignores_comments_and_blank_lines(self):
        pinned = reqs.parse_lock("# comment\n\nujson==5.11.0\n  requests == 2.34.2\n")
        self.assertEqual(pinned, {"ujson": "5.11.0", "requests": "2.34.2"})

    def test_platform_tag_replaces_dashes(self):
        self.assertEqual(reqs.platform_tag(24, "armeabi-v7a"), "android_24_armeabi_v7a")
        self.assertEqual(reqs.platform_tag(24, "arm64-v8a"), "android_24_arm64_v8a")


class CommandTests(unittest.TestCase):
    def command(self, wheel_dir, roots=("lxml",)):
        return reqs.build_command("python3", "android_24_arm64_v8a", Path("/tmp/lock.txt"),
                                  wheel_dir, Path("/tmp/install"), roots)

    def test_targets_android_and_forbids_building_from_source(self):
        command = self.command(Path("/nonexistent-pywheels"))
        self.assertIn(":all:", command)  # --only-binary :all:
        self.assertIn("android_24_arm64_v8a", command)
        self.assertIn("--dry-run", command)
        self.assertNotIn("--no-binary", command)
        # Chaquopy 只装二进制包；这里必须一致，否则解析结果会和构建不同
        self.assertEqual(command[command.index("--only-binary") + 1], ":all:")

    def test_target_interpreter_is_pinned_not_inherited(self):
        command = self.command(Path("/nonexistent-pywheels"))
        self.assertEqual(command[command.index("--python-version") + 1], "3.10")
        self.assertEqual(command[command.index("--abi") + 1], "cp310")

    def test_local_wheels_are_offered_when_present(self):
        with tempfile.TemporaryDirectory() as wheel_dir:
            self.assertIn("--find-links", self.command(Path(wheel_dir)))
        self.assertNotIn("--find-links", self.command(Path("/nonexistent-pywheels")))


class RepositoryInvariantsTests(unittest.TestCase):
    """The real files, so a Gradle edit that breaks the reader fails here first."""

    def test_repository_gradle_is_readable(self):
        min_sdk, abis = reqs.parse_target((ROOT / "pyramid/build.gradle").read_text(encoding="utf-8"))
        self.assertEqual(min_sdk, 24)
        self.assertEqual(sorted(abis), ["arm64-v8a", "armeabi-v7a"])

    def test_every_root_is_pinned(self):
        lock = reqs.parse_lock((ROOT / "pyramid/requirements-lock.txt").read_text(encoding="utf-8"))
        roots = reqs.parse_roots((ROOT / "pyramid/build.gradle").read_text(encoding="utf-8"))
        self.assertTrue(roots)
        for name in roots:
            self.assertIn(name, lock, f"{name} is installed but not pinned")

    def test_sdist_only_entries_are_still_roots(self):
        # 若哪天 jsonpath 从 roots 里消失，这段 --find-links 逻辑就该一并删掉
        roots = reqs.parse_roots((ROOT / "pyramid/build.gradle").read_text(encoding="utf-8"))
        for name in reqs.SDIST_ONLY:
            self.assertIn(name, roots)


if __name__ == "__main__":
    unittest.main()
