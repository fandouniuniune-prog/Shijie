import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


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


if __name__ == "__main__":
    unittest.main()
