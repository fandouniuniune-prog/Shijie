"""Historical plugin regression, modelled on upstream tools/ci/verify-upgrade.py.

A host release must still load the oldest published build of every plugin, not
just the version it is publishing. The release gate in mobile-release.py only
covers the previous release set, so a dependency bump can silently break
packages that are years old and still sitting on users' devices.

Packages that genuinely cannot load are tolerated only when they are listed in
tools/plugin-api/known-incompatible.json together with the reason. The list is
checked in both directions: a new failure fails the run, and an entry that
starts passing again is reported so it can be deleted instead of rotting.
"""
import argparse
import json
import os
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

OWNER = "fandouniuniune-prog"
REPO = "Shijie-market"
API = "https://api.github.com"
TOOLS = Path(__file__).resolve().parent
ABIS = ("arm64-v8a", "armeabi-v7a")
ATTEMPTS = 4
REQUEST_TIMEOUT = 300


def load_tool(name):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), TOOLS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def api(path):
    request = urllib.request.Request(API + path, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "shijie-verify-upgrade",
        **({"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}"} if os.environ.get("GITHUB_TOKEN") else {}),
    })
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read())


def release_assets():
    assets = []
    page = 1
    while True:
        batch = api(f"/repos/{OWNER}/{REPO}/releases?per_page=100&page={page}")
        if not batch:
            return assets
        for release in batch:
            tag = release["tag_name"]
            for asset in release["assets"]:
                if asset["name"].endswith(".koreplugin"):
                    assets.append({
                        "tag": tag,
                        "version": tag.removeprefix("market-"),
                        "name": asset["name"],
                        "size": asset["size"],
                        "url": asset["browser_download_url"],
                    })
        page += 1


def oldest_per_key(assets):
    """One package per (plugin, ABI): the earliest published build of each."""
    groups = {}
    for asset in assets:
        stem = asset["name"].removesuffix(".koreplugin")
        for abi in ABIS:
            if stem.endswith("-" + abi):
                key = (stem.removesuffix("-" + abi), abi)
                groups.setdefault(key, []).append(asset)
                break
    picked = {}
    for key, rows in groups.items():
        rows.sort(key=lambda row: [int(part) for part in row["version"].split(".")])
        picked[key] = rows[0]
    return picked


def _gh_download(row, parent, errors):
    """CLI fallback for networks where urllib cannot reach the release CDN."""
    try:
        result = subprocess.run([os.environ.get("GH_BIN", "gh"), "release", "download", row["tag"],
                                 "--repo", f"{OWNER}/{REPO}", "--pattern", row["name"],
                                 "-D", str(parent), "--clobber"],
                                capture_output=True, text=True, timeout=180)
    except (subprocess.TimeoutExpired, OSError) as error:
        errors.append(f"gh: {error}")
        return
    if result.returncode != 0:
        errors.append(f"gh: {result.stderr.strip()[:160]}")


def download(row, cache):
    """Fetch one package, retrying before giving up.

    The release CDN is the flakiest link in this gate: a single reset mid-body
    used to surface as DOWNLOAD-FAIL, which reads like a compatibility verdict
    but is only weather. Four attempts is cheap next to a false alarm, and each
    attempt falls back to the CLI, which uses a different transport.
    """
    target = cache / row["tag"] / row["name"]
    if target.is_file() and target.stat().st_size == row["size"]:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    errors = []
    for _ in range(ATTEMPTS):
        if target.is_file():
            target.unlink()
        try:
            request = urllib.request.Request(row["url"], headers={"User-Agent": "shijie-verify-upgrade"})
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                target.write_bytes(response.read())
        except Exception as error:  # local runs cannot reach the CDN; CI can
            errors.append(f"urllib: {error}")
            _gh_download(row, target.parent, errors)
        if target.is_file():
            if target.stat().st_size == row["size"]:
                return target
            errors.append(f"size {target.stat().st_size} != {row['size']}")
    raise RuntimeError(f"cannot download {row['name']} after {ATTEMPTS} attempts: "
                       + " | ".join(errors[-3:]))


def load_allowlist(path):
    if not path.is_file():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {(entry["plugin"], entry["abi"]): entry for entry in payload.get("incompatible", [])}


