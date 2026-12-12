"""Publish one tagged version of the plugin to npm, after checking it from a clean checkout.

    uv run --no-project python dev/release.py v0.11.0 --dry-run    # everything but the publish
    NPM_TOKEN=... NPM=/path/to/npm uv run --no-project python dev/release.py v0.11.0

The token is stage-only: this script stages the version (`npm stage publish`), and a maintainer
makes it public by approving it with their own 2FA (`npm stage approve <id> --otp <code>`, or on
npmjs.com). Staging needs npm 11.x or newer (NPM: its path, default `npm`; its node runs it).

Steps, each one stops the release when it fails:

1. The tag exists, is on origin/master, and its version is the same in package.json,
   .claude-plugin/plugin.json and .claude-plugin/marketplace.json.
2. The tag is checked out into a temporary folder, so nothing uncommitted can reach the package.
3. dev/check.py runs there on the newest Python and on 3.9 (macOS's python3), through uv.
4. `npm pack` builds the package; its file list must be exactly the plugin's files.
5. `npm stage publish` of that tarball, with the token from NPM_TOKEN written to a temporary
   npmrc (never into the repo), removed afterwards whether staging worked or not.
6. It waits (up to an hour) for a maintainer to approve the staged version; then npm serves it, and
   a copy installed from npm passes the checks of what Claude Code runs (dev/check.py --installed).

Standard library only.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = "@aicapitalist/claude-code-vernier"
REGISTRY = "https://registry.npmjs.org/"
NPM = os.environ.get("NPM", "npm")
# the npm given in NPM runs on the node next to it, not the system's
ENV = {**os.environ, "PATH": str(Path(NPM).parent) + os.pathsep + os.environ.get("PATH", "")} if os.sep in NPM else dict(os.environ)
ENV.pop("NPM_TOKEN", None)  # npm and the checks never see the token in their environment


def step(what: str) -> None:
    print(f"\n== {what}", flush=True)


def run(cmd: list[str], cwd: Path | None = None, quiet: bool = False) -> str:
    if cmd[0] == "npm":
        cmd = [NPM] + cmd[1:]
    r = subprocess.run(cmd, cwd=cwd, env=ENV, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"FAILED: {' '.join(cmd)}\n{r.stdout[-3000:]}\n{r.stderr[-3000:]}")
    if not quiet and r.stdout.strip():
        print(r.stdout.rstrip()[-2000:])
    return r.stdout


def versions(root: Path) -> dict:
    plugin = json.loads((root / ".claude-plugin" / "plugin.json").read_text())["version"]
    # the entries installed from this repo carry the version; the npm entry takes the latest
    market = [p.get("version") for p in json.loads((root / ".claude-plugin" / "marketplace.json").read_text())["plugins"] if p.get("source") == "./"]
    package = json.loads((root / "package.json").read_text())["version"]
    return {"plugin.json": plugin, "marketplace.json": market[0] if len(market) == 1 else market, "package.json": package}


def checks(root: Path) -> None:
    for py in ("3.12", "3.9"):
        step(f"dev/check.py on Python {py}")
        run(["uv", "run", "--no-project", "--python", py, "python", "dev/check.py"], cwd=root, quiet=True)
        print("all checks passed")


def pack_info(data) -> dict:
    """`npm pack --json`: a list of one entry up to npm 11, a dict by package name from npm 12."""
    return data[0] if isinstance(data, list) else next(iter(data.values()))


def pack(root: Path, out: Path) -> Path:
    step("npm pack")
    info = pack_info(json.loads(run(["npm", "pack", "--json", "--ignore-scripts", "--pack-destination", str(out)], cwd=root, quiet=True)))
    print(f"{info['filename']}: {len(info['files'])} files, {info['size']} bytes")
    for f in info["files"]:
        print("  " + f["path"])
    return out / info["filename"]


def stage(tarball: Path, token: str) -> None:
    step("npm stage publish")
    with tempfile.TemporaryDirectory() as tmp:
        npmrc = Path(tmp) / "npmrc"
        npmrc.write_text(f"//registry.npmjs.org/:_authToken={token}\n")
        npmrc.chmod(0o600)
        try:
            out = run(["npm", "stage", "publish", str(tarball), "--access", "public", "--ignore-scripts", "--userconfig", str(npmrc), "--registry", REGISTRY])
        finally:
            npmrc.unlink(missing_ok=True)
    ids = re.findall(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", out)
    sid = ids[0] if ids else "<stage id above>"
    print(f"\nStaged. To make it public, a maintainer approves it with 2FA:\n  npm stage approve {sid} --otp <code>\n(or on npmjs.com, the package's staged versions). Waiting for that...")


def served(version: str) -> None:
    step(f"npm serves {PACKAGE}@{version}")
    for _ in range(360):  # the approval is a person: up to an hour
        r = subprocess.run([NPM, "view", f"{PACKAGE}@{version}", "version", "--registry", REGISTRY], env=ENV, capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip() == version:
            print(version)
            return
        time.sleep(10)
    sys.exit(f"FAILED: npm does not serve {PACKAGE}@{version} after an hour (not approved yet?)")


def installed_copy(spec: str, root: Path) -> None:
    step(f"a copy installed from {spec} runs as Claude Code calls it")
    with tempfile.TemporaryDirectory() as tmp:
        run(["npm", "install", "--prefix", tmp, "--ignore-scripts", "--no-save", spec, "--registry", REGISTRY], quiet=True)
        where = Path(tmp) / "node_modules" / PACKAGE
        run(["uv", "run", "--no-project", "python", str(root / "dev" / "check.py"), "--installed", str(where)])


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    dry = "--dry-run" in argv
    if len(args) != 1 or not re.fullmatch(r"v\d+\.\d+\.\d+", args[0]):
        sys.exit(__doc__)
    tag = args[0]
    version = tag[1:]
    token = os.environ.get("NPM_TOKEN", "")
    if not dry and not token:
        sys.exit("NPM_TOKEN is not set (or use --dry-run)")
    if not shutil.which(NPM, path=ENV["PATH"]) or not shutil.which("uv"):
        sys.exit("npm and uv are needed")
    if not dry and subprocess.run([NPM, "stage", "--help"], env=ENV, capture_output=True).returncode != 0:
        sys.exit(f"{NPM} cannot stage (npm 11.x or newer needed): set NPM to a newer npm")

    step(f"tag {tag} on origin/master")
    run(["git", "fetch", "-q", "origin", "master", "--tags"], cwd=ROOT)
    run(["git", "rev-parse", "-q", "--verify", f"refs/tags/{tag}"], cwd=ROOT, quiet=True)
    r = subprocess.run(["git", "merge-base", "--is-ancestor", tag, "origin/master"], cwd=ROOT)
    if r.returncode != 0:
        sys.exit(f"FAILED: {tag} is not on origin/master")
    print("ok")

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "src"
        step(f"clean checkout of {tag}")
        run(["git", "worktree", "add", "-q", "--detach", str(work), tag], cwd=ROOT)
        try:
            found = versions(work)
            print(found)
            if set(found.values()) != {version}:
                sys.exit(f"FAILED: {tag} but the manifests say {found}")
            checks(work)
            tarball = pack(work, Path(tmp))
            installed_copy(str(tarball), ROOT)
            if dry:
                step("dry run: not published")
                return 0
            stage(tarball, token)
            served(version)
            installed_copy(f"{PACKAGE}@{version}", ROOT)
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(work)], cwd=ROOT, capture_output=True)
    step(f"published {PACKAGE}@{version}: https://www.npmjs.com/package/{PACKAGE}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
