import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


spec = importlib.util.spec_from_file_location("plugin_scope_inputs", Path(__file__).with_name("plugin-scope-inputs.py"))
scope_inputs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scope_inputs)

MOBILE = "app-mobile/src/main/java/com/github/tvbox/osc/mobile/"
AUDIO = MOBILE + "ext/audio/Plugin.kt"
SCREEN = MOBILE + "ui/Screen.kt"
CONTRACT = MOBILE + "extension/ReadingFullscreen.kt"
BOOTSTRAP = MOBILE + "bootstrap/CapabilityBootstrap.java"
NODE_RUNNER = MOBILE + "node/NodeRunner.kt"


class ScopeInputsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Release Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.write(AUDIO, "package com.github.tvbox.osc.mobile.ext.audio\n"
                          "import com.github.tvbox.osc.mobile.extension.ReadingFullscreen\n"
                          "import com.github.tvbox.osc.mobile.ui.Screen\n"
                          "class AudioPlugin { val s = Screen(); val r = ReadingFullscreen }\n")
        self.write(SCREEN, "package com.github.tvbox.osc.mobile.ui\n"
                           "import com.github.tvbox.osc.mobile.model.Deep\n"
                           "class Screen { val deep = Deep }\n")
        self.write(MOBILE + "model/Deep.kt", "package com.github.tvbox.osc.mobile.model\nclass Deep\n")
        self.write(CONTRACT, "package com.github.tvbox.osc.mobile.extension\nobject ReadingFullscreen\n")
        self.write(BOOTSTRAP, "package com.github.tvbox.osc.mobile.bootstrap\nclass CapabilityBootstrap {}\n")
        self.write(NODE_RUNNER, "package com.github.tvbox.osc.mobile.node\nclass NodeRunner {}\n")
        self.write(MOBILE + "node/NodeJsSpiderService.kt",
                   "package com.github.tvbox.osc.mobile.node\nclass NodeJsSpiderService {}\n")
        self.write(MOBILE + "data/EpisodeReading.kt",
                   "package com.github.tvbox.osc.mobile.data\nclass EpisodeReading {}\n")
        for path in ("home_themes/theme.json", "chaquopy/wheel.json", "nodejs/bundle.js", "js/runtime.js"):
            self.write("app-mobile/src/main/assets/" + path, "{}\n")
        for abi in scope_inputs.ABIS:
            self.write(f"app-mobile/src/main/jniLibs/{abi}/libnode.so", b"node " + abi.encode())
            self.write(f"app-mobile/src/main/jniLibs/{abi}/libpython3.10.so", b"python " + abi.encode())
            self.write(f"app-mobile/src/main/jniLibs/{abi}/libquickjs.so", b"quickjs " + abi.encode())
        self.write("pyramid/build.gradle", "dependencies { }\n")
        self.write("pyramid/requirements-lock.txt", "ujson==5.11.0\n")
        self.write("quickjs/build.gradle", "dependencies { }\n")
        self.write("build.gradle", "classpath 'com.android.tools.build:gradle:9.3.0'\n")
        self.write("settings.gradle", "include ':app-mobile'\n")
        self.write("gradle/wrapper/gradle-wrapper.properties", "distributionUrl=gradle-9.6.0-bin.zip\n")
        self.commit()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), *args], check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout

    def write(self, path, content):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content.encode() if isinstance(content, str) else content)

    def commit(self):
        self.git("add", "--all")
        self.git("commit", "-qm", "fixture")

    def fingerprints(self, ref=None):
        return scope_inputs.fingerprint_scopes(self.root, ref)

    def changed(self, before):
        after = self.fingerprints()
        return {key for key in set(before) | set(after) if before.get(key) != after.get(key)}

    def keys(self, scope):
        return {f"{scope}/{abi}" for abi in scope_inputs.ABIS}

    def test_scopes_cover_the_plugins_the_host_ships(self):
        expected = {"audio", "ui", "node", "python", "quickjs"}
        self.assertEqual(set(self.fingerprints()) and {key.split("/")[0] for key in self.fingerprints()}, expected)

    def test_host_only_changes_do_not_touch_any_plugin(self):
        before = self.fingerprints()
        for path in (BOOTSTRAP, MOBILE + "MainActivity.kt", MOBILE + "security/Guard.kt",
                     MOBILE + "plugins/RuntimeSelfCheck.kt", "app-mobile/build.gradle",
                     "app-mobile/src/main/AndroidManifest.xml", "tools/plugin-api/versions.json",
                     ".github/workflows/release.yml", "README.md"):
            self.write(path, "host change\n")
        self.assertEqual(self.fingerprints(), before)

    def test_own_source_changes_only_its_scope(self):
        before = self.fingerprints()
        self.write(AUDIO, "package com.github.tvbox.osc.mobile.ext.audio\nclass AudioPlugin { val v = 2 }\n")
        self.assertEqual(self.changed(before), self.keys("audio"))

    def test_ui_change_only_reaches_the_scopes_that_name_it(self):
        before = self.fingerprints()
        self.write(SCREEN, "package com.github.tvbox.osc.mobile.ui\nclass Screen\n")
        # audio names Screen directly, so it is an input of audio too; nothing else moves.
        self.assertEqual(self.changed(before), self.keys("ui") | self.keys("audio"))

    def test_shared_contract_change_reaches_every_consumer(self):
        before = self.fingerprints()
        self.write(CONTRACT, "package com.github.tvbox.osc.mobile.extension\nobject ReadingFullscreen { const val x = 1 }\n")
        self.assertEqual(self.changed(before), self.keys("audio"))

    def test_moving_a_class_between_scopes_changes_the_consumer_like_release_1_0_55(self):
        before = self.fingerprints()
        # 1.0.53 -> 1.0.55: ReadingFullscreen moved out of reading.ui into extension, so every
        # plugin that imported it had to be re-sealed. This is the real, intended coupling.
        self.write(CONTRACT, "package com.github.tvbox.osc.mobile.extension\nobject Other\n")
        self.write(MOBILE + "reading/ui/ReadingFullscreen.kt",
                   "package com.github.tvbox.osc.mobile.reading.ui\nobject ReadingFullscreen\n")
        self.write(AUDIO, "package com.github.tvbox.osc.mobile.ext.audio\n"
                          "import com.github.tvbox.osc.mobile.reading.ui.ReadingFullscreen\n"
                          "class AudioPlugin { val r = ReadingFullscreen }\n")
        after = self.fingerprints()
        self.assertNotEqual(after, before)

    def test_dependencies_beyond_one_hop_are_not_inputs(self):
        before = self.fingerprints()
        self.write(MOBILE + "model/Deep.kt", "package com.github.tvbox.osc.mobile.model\nclass Deep { val v = 2 }\n")
        # audio -> ui.Screen -> model.Deep: Deep does not compile into audio, so only ui moves.
        self.assertEqual(self.changed(before), self.keys("ui"))

    def test_assets_and_native_libraries_follow_their_scope(self):
        before = self.fingerprints()
        self.write("app-mobile/src/main/assets/home_themes/theme.json", "{\"a\":1}\n")
        self.assertEqual(self.changed(before), self.keys("ui"))

        before = self.fingerprints()
        self.write("app-mobile/src/main/assets/chaquopy/wheel.json", "{\"b\":1}\n")
        self.assertEqual(self.changed(before), self.keys("python"))

        before = self.fingerprints()
        self.write("app-mobile/src/main/jniLibs/arm64-v8a/libnode.so", b"new node payload")
        self.assertEqual(self.changed(before), {"node/arm64-v8a"})

        before = self.fingerprints()
        self.write("app-mobile/src/main/jniLibs/armeabi-v7a/libquickjs.so", b"new quickjs payload")
        self.assertEqual(self.changed(before), {"quickjs/armeabi-v7a"})

    def test_host_scope_files_are_never_inputs(self):
        inputs = scope_inputs.scope_closures(self.root)
        flat = {path for by_abi in inputs.values() for path in list(by_abi.values())[0]}
        self.assertNotIn(BOOTSTRAP, flat)
        self.assertNotIn(MOBILE + "data/EpisodeReading.kt", flat)
        self.assertNotIn(MOBILE + "node/NodeJsSpiderService.kt", flat)
        self.assertNotIn("app-mobile/build.gradle", flat)

    def test_declared_dependency_files_are_inputs_of_their_scope(self):
        before = self.fingerprints()
        self.write("pyramid/requirements-lock.txt", "ujson==5.13.0\n")
        self.assertEqual(self.changed(before), self.keys("python"))
        before = self.fingerprints()
        self.write("quickjs/build.gradle", "dependencies { api 'x:y:1' }\n")
        self.assertEqual(self.changed(before), self.keys("quickjs"))

    def test_git_ref_matches_working_tree_without_checkout(self):
        before = self.git("status", "--porcelain")
        self.assertEqual(self.fingerprints("HEAD"), self.fingerprints())
        self.assertEqual(self.git("status", "--porcelain"), before)

    def test_historical_inputs_are_independent_of_current_changes(self):
        before = self.fingerprints("HEAD")
        self.write(AUDIO, "package com.github.tvbox.osc.mobile.ext.audio\nclass AudioPlugin { val v = 3 }\n")
        self.assertEqual(self.fingerprints("HEAD"), before)
        self.assertNotEqual(self.fingerprints(), before)

    def test_cli_emits_scheme_and_fingerprints(self):
        output = subprocess.run([sys.executable, str(Path(__file__).with_name("plugin-scope-inputs.py")),
                                 "--root", str(self.root), "--ref", "HEAD"], check=True, stdout=subprocess.PIPE).stdout
        report = json.loads(output)
        self.assertEqual(report["scheme"], scope_inputs.INPUT_SCHEME)
        self.assertEqual({key: entry["fingerprint"] for key, entry in report["plugins"].items()},
                         self.fingerprints("HEAD"))


if __name__ == "__main__":
    unittest.main()
