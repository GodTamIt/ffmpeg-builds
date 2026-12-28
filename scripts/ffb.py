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

The SDK (sdk.toml, sdk/) has its own:

  ffb.py sdk-inputs                  hash of everything that decides an SDK build
  ffb.py sdk-field KEY               a value from sdk.toml, dotted (toolchain.xcode)
  ffb.py sdk-targets                 JSON: every SDK slice and where it builds
  ffb.py sdk-stage TARGET STAGE DEPS OUT
                                     assemble a slice from FFmpeg's install in STAGE
                                     and the libraries in DEPS it links
  ffb.py sdk-verify TARGET DIR       fail unless DIR's slice has what TARGET needs
  ffb.py sdk-source DIR REF          write DIR/SOURCE.txt for a slice
  ffb.py sdk-manifest TAG REVISION DIR
  ffb.py sdk-plan
  ffb.py sdk-notes

`plan` and `sdk-plan` read GH_TOKEN for the GitHub API and write GITHUB_OUTPUT when set.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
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


def hash_inputs(names: list[str], tables: dict[str, dict]) -> str:
    """Files (or directories) by content, and parsed TOML tables by value."""
    entries = []
    for name in names:
        path = ROOT / name
        files = sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
        entries += [(f.relative_to(ROOT).as_posix(), sha256_file(f)) for f in files]
    for name, table in tables.items():
        entries.append((name, hashlib.sha256(json.dumps(table, sort_keys=True).encode()).hexdigest()))
    digest = hashlib.sha256()
    for path, file_digest in sorted(entries):
        digest.update(f"{path}\0{file_digest}\n".encode())
    return digest.hexdigest()


def inputs() -> str:
    built = config()
    built.pop("required", None)
    for target in built.get("targets", {}).values():
        for key in FEATURE_LISTS:
            target.pop(key, None)
    return hash_inputs(INPUTS, {"ffmpeg.toml": built})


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


def plan(marker: str = "inputs", digest: str | None = None, prefix: str | None = None) -> None:
    """Find the release whose notes end `<marker>: <digest>`, or name the next one."""
    cfg = config()
    digest = digest or inputs()
    prefix = prefix or f"{cfg['version']}-r"
    releases = github("releases?per_page=100")
    built = next((r for r in releases if f"{marker}: {digest}" in (r.get("body") or "").splitlines()), None)
    if built:
        state, tag = "published", built["tag_name"]
    else:
        revisions = [int(r["tag_name"][len(prefix):]) for r in releases
                     if r["tag_name"].startswith(prefix) and r["tag_name"][len(prefix):].isdigit()]
        state, tag = "none", f"{prefix}{max(revisions, default=0) + 1}"
    print(f"==> {marker} {digest}: {state} as {tag}")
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
            releases = releases_of(repositories(values), policies[tracked_as]["tags"])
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
    releases = releases_of([repo], rf"n({major_minor}(?:\.\d+)?)")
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


def repositories(values: dict[str, str]) -> list[str]:
    """Where a script's source is: its repository, then its mirror if it names one."""
    return [values[key] for key in ("REPO", "MIRROR") if key in values]


def list_tags(repos: list[str]) -> str:
    """`git ls-remote --tags` of the first of a repository's mirrors that answers."""
    for repo in repos:
        try:
            return subprocess.run(["git", "ls-remote", "--tags", repo], capture_output=True, text=True, check=True,
                                  timeout=60).stdout
        except subprocess.CalledProcessError as error:
            print(f"==> {repo}: {error.stderr.strip()}", file=sys.stderr)
        except subprocess.TimeoutExpired:
            print(f"==> {repo}: no answer in 60 s", file=sys.stderr)
    raise ConnectionError(f"couldn't list the tags of {', '.join(repos)}")


def releases_of(repos: list[str], pattern: str) -> dict[str, tuple[str, tuple[int, ...]]]:
    """Every tag matching `pattern`, as {tag: (commit, version)}, from the first of `repos` that answers."""
    refs = list_tags(repos)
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


