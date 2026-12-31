#!/usr/bin/env python3
"""Source identities for the non-player plugin scopes (ui, node, python, quickjs, java, extensions).

Every plugin scope is built from its own sources plus the whole repository sources they
reference, and from the assets/native files it carries. A scope's inputs do not include
the host's own code, the app version or another plugin's classes: that is what lets a
plugin keep its published package (and its version number) while the host is bumped.

Scope assignment mirrors SealMobileApk.classCapability in tools/mobile-protection.gradle
for every class that is not a playback engine (media3/ijk are covered by plugin-inputs.py,
which follows their own import closures). Keep the two in step when a class moves.
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re

INPUT_SCHEME = "plugin-scope-inputs-v1"

MOBILE = "app-mobile/src/main/java/com/github/tvbox/osc/mobile/"


def _inputs_module():
    spec = importlib.util.spec_from_file_location("plugin_inputs", Path(__file__).with_name("plugin-inputs.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


inputs = _inputs_module()
ABIS = inputs.ABIS

# Assets and native libraries a scope carries, by where they live in the APK.
ASSET_PREFIXES = (("chaquopy/", "python"), ("js/", "quickjs"), ("nodejs/", "node"))
LIBRARY_PATTERNS = (
    ("python", re.compile(r"lib(?:python3\d*|chaquopy[^/]*|crypto_python|ssl_python|sqlite3_python"
                          r"|crypto_chaquopy|ssl_chaquopy|sqlite3_chaquopy)\.so")),
    ("quickjs", re.compile(r"libquickjs[^/]*\.so")),
    ("node", re.compile(r"libnode[^/]*\.so")),
)
# Modules whose build declarations are inputs of a scope (never app-mobile: it carries the version).
MODULE_OF_SCOPE = {"python": ("pyramid",), "quickjs": ("quickjs",)}


def scope_of(package, name):
    """Mirror the non-playback cases of SealMobileApk.classCapability."""
    qualified = package + "." + name
    if qualified.startswith(("com.github.tvbox.osc.mobile.plugins.BuiltinMobileUiPlugin",)):
        return "ui"
    if qualified.startswith("com.github.tvbox.osc.mobile.plugins."):
        return "host"
    if qualified.startswith("com.github.tvbox.osc.mobile.ui.theme."):
        return "host"
    if qualified.startswith("com.github.tvbox.osc.mobile.extension."):
        return "host"
    if qualified.startswith("com.github.tvbox.osc.mobile.node.projects.api."):
        return "host"
    if qualified.startswith(("com.github.tvbox.osc.mobile.security.", "com.github.tvbox.osc.mobile.bootstrap.",
                             "com.github.tvbox.osc.mobile.MainActivity", "com.github.tvbox.osc.mobile.MobileApp",
                             "com.github.tvbox.osc.mobile.BuildConfig")):
        return "host"
    if qualified.startswith(("com.github.tvbox.osc.mobile.node.NodeJsSpiderService",
                             "com.github.tvbox.osc.mobile.node.NodePlugin",
                             "com.github.tvbox.osc.mobile.node.NodeServiceState",
                             "com.github.tvbox.osc.mobile.node.NodePhase")):
        return "host"
    if qualified.startswith(("com.github.tvbox.osc.mobile.node.NodeJsApi",
                             "com.github.tvbox.osc.mobile.node.NodeUiEvents",
                             "com.github.tvbox.osc.mobile.node.NodeSpiderRegistry",
                             "com.github.tvbox.osc.mobile.node.NodeConfigNavigation")):
        return "ui"
    if qualified.startswith("com.github.tvbox.osc.mobile.node."):
        return "node"
    extension = re.match(r"com\.github\.tvbox\.osc\.mobile\.ext\.([a-z][a-z0-9]{0,39})\.", qualified)
    if extension:
        return extension.group(1)
    if qualified == "com.github.tvbox.osc.mobile.R$font":
        return "ui"
    if qualified == "com.github.tvbox.osc.mobile.R" or qualified.startswith("com.github.tvbox.osc.mobile.R$"):
        return "host"
    if qualified == "com.github.tvbox.osc.mobile.reading.data.ReadingSource" or qualified.startswith((
            "com.github.tvbox.osc.mobile.data.EpisodeReading", "com.github.tvbox.osc.mobile.data.ReadingPosition",
            "com.github.tvbox.osc.mobile.data.ReadingResponse")):
        return "host"
    if qualified.startswith(("com.chaquo.", "com.undcover.freedom.pyramid.")) or qualified == "com.github.catvod.crawler.pyLoader":
        return "python"
    if qualified.startswith(("com.whl.quickjs.", "com.github.catvod.crawler.js.")) or qualified == "com.github.catvod.crawler.JsLoader":
        return "quickjs"
    if qualified.startswith(("com.github.catvod.crawler.JarLoader", "com.github.catvod.crawler.ProtectedInitJar")):
        return "java"
    if qualified.startswith("com.github.tvbox.osc.mobile."):
        return "ui"
    return "host"


def scope_files(snapshot):
    """Repository files that belong to a scope by location, not by the classes they declare."""
    result = {}
    for path in snapshot.paths:
        if path.startswith("app-mobile/src/main/assets/"):
            relative = path[len("app-mobile/src/main/assets/"):]
            scope = next((owner for prefix, owner in ASSET_PREFIXES if relative.startswith(prefix)), "ui")
            result.setdefault(scope, set()).add(path)
            continue
        if "/jniLibs/" in path:
            library = Path(path).name
            for scope, pattern in LIBRARY_PATTERNS:
                if pattern.fullmatch(library):
                    result.setdefault(scope, set()).add(path)
                    break
        for scope, modules in MODULE_OF_SCOPE.items():
            if any(path.startswith(module + "/") for module in modules):
                result.setdefault(scope, set()).add(path)
    return result


def scope_closures(root, ref=None):
    """Return {scope: {repository-relative input: stable digest}} for every non-player scope."""
    snapshot = inputs.Snapshot(root, ref)
    sources, graph = inputs.source_graph(snapshot)
    seeds = {}
    for path, (package, names, _) in sources.items():
        for name in names:
            scope = scope_of(package, name)
            if scope != "host":
                seeds.setdefault(scope, set()).add(path)
    located = scope_files(snapshot)
    result = {}
    for scope in sorted(set(seeds) | set(located)):
        selected = inputs.closure(graph, seeds.get(scope, set()), depth=1) | located.get(scope, set())
        if not selected:
            continue
        # Compiler and dependency selection is shared; app versions, the app module's own
        # build file (it carries versionCode) and other scopes' declarations are not.
        for path in ("build.gradle", "settings.gradle", "gradle/wrapper/gradle-wrapper.properties"):
            if path in snapshot.paths:
                selected.add(path)
        for module in MODULE_OF_SCOPE.get(scope, ()):
            for path in (module + "/build.gradle", module + "/requirements-lock.txt"):
                if path in snapshot.paths:
                    selected.add(path)
        snapshot.preload(path for path in selected
                         if Path(path).suffix.lower() in inputs.TEXT_SUFFIXES or Path(path).name == "CMakeLists.txt")
        by_abi = {}
        for abi in ABIS:
            by_abi[abi] = {path: snapshot.digest(path, abi) for path in sorted(selected) if inputs.same_abi(path, abi)}
        result[scope] = by_abi
    return result


def fingerprint_scopes(root, ref=None):
    """Return {scope/abi: fingerprint}; a scope without sources is simply absent."""
    fingerprints = {}
    for scope, by_abi in scope_closures(root, ref).items():
        for abi, files in by_abi.items():
            fingerprints[f"{scope}/{abi}"] = hashlib.sha256(
                json.dumps({"scheme": INPUT_SCHEME, "scope": scope, "abi": abi, "inputs": files},
                           sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return fingerprints


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--ref", help="Read an existing Git revision without checking it out")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--include-inputs", action="store_true")
    args = parser.parse_args()
    closures = scope_closures(args.root, args.ref)
    plugins = {}
    for scope, by_abi in sorted(closures.items()):
        for abi, files in sorted(by_abi.items()):
            fingerprint = hashlib.sha256(
                json.dumps({"scheme": INPUT_SCHEME, "scope": scope, "abi": abi, "inputs": files},
                           sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            entry = {"fingerprint": fingerprint, "inputCount": len(files)}
            if args.include_inputs:
                entry["inputs"] = files
            plugins[f"{scope}/{abi}"] = entry
    encoded = json.dumps({"scheme": INPUT_SCHEME, "plugins": plugins}, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding="utf-8")
    else:
        print(encoded, end="")


if __name__ == "__main__":
    main()
