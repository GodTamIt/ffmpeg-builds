#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The repository's tooling, standard library only, so any runner can use it.

  ffb.py inputs                      hash of everything that decides a build
  ffb.py field KEY                   a top-level value from ffmpeg.toml
  ffb.py targets                     JSON: every target and how it builds
  ffb.py verify TARGET DIR           fail unless DIR's ffmpeg has what TARGET needs
  ffb.py source DIR REF              write DIR/SOURCE.txt, naming this repo at REF
  ffb.py manifest TAG REVISION DIR   write DIR/manifest.toml for DIR's archives
  ffb.py plan                        find the release built from these inputs
  ffb.py notes                       a release's notes, in Markdown
  ffb.py check-version               fail unless `version` is `commit`'s release
  ffb.py updates [NAME...]           JSON: tracked components off their newest release
  ffb.py apply NAME                  move NAME's pin to its newest release

`plan` reads GH_TOKEN for the GitHub API and writes GITHUB_OUTPUT when set.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = os.environ.get("GITHUB_REPOSITORY", "GodTamIt/ffmpeg-builds")
SCRIPTS = ROOT / "pipeline" / "scripts.d"

# What decides a build. ffmpeg.toml counts only for what it builds: its feature
# lists are what `verify` checks, and changing them needs no new build.
INPUTS = [
    "build.sh",
    "build-images.sh",
    "build-macos.sh",
    "pipeline/addins",
    "pipeline/images",
    "pipeline/scripts.d",
    "pipeline/util",
    "pipeline/variants",
    "pipeline/download.sh",
    "pipeline/generate.sh",
]
FEATURE_LISTS = ("encoders", "decoders", "filters", "muxers", "demuxers", "protocols")