def pinned(name: str, policy: dict) -> tuple[list[str], str]:
    """The (repository and its mirror, revision) a tracked component is pinned at."""
    if name == "ffmpeg":
        return ["https://github.com/FFmpeg/FFmpeg.git"], config()["commit"]
    values = dict(re.findall(r'^SCRIPT_([A-Z0-9]+)="(.*)"$', pin_files(name, policy)[0].read_text(), re.M))
    return repositories(values), values["COMMIT"]


def pending(names: list[str] | None = None) -> list[dict]:
    """Tracked components not on their newest release. A pin that isn't on a
    release at all moves to the newest one, since tracked pins are releases."""
    found = []
    for name, policy in tracked().items():
        if names and name not in names:
            continue
        repos, revision = pinned(name, policy)
        try:
            releases = releases_of(repos, policy["tags"])
        except ConnectionError as error:
            if names:
                die(f"{name}: {error}")
            # One host's outage mustn't hold up every other component's updates.
            print(f"::warning::{name} skipped: {error}", file=sys.stderr)
            continue
        if not releases:
            die(f"{name}: no tag of {repos[0]} matches {policy['tags']}")
        newest = max(releases, key=lambda tag: releases[tag][1])
        current = next((t for t, (c, _) in releases.items() if revision in (t, c)), None)
        if current and releases[current][1] >= releases[newest][1]:
            print(f"==> {name}: {current} is the newest release", file=sys.stderr)
            continue
        print(f"==> {name}: {current or revision[:12]} -> {newest}", file=sys.stderr)
        found.append({"name": name, "mode": policy["mode"], "from": current or revision, "to": newest,
                      "commit": releases[newest][0], "repo": repos[0]})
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


# --- the SDK ------------------------------------------------------------------

SDK_LISTS = ("decoders", "parsers", "demuxers", "muxers", "encoders", "protocols", "bsfs", "filters", "hwaccels")

# The libraries a slice may link, by the name it's linked as, and the pipeline
# script that pins each: dav1d, OpenSSL and libxml2 everywhere they're built, and
# in the images, zlib and the libiconv their libxml2 uses. Anything else a slice
# links comes from the system (libm, libva, Windows' DLLs, Apple's frameworks).
SDK_LIBRARIES = {
    "dav1d": "50-dav1d.sh",
    "ssl": "25-openssl.sh",
    "crypto": "25-openssl.sh",
    "xml2": "25-libxml2.sh",
    "z": "20-zlib.sh",
    "iconv": "20-libiconv.sh",
    "dovi": "sdk/deps/libdovi.sh",
    # libjxl, and what its pin builds from its submodules.
    "jxl": "50-libjxl.sh",
    "jxl_cms": "50-libjxl.sh",
    "jxl_threads": "50-libjxl.sh",
    "hwy": "50-libjxl.sh",
    "brotlidec": "50-libjxl.sh",
    "brotlienc": "50-libjxl.sh",
    "brotlicommon": "50-libjxl.sh",
}
# Libraries whose pkg-config file and headers (their include/ directory) the SDK
# ships as well, for other libraries a consumer builds on them: libplacebo can use
# libdovi.
SDK_PKGCONFIG = {"dovi": "libdovi"}
# Headers only, loading the driver's library at run time.
SDK_HEADERS = {"ffnvcodec": "50-ffnvcodec.sh"}
# The license file each pin carries, or each component's, by the name it's shipped
# under, where a pin builds several (a path in a submodule is read from the
# submodule's own repository, at the commit the pin records).
SDK_LICENSES: dict[str, str | dict[str, str]] = {
    "50-dav1d.sh": "COPYING",
    "25-openssl.sh": "LICENSE.txt",
    "25-libxml2.sh": "Copyright",
    "20-zlib.sh": "LICENSE",
    "20-libiconv.sh": "COPYING.LIB",
    "sdk/deps/libdovi.sh": "dolby_vision/LICENSE",
    "50-libjxl.sh": {
        "libjxl": "LICENSE",
        "brotli": "third_party/brotli/LICENSE",
        # Apache-2.0 or BSD-3-Clause: the BSD license, which every FFmpeg license takes.
        "highway": "third_party/highway/LICENSE-BSD3",
        "skcms": "third_party/skcms/LICENSE",
    },
}
# Libraries the images build that a slice links from the host instead: VA-API's
# are stubs there that abort when the real library is missing.
SDK_SYSTEM = {"va", "va-drm", "drm", "pciaccess"}