def classify(outcomes, allow):
    """Split check results into new failures, tolerated ones and stale entries.

    outcomes: {(plugin, abi): (version, error or None)}

    An allowlist entry only covers the exact version it was recorded for. If the
    inventory moves to another version the entry no longer describes anything,
    and is reported as stale rather than silently covering a different package.
    """
    failed, tolerated, stale = [], [], []
    for key in sorted(outcomes):
        version, error = outcomes[key]
        label = f"{key[0]}/{key[1]} {version}"
        entry = allow.get(key)
        if entry is not None and entry.get("version") != version:
            stale.append(f"{label} (allowlist records {entry.get('version')})")
            entry = None
        if error is None:
            if entry is not None:
                stale.append(label)
        elif entry is None:
            failed.append((label, error))
        else:
            tolerated.append(label)
    return failed, tolerated, stale


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, type=Path, help="APK being released")
    parser.add_argument("--cache", type=Path, default=Path(".verify-upgrade-cache"))
    parser.add_argument("--allowlist", type=Path,
                        default=TOOLS.parent / "plugin-api/known-incompatible.json")
    parser.add_argument("--list-only", action="store_true", help="show what would be checked")
    args = parser.parse_args()

    verify = load_tool("verify-protection")
    with zipfile.ZipFile(args.host) as archive:
        host = json.loads(archive.read("assets/koreplay/protection.json"))
    print(f"host {host['releaseVersion']}  apis {host['pluginSystem']['apis']}")

    # The catalog's plugin list is the completeness anchor: every plugin it
    # lists must have at least one package in the inventory.
    raw = urllib.request.urlopen(urllib.request.Request(
        f"https://raw.githubusercontent.com/{OWNER}/{REPO}/main/catalog.json",
        headers={"User-Agent": "shijie-verify-upgrade"}), timeout=60).read()
    catalog = json.loads(raw)
    plugins = [entry["id"] for entry in catalog["entries"] if entry.get("kind") != "host"]
    print(f"market catalog lists {len(plugins)} plugins")

    picked = oldest_per_key(release_assets())
    if args.list_only:
        for (plugin, abi), row in sorted(picked.items()):
            print(f"  {plugin:14s} {abi:12s} {row['version']} {row['size'] / 1048576:5.1f}MB")
        return 0

    covered = {plugin for plugin, _ in picked}
    absent = [plugin for plugin in plugins if plugin not in covered]
    if absent:
        raise SystemExit(f"Incomplete upgrade inventory, no package for: {', '.join(absent)}")

    allow = load_allowlist(args.allowlist)
    certificate = host["signerSha256"]
    outcomes = {}
    for key in sorted(picked):
        row = picked[key]
        try:
            path = download(row, args.cache)
        except RuntimeError as error:
            # A missing package is not a compatibility verdict: the gate is
            # incomplete, so it fails, but it is reported apart from real breaks.
            outcomes[key] = (row["version"], f"DOWNLOAD-FAIL {error}")
            continue
        try:
            plugin = verify.verify_plugin_package(path, certificate)
            verify.check_plugin_compatibility(plugin, host)
            outcomes[key] = (row["version"], None)
        except ValueError as error:
            outcomes[key] = (row["version"], str(error))

    failed, tolerated, stale = classify(outcomes, allow)
    tolerated_set = set(tolerated)
    failed_labels = {label for label, _ in failed}
    for key in sorted(picked):
        label = f"{key[0]}/{key[1]} {picked[key]['version']}"
        error = outcomes[key][1]
        if error and error.startswith("DOWNLOAD-FAIL"):
            print(f"missing   {label}")
        elif label in failed_labels:
            print(f"FAIL      {label}")
        elif label in tolerated_set:
            print(f"known     {label}")
        else:
            print(f"ok        {label}")

    print()
    if tolerated:
        print(f"tolerated by {args.allowlist.name}: {len(tolerated)}")
    if stale:
        print("allowlist entries that now pass, delete them:")
        for label in stale:
            print(f"  {label}")
    if failed:
        print(f"new incompatibilities: {len(failed)}")
        for label, error in failed:
            print(f"  {label}: {error}")
        return 1
    if stale:
        print("stale allowlist entries must be removed")
        return 1
    print(f"all {len(picked)} oldest builds load on host {host['releaseVersion']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
