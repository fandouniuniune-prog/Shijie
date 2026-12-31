#!/usr/bin/env python3
"""Validate a manual release request before starting expensive builds."""
import os
import re
import json
import urllib.error
import urllib.request
from pathlib import Path


def next_build_number(version, refs):
    pattern = re.compile(rf"refs/tags/v{re.escape(version)}-build\.(\d+)")
    numbers = [int(match.group(1)) for ref in refs if (match := pattern.fullmatch(ref))]
    return max(numbers, default=0) + 1


def default_tag(version, exists, next_serial):
    """Bare tag first: the plugin market only recognises vX.Y.Z, so a -build.N suffix
    would publish a release the market sync silently skips. Only a repeated release of
    the same version falls back to the serial suffix (tags are never overwritten)."""
    tag = f"v{version}"
    if not exists(tag):
        return tag
    return f"v{version}-build.{next_serial()}"


def normalize_requested_tag(tag, version):
    """手填标签必须落成市场能认的形态。

    市场仓的 sync-from-main 只解析 `vX.Y.Z`（以及本仓的 `-build.N` 重发后缀），
    裸 `1.0.55` 这种填法会让 Release 建出来却查不到：市场侧的判定先按
    `releases/tags/v<版本>` 取资产，取不到一律报「未验收」，读起来像验收没过，
    实际是标签形态不对。所以这里把手填的裸版本号补上 v，其余形态直接拒绝。
    同时要求标签里的版本与 versionName 一致：不一致会让发布资产与验收单
    （docs/audit/acceptance-<版本>.json）指向两个版本。
    """
    if re.fullmatch(r"\d+\.\d+\.\d+", tag):
        tag = "v" + tag
    if not re.fullmatch(r"v\d+\.\d+\.\d+(-build\.\d+)?", tag):
        raise SystemExit(
            f"Tag must look like vX.Y.Z (optionally vX.Y.Z-build.N for a same-version republish), got {tag}. "
            "The plugin market sync only recognises that shape and silently skips anything else."
        )
    tag_version = tag.split("-build.")[0][1:]
    if tag_version != version:
        raise SystemExit(
            f"Tag version {tag_version} does not match versionName {version}. "
            "Bump app-mobile/build.gradle before publishing, or fix the tag."
        )
    return tag


def api_get(url, token):
    request = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def tag_exists(tag, token):
    endpoint = f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}/git/ref/tags/{tag}"
    try:
        with urllib.request.urlopen(urllib.request.Request(endpoint, headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }), timeout=30):
            return True
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return False
        raise SystemExit(f"Unable to check existing tags: GitHub HTTP {error.code}") from None


def main():
    version = re.search(r"versionName\s+['\"]([^'\"]+)['\"]", Path("app-mobile/build.gradle").read_text(encoding="utf-8")).group(1)
    token = os.environ["GH_TOKEN"]
    tag = os.environ.get("RELEASE_TAG", "").strip()
    if tag:
        tag = normalize_requested_tag(tag, version)
        if tag_exists(tag, token):
            raise SystemExit(f"Tag {tag} already exists. Choose a new tag; published versions are never overwritten.")
    else:
        def next_serial():
            refs_url = f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}/git/matching-refs/tags/v{version}-build."
            refs = api_get(refs_url, token)
            return next_build_number(version, (item['ref'] for item in refs))

        tag = default_tag(version, lambda candidate: tag_exists(candidate, token), next_serial)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"tag={tag}\n")
    print(f"Building one universal mobile host APK with separately installable runtime plugins for {tag}")


if __name__ == "__main__":
    main()