# What decides an SDK build: sdk/, the images' toolchains, the scripts pinning what
# it links or compiles against (VA-API's headers), and the FFmpeg commit. Not the
# rest of the pipeline, so a server-only library moving doesn't release an SDK.
SDK_INPUTS = [
    "sdk",
    "build-images.sh",
    "pipeline/images",
    "pipeline/util",
    "pipeline/download.sh",
    "pipeline/generate.sh",
    "pipeline/scripts.d/50-vaapi",
    # The toolchain and base stages every library builds on.
    *sorted(p.relative_to(ROOT).as_posix() for p in SCRIPTS.glob("1[05]-*")),
    *sorted({f"pipeline/scripts.d/{s}" for s in [*SDK_LIBRARIES.values(), *SDK_HEADERS.values()] if not s.startswith("sdk/")}),
]


def sdk_config() -> dict:
    return tomllib.loads((ROOT / "sdk.toml").read_text())


def sdk_inputs() -> str:
    built, cfg = sdk_config(), config()
    built.pop("required", None)
    for target in built.get("targets", {}).values():
        for key in SDK_LISTS:
            target.pop(key, None)
    return hash_inputs(SDK_INPUTS, {"sdk.toml": built, "ffmpeg.toml": {"commit": cfg["commit"], "version": cfg["version"]}})


def sdk_field(key: str):
    value = sdk_config()
    for part in key.split("."):
        value = value[part]
    return value


def sdk_targets() -> list[dict]:
    return [{"target": name, **{k: v for k, v in target.items() if k not in SDK_LISTS}}
            for name, target in sdk_config()["targets"].items()]


def script_path(script: str) -> Path:
    """A pipeline stage, or one of sdk/deps/ (what only the SDK builds)."""
    return ROOT / script if script.startswith("sdk/") else SCRIPTS / script


def script_values(script: str) -> dict[str, str]:
    return dict(re.findall(r'^SCRIPT_([A-Z0-9]+)="(.*)"$', script_path(script).read_text(), re.M))


def component_name(script: str) -> str:
    """50-dav1d.sh is dav1d; sdk/deps/libdovi.sh is libdovi."""
    stem = Path(script).name.removesuffix(".sh")
    return stem.split("-", 1)[1] if re.match(r"\d\d-", stem) else stem


def link_names(pc: Path) -> list[str]:
    names = []
    for line in pc.read_text().splitlines():
        if line.startswith(("Libs:", "Libs.private:")):
            names += re.findall(r"(?:^|\s)-l(\S+)", line.split(":", 1)[1])
    return names


def fetch_file(repos: list[str], rev: str, name: str) -> bytes:
    """One file of a repository at a revision, without checking the rest out, from
    the first of its mirrors that answers. Savannah, for one, has bad hours. A file
    in a submodule comes from the submodule's repository, at the commit recorded."""
    for attempt in range(3):
        for repo in repos:
            with tempfile.TemporaryDirectory() as work:
                git = ["git", "-C", work]
                subprocess.run(["git", "init", "-q", work], check=True)
                # Partial clone first, then a plain one for a server without it.
                for flags in (["--filter=blob:none"], []):
                    if subprocess.run(git + ["fetch", "-q", "--depth=1", *flags, repo, rev]).returncode == 0:
                        def out(*args: str, stdin: str | None = None) -> str:
                            return subprocess.run(git + list(args), input=stdin, capture_output=True, text=True, check=True).stdout

                        parts = name.split("/")
                        for depth in range(1, len(parts)):
                            path = "/".join(parts[:depth])
                            mode, kind, *commit = out("ls-tree", "FETCH_HEAD", path).split()[:3] or ["", ""]
                            if (mode, kind) == ("160000", "commit"):
                                modules = out("show", "FETCH_HEAD:.gitmodules")
                                url = out("config", "-f", "-", f"submodule.{path}.url", stdin=modules).strip()
                                return fetch_file([url], commit[0], "/".join(parts[depth:]))
                        return subprocess.run(git + ["show", f"FETCH_HEAD:{name}"], capture_output=True, check=True).stdout
        time.sleep(30 * (attempt + 1))
    die(f"couldn't fetch {name} at {rev} from {', '.join(repos)}")