def die(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def config() -> dict:
    return tomllib.loads((ROOT / "ffmpeg.toml").read_text())


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def inputs() -> str:
    entries = []
    for name in INPUTS:
        path = ROOT / name
        files = sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
        entries += [(f.relative_to(ROOT).as_posix(), sha256_file(f)) for f in files]
    built = config()
    built.pop("required", None)
    for target in built.get("targets", {}).values():
        for key in FEATURE_LISTS:
            target.pop(key, None)
    entries.append(("ffmpeg.toml", hashlib.sha256(json.dumps(built, sort_keys=True).encode()).hexdigest()))
    digest = hashlib.sha256()
    for path, file_digest in sorted(entries):
        digest.update(f"{path}\0{file_digest}\n".encode())
    return digest.hexdigest()


# --- verify -------------------------------------------------------------------


def listed(ffmpeg: Path, flag: str) -> set[str]:
    out = subprocess.run([str(ffmpeg), "-hide_banner", flag], capture_output=True, text=True, check=True).stdout
    names = set()
    for line in out.splitlines():
        words = line.split()
        if flag == "-protocols":
            # A heading, then one bare name a line.
            if len(words) == 1 and not words[0].endswith(":"):
                names.add(words[0])
        elif len(words) >= 2:
            # Flags then a name; muxers and demuxers list comma-separated aliases.
            names.update(words[1].split(","))
    return names


def verify(target: str, directory: str) -> None:
    cfg = config()
    if target not in cfg["targets"]:
        die(f"no target {target} (have {', '.join(cfg['targets'])})")
    exe = "ffmpeg.exe" if target.startswith("windows") else "ffmpeg"
    ffmpeg = Path(directory) / "bin" / exe
    missing = []
    for kind in FEATURE_LISTS:
        want = cfg["required"].get(kind, []) + cfg["targets"][target].get(kind, [])
        if not want:
            continue
        have = listed(ffmpeg, f"-{kind}")
        missing += [f"{kind[:-1]} {name}" for name in want if name not in have]
    if missing:
        die(f"{ffmpeg} lacks {', '.join(missing)}")
    print(f"==> {ffmpeg} has everything {target} needs")


# --- source -------------------------------------------------------------------


def pins() -> list[tuple[str, str, str]]:
    """Every (name, repository, revision) a dependency script fetches."""
    found = []
    for script in sorted(SCRIPTS.rglob("*.sh"), key=lambda p: p.name):
        name = script.stem.split("-", 1)[-1]
        values = dict(re.findall(r'^SCRIPT_([A-Z0-9]+)="(.*)"$', script.read_text(), re.M))
        for key, repo in values.items():
            if not key.startswith("REPO"):
                continue
            suffix = key[len("REPO"):]
            revision = values.get(f"COMMIT{suffix}") or values.get(f"REV{suffix}")
            if not revision:
                die(f"{script} pins no revision of {repo}")
            found.append((name, repo, revision))
    return found


def source(directory: str, ref: str) -> None:
    cfg = config()
    listing = pins()
    width = max(len(name) for name, _, _ in listing)
    lines = "".join(f"  {name:{width}}  {repo}  {rev}\n" for name, repo, rev in listing)
    text = f"""\
The source of the FFmpeg in this directory, under the GPL-3.0 (LICENSE.txt).

FFmpeg, at the commit it was built from:
  https://github.com/FFmpeg/FFmpeg/tree/{cfg['commit']}

The scripts and patches that built it, and each library's pin:
  https://github.com/{REPO}/tree/{ref}

Every library those scripts can build in, at the revision they fetch:
{lines}"""
    (Path(directory) / "SOURCE.txt").write_text(text)


# --- releases -----------------------------------------------------------------


def archive_name(tag: str, target: str) -> str:
    extension = "zip" if target.startswith("windows") else "tar.zst"
    return f"ffmpeg-{tag}-{target}.{extension}"


def manifest(tag: str, revision: str, directory: str) -> None:
    cfg = config()
    out = [
        "# What this release built, for consumers to pin: copy it, and fetch each",
        "# archive by its url, checking its sha256.",
        f'version = "{cfg["version"]}"',
        f"revision = {int(revision)}",
        f'tag = "{tag}"',
        f'commit = "{cfg["commit"]}"',
        f'inputs = "{inputs()}"',
        f'source = "https://github.com/{REPO}/tree/{tag}"',
        "",
    ]
    for target in cfg["targets"]:
        archive = Path(directory) / archive_name(tag, target)
        if not archive.is_file():
            die(f"no archive for {target}: {archive}")
        out += [
            f"[targets.{target}]",
            f'url = "https://github.com/{REPO}/releases/download/{tag}/{archive.name}"',
            f'sha256 = "{sha256_file(archive)}"',
            "",
        ]
    out.append("[components]")
    out += [f'"{key}" = "{rev}"' for key, rev in components().items()]
    text = "\n".join(out) + "\n"
    tomllib.loads(text)  # what consumers will parse
    (Path(directory) / "manifest.toml").write_text(text)


def components() -> dict[str, str]:
    """Each pin under a key of its own: the script's name, or for a script's
    second repository (gnulib beside libiconv), `name/<repository>`. A library
    built by two scripts at one revision is listed once."""
    found: dict[str, str] = {}
    for name, repo, rev in pins():
        key = name
        if found.get(key, rev) != rev:
            key = f"{name}/{repo.rstrip('/').rsplit('/', 1)[-1].removesuffix('.git')}"
        if found.get(key, rev) != rev:
            die(f"two pins of {key}: {found[key]} and {rev}")
        found[key] = rev
    return found


def github(path: str) -> list:
    results, url = [], f"https://api.github.com/repos/{REPO}/{path}"
    while url:
        request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json"})
        if token := os.environ.get("GH_TOKEN"):
            request.add_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(request) as response:
            results += json.load(response)
            links = response.headers.get("Link", "")
            match = re.search(r'<([^>]+)>; rel="next"', links)
            url = match.group(1) if match else None
    return results


def plan() -> None:
    cfg, digest = config(), inputs()
    releases = github("releases?per_page=100")
    built = next((r for r in releases if f"inputs: {digest}" in (r.get("body") or "").splitlines()), None)
    if built:
        state, tag = "published", built["tag_name"]
    else:
        prefix = f"{cfg['version']}-r"
        revisions = [int(r["tag_name"][len(prefix):]) for r in releases
                     if r["tag_name"].startswith(prefix) and r["tag_name"][len(prefix):].isdigit()]
        state, tag = "none", f"{prefix}{max(revisions, default=0) + 1}"
    print(f"==> inputs {digest}: {state} as {tag}")
    outputs = {"inputs": digest, "state": state, "tag": tag, "revision": tag.rsplit("-r", 1)[1]}
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a") as file:
            file.writelines(f"{key}={value}\n" for key, value in outputs.items())


def notes() -> None:
    cfg, policies = config(), tracked()
    by_script = {script: name for name, policy in policies.items() for script in policy.get("scripts", [])}
    rows = [("FFmpeg", f"{cfg['version']} (`{cfg['commit'][:12]}`)")]
    for script in sorted(SCRIPTS.rglob("*.sh"), key=lambda p: p.name):
        values = dict(re.findall(r'^SCRIPT_([A-Z0-9]+)="(.*)"$', script.read_text(), re.M))
        if "REPO" not in values:
            continue
        revision = values.get("COMMIT") or values.get("REV", "")
        name = script.stem.split("-", 1)[-1]
        tracked_as = by_script.get(script.relative_to(SCRIPTS).as_posix())
        label = revision if not re.fullmatch(r"[0-9a-f]{40}", revision) else f"`{revision[:12]}`"
        if tracked_as:
            releases = releases_of(values["REPO"], policies[tracked_as]["tags"])
            label = next((t for t, (c, _) in releases.items() if revision in (t, c)), label)
        if (name, label) not in rows:
            rows.append((name, label))
    table = "\n".join(f"| {name} | {version} |" for name, version in rows)
    print(f"""\
FFmpeg {cfg['version']} for Linux (x86_64, arm64, glibc 2.28 or newer), Windows (x86_64) and macOS (Apple Silicon), GPL-3.0. NVENC needs Nvidia driver 530.41 or newer (Windows 531.61).

Pin `manifest.toml`: it names each archive's URL and sha256. Each archive holds one `ffmpeg/` directory with `bin/`, `lib/`, the license and `SOURCE.txt`, which says where every part's source is.

| Component | Version |
| --- | --- |
{table}

inputs: {inputs()}""")


# --- versions -----------------------------------------------------------------


def version_of(tag: str, pattern: str) -> tuple[int, ...] | None:
    match = re.fullmatch(pattern, tag)
    if not match:
        return None
    return tuple(int(n) for n in re.findall(r"\d+", match.group(1)))


def check_version() -> None:
    """`version` must be the newest n<version> release at or before `commit`."""
    cfg = config()
    major_minor = re.escape(".".join(cfg["version"].split(".")[:2]))
    repo = "https://github.com/FFmpeg/FFmpeg.git"
    releases = releases_of(repo, rf"n({major_minor}(?:\.\d+)?)")
    work = tempfile.mkdtemp()
    git = ["git", "-C", work]
    subprocess.run(["git", "init", "-q", work], check=True)
    subprocess.run(git + ["fetch", "-q", "--filter=tree:0", repo, cfg["commit"],
                          *(f"refs/tags/{t}:refs/tags/{t}" for t in releases)], check=True)
    reached = [(v, t) for t, (_, v) in releases.items()
               if subprocess.run(git + ["merge-base", "--is-ancestor", t, cfg["commit"]]).returncode == 0]
    found = max(reached)[1] if reached else None
    if found != f"n{cfg['version']}":
        die(f"ffmpeg.toml says version {cfg['version']}, but {cfg['commit']} is on or past {found or 'no release'}")
    print(f"==> {cfg['commit']} is on or past {found}")


def tracked() -> dict:
    return tomllib.loads((ROOT / "updates.toml").read_text())


def releases_of(repo: str, pattern: str) -> dict[str, tuple[str, tuple[int, ...]]]:
    """Every tag of `repo` matching `pattern`, as {tag: (commit, version)}."""
    refs = subprocess.run(["git", "ls-remote", "--tags", repo], capture_output=True, text=True, check=True).stdout
    found: dict[str, tuple[str, tuple[int, ...]]] = {}
    for line in refs.splitlines():
        commit, ref = line.split("\t")
        name = ref.removeprefix("refs/tags/")
        peeled = name.endswith("^{}")
        name = name.removesuffix("^{}")
        version = version_of(name, pattern)
        # An annotated tag's own line names the tag object; its ^{} line, the commit.
        if version is not None and (peeled or name not in found):
            found[name] = (commit, version)
    return found


def pin_files(name: str, policy: dict) -> list[Path]:
    if name == "ffmpeg":
        return [ROOT / "ffmpeg.toml"]
    return [SCRIPTS / script for script in policy["scripts"]]


def pinned(name: str, policy: dict) -> tuple[str, str]:
    """The (repository, revision) a tracked component is pinned at."""
    if name == "ffmpeg":
        return "https://github.com/FFmpeg/FFmpeg.git", config()["commit"]
    values = dict(re.findall(r'^SCRIPT_([A-Z0-9]+)="(.*)"$', pin_files(name, policy)[0].read_text(), re.M))
    return values["REPO"], values["COMMIT"]


def pending(names: list[str] | None = None) -> list[dict]:
    """Tracked components not on their newest release. A pin that isn't on a
    release at all moves to the newest one, since tracked pins are releases."""
    found = []
    for name, policy in tracked().items():
        if names and name not in names:
            continue
        repo, revision = pinned(name, policy)
        releases = releases_of(repo, policy["tags"])
        if not releases:
            die(f"{name}: no tag of {repo} matches {policy['tags']}")
        newest = max(releases, key=lambda tag: releases[tag][1])
        current = next((t for t, (c, _) in releases.items() if revision in (t, c)), None)
        if current and releases[current][1] >= releases[newest][1]:
            print(f"==> {name}: {current} is the newest release", file=sys.stderr)
            continue
        print(f"==> {name}: {current or revision[:12]} -> {newest}", file=sys.stderr)
        found.append({"name": name, "mode": policy["mode"], "from": current or revision, "to": newest,
                      "commit": releases[newest][0], "repo": repo})
    return found


def apply(name: str) -> None:
    policy = tracked()[name]
    update = next(iter(pending([name])), None)
    if not update:
        die(f"{name} is already on its newest release")
    for path in pin_files(name, policy):
        text = path.read_text()
        if name == "ffmpeg":
            version = ".".join(str(n) for n in version_of(update["to"], policy["tags"]))
            text = re.sub(r'^commit = ".*"$', f'commit = "{update["commit"]}"', text, count=1, flags=re.M)
            text = re.sub(r'^version = ".*"$', f'version = "{version}"', text, count=1, flags=re.M)
        else:
            text = re.sub(r'^SCRIPT_COMMIT=".*"$', f'SCRIPT_COMMIT="{update["commit"]}"', text, count=1, flags=re.M)
        path.write_text(text)
    print(json.dumps(update))


def main() -> None:
    args = sys.argv[1:]
    match args:
        case ["inputs"]:
            print(inputs())
        case ["field", key]:
            print(config()[key])
        case ["targets"]:
            print(json.dumps(config()["targets"]))
        case ["verify", target, directory]:
            verify(target, directory)
        case ["source", directory, ref]:
            source(directory, ref)
        case ["manifest", tag, revision, directory]:
            manifest(tag, revision, directory)
        case ["plan"]:
            plan()
        case ["notes"]:
            notes()
        case ["check-version"]:
            check_version()
        case ["updates", *names]:
            print(json.dumps(pending(names)))
        case ["apply", name]:
            apply(name)
        case _:
            print(__doc__, file=sys.stderr)
            sys.exit(2)


if __name__ == "__main__":
    main()
