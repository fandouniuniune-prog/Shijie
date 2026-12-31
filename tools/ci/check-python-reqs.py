"""Check that the pinned Python requirements can actually be installed for Android.

Chaquopy 17 installs `pyramid/requirements-lock.txt` with `--only-binary=:all:`
and `--platform android_<minSdk>_<abi>` (com/chaquo/python/chaquopy/pip_install.py
inside the Gradle plugin), pulling Android wheels from chaquo.com and pure-Python
wheels from PyPI. A pinned version with no usable wheel cannot be resolved at all:
the build dies with ResolutionImpossible -- but only inside
`:pyramid:installUniversalReleasePythonRequirements`, i.e. after the Java half has
compiled. Verify had no opinion about this file, so ujson 6.1.0 passed CI in
minutes and then killed the real build on a developer machine.

Why pip does the deciding instead of this script: the gate has to agree with the
build. Hand-rolled wheel-tag matching already got it wrong once -- `lxml` pulls
`chaquopy-libxml2` / `chaquopy-libxslt`, whose only wheels are tagged
`android_16` / `android_21`, and pip accepts those for an `android_24` target.
So this script builds the same pip invocation Chaquopy builds and lets pip answer.
Its own code only reads the repository: which ABIs, which minSdk, which roots.

It is a resolution check, not a build: nothing is installed (`--dry-run`).
"""
import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / "pyramid" / "requirements-lock.txt"
GRADLE = ROOT / "pyramid" / "build.gradle"
CHAQUO_INDEX = "https://chaquo.com/pypi-13.1"
BUILD_PYTHON_VERSION = "3.10"
BUILD_ABI = "cp310"

# 只有源码包的直接依赖：release.yml 在构建前把 wheel 打进 build/pywheels，pyramid/build.gradle
# 再把这个目录当 --find-links。这里照做一遍，否则解析结果会和真实构建不同（jsonpath 会
# 直接 ResolutionImpossible，因为 Chaquopy 只允许二进制安装）。
SDIST_ONLY = {"jsonpath": "wheel is built into build/pywheels by the release pipeline"}

PIP_TIMEOUT = 900


def parse_target(gradle_text):
    """(min_sdk, [abi, ...]) as pyramid/build.gradle declares them."""
    sdk = re.search(r"minSdk\s+(\d+)", gradle_text)
    abis = re.search(r"abiFilters([^\n]*)", gradle_text)
    if not sdk or not abis:
        raise SystemExit("cannot read minSdk / abiFilters from pyramid/build.gradle")
    found = re.findall(r'"([^"]+)"', abis.group(1))
    if not found:
        raise SystemExit("abiFilters has no quoted ABI names")
    return int(sdk.group(1)), found


def parse_lock(lock_text):
    pinned = {}
    for line in lock_text.splitlines():
        line = line.split("#", 1)[0].strip()
        if "==" not in line:
            continue
        name, version = line.split("==", 1)
        pinned[name.strip()] = version.strip()
    return pinned


def parse_roots(gradle_text):
    """The `install "x"` entries: what Chaquopy is actually asked to install."""
    block = re.search(r"pip\s*\{(.*?)\n\s*\}", gradle_text, re.S)
    if not block:
        raise SystemExit("cannot find the pip { } block in pyramid/build.gradle")
    return re.findall(r"""\binstall\s+['"]([^'"]+)['"]""", block.group(1))


def platform_tag(min_sdk, abi):
    return "android_{}_{}".format(min_sdk, re.sub(r"[-.]", "_", abi))


def build_command(python, platform, lock, wheel_dir, target, roots):
    """The same resolution Chaquopy asks pip for, made explicit about the target."""
    command = [python, "-m", "pip", "install",
               "--dry-run", "--disable-pip-version-check",
               "--only-binary", ":all:", "--no-compile", "--ignore-installed",
               "--target", str(target),
               # Chaquopy 靠「构建解释器恰好是 3.10」来决定这些 tag；这里显式写出来，
               # 免得 runner 上的 3.12 把 cp310 wheel 全部排除，变成一套假阳性。
               "--python-version", BUILD_PYTHON_VERSION,
               "--implementation", "cp", "--abi", BUILD_ABI,
               "--platform", platform,
               "--extra-index-url", CHAQUO_INDEX,
               "--constraint", str(lock)]
    if Path(wheel_dir).is_dir():
        command += ["--find-links", str(wheel_dir)]
    return command + list(roots)