def sdk_stage(target: str, stage: str, deps: str, out: str) -> None:
    """Assemble a slice in OUT: FFmpeg's install from STAGE, the static libraries
    from DEPS that its pkg-config files link, their licenses, and pkg-config files
    that find all of it relative to themselves."""
    stage_dir, deps_dir, out_dir = Path(stage), Path(deps), Path(out)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "lib" / "pkgconfig").mkdir(parents=True)
    shutil.copytree(stage_dir / "include", out_dir / "include")
    shutil.copytree(stage_dir / "share" / "ffmpeg-sdk", out_dir / "share" / "ffmpeg-sdk")
    for archive in (stage_dir / "lib").glob("*.a"):
        shutil.copy2(archive, out_dir / "lib")
    pcs = [shutil.copy2(pc, out_dir / "lib" / "pkgconfig") for pc in (stage_dir / "lib" / "pkgconfig").glob("*.pc")]

    scripts: set[str] = set()
    for name in sorted({n for pc in pcs for n in link_names(Path(pc))}):
        archive = deps_dir / "lib" / f"lib{name}.a"
        if name in SDK_SYSTEM or not archive.is_file():
            continue
        if name not in SDK_LIBRARIES:
            die(f"{target} links lib{name}.a from {deps_dir}, which sdk/ doesn't know the source of")
        shutil.copy2(archive, out_dir / "lib")
        scripts.add(SDK_LIBRARIES[name])
        if name in SDK_PKGCONFIG:
            pcs.append(shutil.copy2(deps_dir / "lib" / "pkgconfig" / f"{name}.pc", out_dir / "lib" / "pkgconfig"))
            include = SDK_PKGCONFIG[name]
            shutil.copytree(deps_dir / "include" / include, out_dir / "include" / include)
    configured = (out_dir / "share" / "ffmpeg-sdk" / "config.h").read_text()
    for header, script in SDK_HEADERS.items():
        if f'--enable-{header}' in configured:
            shutil.copytree(deps_dir / "include" / header, out_dir / "include" / header)
            pcs.append(shutil.copy2(deps_dir / "lib" / "pkgconfig" / f"{header}.pc", out_dir / "lib" / "pkgconfig"))
            scripts.add(script)

    # Every spelling of the build's prefixes (MSYS2 tools write C:/... and /c/...)
    # becomes the SDK's own, wherever it's unpacked.
    spellings = [re.escape(str(p)) for p in (stage_dir, deps_dir)] + [r"(?:[A-Za-z]:)?/[^\s:]*/sdk-(?:stage|deps|va)-prefix"]
    prefixes = re.compile("|".join(sorted(spellings, key=len, reverse=True)))
    for pc in map(Path, pcs):
        text = prefixes.sub("${prefix}", pc.read_text())
        text = re.sub(r"^prefix=.*$", "prefix=${pcfiledir}/../..", text, count=1, flags=re.M)
        pc.write_text(text)

    licenses = out_dir / "share" / "ffmpeg-sdk" / "licenses"
    for script in sorted(scripts):
        if script not in SDK_LICENSES:
            continue
        values = script_values(script)
        repos = repositories(values)
        files = SDK_LICENSES[script]
        if isinstance(files, str):
            files = {component_name(script): files}
        for name, file in files.items():
            (licenses / name).write_bytes(fetch_file(repos, values["COMMIT"], file))

    # Which pins went in, for SOURCE.txt and the manifest.
    (out_dir / "share" / "ffmpeg-sdk" / "components.txt").write_text("".join(f"{s}\n" for s in sorted(scripts)))
    print(f"==> {out_dir}: FFmpeg with {', '.join(sorted(scripts)) or 'nothing else'}")


