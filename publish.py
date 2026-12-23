"""Builds the public site and puts it on the repo's gh-pages branch, which GitHub Pages serves.

Usage: uv run publish.py. With "publish_site": true in profile.local.json, each scheduled fetch runs it too.
The branch holds a single commit, replaced every time, so old listings don't pile up in the repo.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import db
import public_site

ROOT = Path(__file__).parent
BRANCH = "gh-pages"


def git(*args: str, env: dict[str, str] | None = None) -> str:
    # A scheduled run has nobody to answer a sign-in prompt, so fail instead of waiting for one.
    no_prompt = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console window popping up under pythonw
    done = subprocess.run(["git", *args], cwd=ROOT, env=os.environ | no_prompt | (env or {}), capture_output=True, text=True, timeout=300,
                          creationflags=flags, check=False)
    if done.returncode:
        raise RuntimeError(f"git {' '.join(args[:2])}: {done.stderr.strip()[:500]}")
    return done.stdout.strip()


def publish() -> str:
    with tempfile.TemporaryDirectory() as folder:
        site = Path(folder) / "site"
        data = public_site.build(site)
        if not data["jobs"]:
            raise ValueError("no jobs to publish, so the live site is unchanged")
        (site / ".nojekyll").touch()  # serve the files as they are
        index = {"GIT_INDEX_FILE": str(Path(folder) / "index")}  # a throwaway index, so your checkout is never touched
        git(f"--work-tree={site}", "add", "--all", "--force", env=index)
        commit = git("commit-tree", git("write-tree", env=index), "-m", "Update the public site")
        git("push", "--force", "origin", f"{commit}:refs/heads/{BRANCH}")
    return f"published {len(data['jobs'])} jobs"


def main() -> None:
    try:
        message, failed = publish(), False
    except Exception as error:  # noqa: BLE001
        message, failed = f"publish failed: {type(error).__name__}: {error}", True
    line = f"{db.now()} {message}"
    with (ROOT / "data" / "publish.log").open("a", encoding="utf-8") as log:
        log.write(line + "\n")
    print(line, flush=True)
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
