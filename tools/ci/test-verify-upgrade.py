import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock


spec = importlib.util.spec_from_file_location("verify_upgrade", Path(__file__).with_name("verify-upgrade.py"))
upgrade = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upgrade)


def asset(tag, name, size=100):
    return {"tag": tag, "version": tag.removeprefix("market-"), "name": name,
            "size": size, "url": f"https://example.test/{tag}/{name}"}


class InventoryTests(unittest.TestCase):
    def test_oldest_per_plugin_and_abi(self):
        assets = [
            asset("market-1.0.30", "comic-arm64-v8a.koreplugin"),
            asset("market-1.0.16", "comic-arm64-v8a.koreplugin"),
            asset("market-1.0.22", "comic-arm64-v8a.koreplugin"),
            asset("market-1.0.16", "comic-armeabi-v7a.koreplugin"),
            asset("market-1.0.9", "ui-universal.koreplugin"),
        ]
        picked = upgrade.oldest_per_key(assets)
        self.assertEqual(picked[("comic", "arm64-v8a")]["version"], "1.0.16")
        self.assertEqual(picked[("comic", "armeabi-v7a")]["version"], "1.0.16")
        self.assertNotIn(("ui", "universal"), picked)

    def test_versions_compare_numerically_not_lexically(self):
        assets = [asset("market-1.0.9", "quickjs-arm64-v8a.koreplugin"),
                  asset("market-1.0.10", "quickjs-arm64-v8a.koreplugin"),
                  asset("market-1.0.27", "quickjs-arm64-v8a.koreplugin")]
        picked = upgrade.oldest_per_key(assets)
        self.assertEqual(picked[("quickjs", "arm64-v8a")]["version"], "1.0.9")


class AllowlistTests(unittest.TestCase):
    def fixtures(self):
        self.allow = {("novel", "arm64-v8a"): {"plugin": "novel", "abi": "arm64-v8a",
                                                "version": "1.0.16", "reason": "jsoup"}}

    def test_recorded_failure_is_tolerated(self):
        self.fixtures()
        outcomes = {("novel", "arm64-v8a"): ("1.0.16", "Missing required binary interface")}
        failed, tolerated, stale = upgrade.classify(outcomes, self.allow)
        self.assertEqual(failed, [])
        self.assertEqual(len(tolerated), 1)
        self.assertEqual(stale, [])

    def test_unrecorded_failure_still_blocks(self):
        self.fixtures()
        outcomes = {("comic", "arm64-v8a"): ("1.0.16", "Missing required binary interface")}
        failed, tolerated, stale = upgrade.classify(outcomes, self.allow)
        self.assertEqual(len(failed), 1)
        self.assertEqual(tolerated, [])

    def test_entry_that_passes_again_is_stale(self):
        self.fixtures()
        outcomes = {("novel", "arm64-v8a"): ("1.0.16", None)}
        failed, tolerated, stale = upgrade.classify(outcomes, self.allow)
        self.assertEqual(failed, [])
        self.assertEqual(len(stale), 1)

    def test_entry_for_another_version_is_stale(self):
        self.fixtures()
        outcomes = {("novel", "arm64-v8a"): ("1.0.17", "Missing required binary interface")}
        failed, tolerated, stale = upgrade.classify(outcomes, self.allow)
        self.assertEqual(tolerated, [])
        self.assertEqual(len(stale), 1)
        # a moved version must not be silently covered by the old record
        self.assertEqual(len(failed), 1)


class AllowlistFileTests(unittest.TestCase):
    def test_repository_allowlist_is_well_formed(self):
        path = Path(__file__).resolve().parent.parent / "plugin-api/known-incompatible.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["schema"], 1)
        for entry in payload["incompatible"]:
            self.assertIn(entry["plugin"], {"comic", "novel", "quickjs", "zhuiju", "audio",
                                            "webpages", "nodeprojects", "demo", "ui"})
            self.assertIn(entry["abi"], ("arm64-v8a", "armeabi-v7a"))
            self.assertRegex(entry["version"], r"^\d+\.\d+\.\d+$")
            self.assertTrue(entry["missing"])
            self.assertTrue(entry["reason"])


class DownloadTests(unittest.TestCase):
    """Retries and size checks, exercised over file:// so no network is needed."""

    def row(self, url, size):
        return {"tag": "market-1.0.1", "version": "1.0.1",
                "name": "demo-arm64-v8a.koreplugin", "size": size, "url": url}

    def test_fetch_writes_the_package(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source = root / "source.bin"
            source.write_bytes(b"x" * 100)
            target = upgrade.download(self.row(source.as_uri(), 100), root / "cache")
            self.assertEqual(target.read_bytes(), b"x" * 100)

    def test_cached_package_is_reused(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source = root / "source.bin"
            source.write_bytes(b"x" * 100)
            cache = root / "cache"
            first = upgrade.download(self.row(source.as_uri(), 100), cache)
            source.unlink()  # 命中缓存就不该再去取，源没了也照样返回
            second = upgrade.download(self.row(source.as_uri(), 100), cache)
            self.assertEqual(first, second)
            self.assertEqual(second.read_bytes(), b"x" * 100)

    def test_wrong_size_is_an_error_not_a_package(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source = root / "source.bin"
            source.write_bytes(b"x" * 100)
            # 指向不存在的 gh，让 CLI 兜底路径立刻失败，不碰网络
            with mock.patch.dict(os.environ, {"GH_BIN": str(root / "no-such-gh")}):
                with self.assertRaises(RuntimeError):
                    upgrade.download(self.row(source.as_uri(), 99), root / "cache")


if __name__ == "__main__":
    unittest.main()