def sdk_verify(target: str, directory: str) -> None:
    cfg = sdk_config()
    if target not in cfg["targets"]:
        die(f"no SDK target {target} (have {', '.join(cfg['targets'])})")
    share = Path(directory) / "share" / "ffmpeg-sdk"
    configured = (share / "config.h").read_text() + (share / "config_components.h").read_text()
    enabled = set(re.findall(r"^#define (CONFIG_\w+) 1$", configured, re.M))
    missing = []
    for kind in SDK_LISTS:
        suffix = kind[:-1].upper()
        for name in cfg["required"].get(kind, []) + cfg["targets"][target].get(kind, []):
            if f"CONFIG_{name.upper()}_{suffix}" not in enabled:
                missing.append(f"{kind[:-1]} {name}")
    license = tomllib.loads((share / "buildinfo.toml").read_text())["license"]
    if "CONFIG_GPL" in enabled or "CONFIG_NONFREE" in enabled or not license.startswith("LGPL"):
        missing.append(f"an LGPL license (it's {license})")
    for library in ("avcodec", "avformat", "avfilter", "avutil", "swresample", "swscale"):
        if not (Path(directory) / "lib" / f"lib{library}.a").is_file():
            missing.append(f"lib{library}.a")
    if missing:
        die(f"{directory} lacks {', '.join(missing)}")
    if target == "linux-x86_64":
        # A relaxable GOT relocation is one an older GNU ld can link wrong (sdk/build.sh).
        readelf = os.environ.get("FFBUILD_CROSS_PREFIX", "") + "readelf"
        for archive in sorted((Path(directory) / "lib").glob("*.a")):
            relocations = subprocess.run([readelf, "-rW", archive], capture_output=True, text=True, check=True).stdout
            if "GOTPCRELX" in relocations:
                die(f"{archive.name} has relaxable GOT relocations, which Ubuntu 24.04's linker links wrong")
    print(f"==> {directory} has everything {target} needs, under {license}")


def sdk_source(directory: str, ref: str) -> None:
    cfg = config()
    share = Path(directory) / "share" / "ffmpeg-sdk"
    lines = ""
    for script in (share / "components.txt").read_text().split():
        values = script_values(script)
        lines += f"  {component_name(script):9}  {values['REPO']}  {values['COMMIT']}\n"
    license = tomllib.loads((share / "buildinfo.toml").read_text())["license"]
    (Path(directory) / "SOURCE.txt").write_text(f"""\
The source of the libraries in this directory. FFmpeg is under the {license}
(share/ffmpeg-sdk/licenses/FFmpeg), and each library under its own license, beside it.

FFmpeg, at the commit it was built from:
  https://github.com/FFmpeg/FFmpeg/tree/{cfg['commit']}

The scripts that built it, with each library's pin and the options it was built with:
  https://github.com/{REPO}/tree/{ref}

Every library linked in, at the revision those scripts fetch:
{lines or "  (none)\n"}""")


def sdk_archive_name(tag: str, target: str) -> str:
    return f"ffmpeg-{tag}-{target}.tar.zst"