def build_local_wheels(python, pinned, roots, wheel_dir):
    """Mirror the release step that turns sdist-only roots into wheels."""
    for name in sorted(SDIST_ONLY):
        if name not in roots or name not in pinned:
            continue
        requirement = f"{name}=={pinned[name]}"
        print(f"building local wheel: {requirement}")
        result = subprocess.run([python, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
                                 "--no-cache-dir", "--wheel-dir", str(wheel_dir), requirement],
                                capture_output=True, text=True, timeout=PIP_TIMEOUT)
        if result.returncode != 0:
            print(result.stdout[-2000:])
            print(result.stderr[-2000:])
            raise SystemExit(f"cannot build {requirement} into {wheel_dir}\n"
                             "（--no-build-isolation 需要本机已有 setuptools；CI 里由 "
                             "'Install verification dependencies' 钉成与 release.yml 同版）")


def summarise_failure(stdout, stderr):
    """What pip could not resolve, in the order a human wants to read it.

    pip splits the story across both streams: the one-line ERROR lands on stderr,
    while the "The conflict is caused by / The user requested (constraint)
    ujson==6.1.0" detail lands on stdout. A tail of either alone loses the answer.
    """
    headline = [line.strip() for line in stderr.splitlines() if line.startswith("ERROR:")][:2]
    lines = [line.rstrip() for line in stdout.splitlines()]
    start = next((i for i, line in enumerate(lines)
                  if "The conflict is caused by" in line or "Could not find a version" in line
                  or "No matching distribution" in line), None)
    detail = [line.strip() for line in lines[start:start + 8] if line.strip()] if start is not None else []
    if not detail:
        detail = [line.strip() for line in lines[-6:] if line.strip()]
    return headline + detail


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", default=sys.executable, help="interpreter to run pip with")
    parser.add_argument("--lock", type=Path, default=LOCK)
    parser.add_argument("--gradle", type=Path, default=GRADLE)
    args = parser.parse_args()

    min_sdk, abis = parse_target(args.gradle.read_text(encoding="utf-8"))
    pinned = parse_lock(args.lock.read_text(encoding="utf-8"))
    roots = parse_roots(args.gradle.read_text(encoding="utf-8"))
    print(f"target: python {BUILD_PYTHON_VERSION} {BUILD_ABI}, api {min_sdk}, abis {', '.join(abis)}")
    print(f"roots: {', '.join(roots)}")

    unknown = [name for name in roots if name not in pinned]
    if unknown:
        raise SystemExit(f"roots missing from the lock file: {', '.join(unknown)}")

    failures = []
    with tempfile.TemporaryDirectory(prefix="check-python-reqs-") as tmp:
        wheel_dir = Path(tmp) / "pywheels"
        wheel_dir.mkdir()
        build_local_wheels(args.python, pinned, roots, wheel_dir)
        for abi in abis:
            command = build_command(args.python, platform_tag(min_sdk, abi), args.lock.resolve(),
                                    wheel_dir, Path(tmp) / ("install-" + abi), roots)
            result = subprocess.run(command, capture_output=True, text=True, timeout=PIP_TIMEOUT)
            if result.returncode == 0:
                resolved = [line for line in result.stdout.splitlines() if line.startswith("Would install")]
                print(f"ok   {abi}: {resolved[-1].strip() if resolved else 'resolved'}")
                continue
            print(f"FAIL {abi}")
            for line in summarise_failure(result.stdout, result.stderr):
                print(f"       {line}")
            failures.append(abi)

    print()
    if failures:
        print(f"cannot install the lock on: {', '.join(failures)}")
        print("Every pinned version needs a cp310 android_* wheel on chaquo.com/pypi-13.1,")
        print("or a pure-Python wheel. See docs/雷区清单.md R13.")
        return 1
    print(f"lock resolves for all {len(abis)} ABIs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