def sdk_manifest(tag: str, revision: str, directory: str) -> None:
    cfg, sdk = config(), sdk_config()
    toolchain = sdk["toolchain"]
    out = [
        "# What this SDK release built, for consumers to pin: copy it, and fetch each",
        "# archive by its url, checking its sha256. Link it with the toolchains below.",
        f'version = "{cfg["version"]}"',
        f"revision = {int(revision)}",
        f'tag = "{tag}"',
        f'commit = "{cfg["commit"]}"',
        f'inputs = "{sdk_inputs()}"',
        f'source = "https://github.com/{REPO}/tree/{tag}"',
        "",
        "[toolchain]",
        *(f"{key} = {json.dumps(value)}" for key, value in toolchain.items()),
        "",
    ]
    for target in sdk["targets"]:
        archive = Path(directory) / sdk_archive_name(tag, target)
        if not archive.is_file():
            die(f"no archive for {target}: {archive}")
        out += [
            f"[targets.{target}]",
            f'url = "https://github.com/{REPO}/releases/download/{tag}/{archive.name}"',
            f'sha256 = "{sha256_file(archive)}"',
            "",
        ]
    # Where each component's source is, at the revision built, for consumers that
    # must offer the corresponding source of what they link (`repo2`/`commit2`: a
    # second tree its build needs, such as gnulib for libiconv).
    out += ["[components.ffmpeg]", 'repo = "https://github.com/FFmpeg/FFmpeg.git"', f'commit = "{cfg["commit"]}"', ""]
    seen = set()
    for script in [*SDK_LIBRARIES.values(), *SDK_HEADERS.values()]:
        if script not in seen:
            seen.add(script)
            values = script_values(script)
            out.append(f"[components.{component_name(script)}]")
            for key in ("REPO", "COMMIT", "REPO2", "COMMIT2"):
                if key in values:
                    out.append(f"{key.lower()} = {json.dumps(values[key])}")
            out.append("")
    text = "\n".join(out) + "\n"
    tomllib.loads(text)
    (Path(directory) / "manifest.toml").write_text(text)


def sdk_plan() -> None:
    plan("sdk-inputs", sdk_inputs(), f"sdk-{config()['version']}-r")


def sdk_notes() -> None:
    cfg, sdk = config(), sdk_config()
    toolchain = sdk["toolchain"]
    rows = [("FFmpeg", f"{cfg['version']} (`{cfg['commit'][:12]}`)")]
    seen = set()
    for script in [*SDK_LIBRARIES.values(), *SDK_HEADERS.values()]:
        if script not in seen:
            seen.add(script)
            rev = script_values(script)["COMMIT"]
            rows.append((component_name(script), f"`{rev[:12]}`" if re.fullmatch(r"[0-9a-f]{40}", rev) else rev))
    table = "\n".join(f"| {name} | {version} |" for name, version in rows)
    print(f"""\
FFmpeg {cfg['version']} as static LGPL libraries and headers, for players to link into a library of their own: {', '.join(sdk['targets'])}.

Pin `manifest.toml`: it names each archive's URL and sha256, and the toolchains to link with (Android NDK {toolchain['android_ndk']} at API {toolchain['android_api']}, Xcode {toolchain['xcode']} for iOS {toolchain['ios_min']} and macOS {toolchain['macos_min']}, MSYS2 UCRT64 or CLANGARM64 on Windows, glibc 2.28 or newer on Linux). Each archive holds one `ffmpeg-sdk/` directory: `include/`, `lib/` with `pkgconfig/`, `share/ffmpeg-sdk/` (FFmpeg's `config.h` and `config_components.h`, `buildinfo.toml`, licenses) and `SOURCE.txt`.

| Component | Version |
| --- | --- |
{table}

sdk-inputs: {sdk_inputs()}""")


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
        case ["sdk-inputs"]:
            print(sdk_inputs())
        case ["sdk-field", key]:
            print(sdk_field(key))
        case ["sdk-targets"]:
            print(json.dumps(sdk_targets()))
        case ["sdk-stage", target, stage, deps, out]:
            sdk_stage(target, stage, deps, out)
        case ["sdk-verify", target, directory]:
            sdk_verify(target, directory)
        case ["sdk-source", directory, ref]:
            sdk_source(directory, ref)
        case ["sdk-manifest", tag, revision, directory]:
            sdk_manifest(tag, revision, directory)
        case ["sdk-plan"]:
            sdk_plan()
        case ["sdk-notes"]:
            sdk_notes()
        case _:
            print(__doc__, file=sys.stderr)
            sys.exit(2)


if __name__ == "__main__":
    main()
