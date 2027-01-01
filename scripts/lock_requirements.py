"""Write requirements.txt and requirements-dev.txt: every Python package that Lodgr and its tests need, each in one version and with the
SHA-256 of its files (ISS-0125).

    make lock

requirements.in and requirements-dev.in name the packages that were chosen. Those need others, and pip would take whatever version of
these is the newest on the day. So the two files that are installed from name all of them. This script installs nothing:

- the versions are the ones in this environment, which are those that the tests ran with;
- which package needs which is read from the installed packages, for Linux and macOS on both processors;
- the hashes of all files of a version are PyPI's.

To change a version: change the *.in file if it is named there, install it into .venv, run the tests, then this. As soon as a requirements
file has one hash pip asks for all of them: a package, a version or a file that is not listed here ends the install.
"""

from __future__ import annotations

import importlib.metadata
import sys
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parent.parent
RUNTIME, DEV = "requirements", "requirements-dev"
PYTHON = (3, 12)
# What a package says it needs can depend on these. The image is built for both processors, and people work on both systems.
ENVIRONMENTS = tuple(
    {"sys_platform": sys_platform, "platform_system": system, "platform_machine": machine, "os_name": "posix"}
    for sys_platform, system, machines in (
        ("linux", "Linux", ("x86_64", "aarch64")),
        ("darwin", "Darwin", ("x86_64", "arm64")),
    )
    for machine in machines
)
HEADERS = {
    RUNTIME: """\
# Every Python package that Lodgr runs with, in one version each and with the hashes of its files. Written by `make lock`; do not edit.
# The packages that were chosen are in requirements.in. New ones need the security reviewer's sign-off.
""",
    DEV: """\
# What the tests and the merge gate need as well, in one version each and with hashes. Written by `make lock`; do not edit.
# The packages that were chosen are in requirements-dev.in.
-r requirements.txt
""",
}


class LockError(Exception):
    """The files cannot be written; the message says what to do."""


@dataclass
class Package:
    version: str
    extras: set[str] = field(default_factory=set)
    needed_by: set[str] = field(default_factory=set)


def chosen(name: str, root: Path = ROOT) -> Iterator[tuple[Requirement, str]]:
    """The packages that ``<name>.in`` names, and those of a file it refers to, each with the file it stands in."""
    for line in (root / f"{name}.in").read_text(encoding="utf-8").splitlines():
        text = line.split("#")[0].strip()
        if text.startswith("-r "):
            yield from chosen(text.removeprefix("-r ").strip().removesuffix(".in"), root)
        elif text:
            yield Requirement(text), f"{name}.in"


def needed(name: str, root: Path = ROOT) -> dict[str, Package]:
    """Every package that ``<name>.in`` leads to on any of the platforms, in the version that is installed here."""
    found: dict[str, Package] = {}
    for environment in ENVIRONMENTS:
        todo = list(chosen(name, root))
        seen: set[tuple[str, str]] = set()
        while todo:
            requirement, source = todo.pop()
            package_name = canonicalize_name(requirement.name)
            try:
                installed = importlib.metadata.distribution(package_name)
            except importlib.metadata.PackageNotFoundError:
                raise LockError(f"{source} needs {requirement}, which is not installed here") from None
            if not requirement.specifier.contains(installed.version, prereleases=True):
                raise LockError(f"{source} needs {requirement}, and {installed.version} is installed here")
            package = found.setdefault(package_name, Package(installed.version))
            package.extras |= requirement.extras
            package.needed_by.add(source)
            for extra in {"", *requirement.extras}:
                if (package_name, extra) in seen:
                    continue
                seen.add((package_name, extra))
                for text in installed.requires or []:
                    other = Requirement(text)
                    if other.marker is None or other.marker.evaluate({**environment, "extra": extra}):
                        todo.append((other, package_name))
    return found


def hashes_from_pypi(name: str, version: str) -> list[str]:
    """The SHA-256 of every file of this version."""
    answer = httpx.get(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30)
    answer.raise_for_status()
    files = answer.json()["urls"]
    if not files or any(file["yanked"] for file in files):
        raise LockError(
            f"PyPI has no file of {name} {version}, or its author has withdrawn it: choose another version"
        )
    return sorted(file["digests"]["sha256"] for file in files)


def render(packages: Mapping[str, Package], hashes: Mapping[str, list[str]]) -> str:
    entries = []
    for name, package in sorted(packages.items()):
        extras = f"[{','.join(sorted(package.extras))}]" if package.extras else ""
        lines = [
            f"{name}{extras}=={package.version}",
            *(f"    --hash=sha256:{digest}" for digest in hashes[name]),
        ]
        entries.append(" \\\n".join(lines) + f"\n    # via {', '.join(sorted(package.needed_by))}\n")
    return "".join(entries)


def lock(root: Path = ROOT, hashes_of: Callable[[str, str], list[str]] = hashes_from_pypi) -> None:
    if sys.version_info[:2] != PYTHON:
        raise LockError(
            f"Lodgr runs on Python {PYTHON[0]}.{PYTHON[1]}; run this with it, as what a package needs can depend on it"
        )
    runtime, everything = needed(RUNTIME, root), needed(DEV, root)
    with ThreadPoolExecutor(8) as pool:
        listed = pool.map(lambda item: hashes_of(item[0], item[1].version), everything.items())
        hashes = dict(zip(everything, listed, strict=True))
    parts = {RUNTIME: runtime, DEV: {n: p for n, p in everything.items() if n not in runtime}}
    for name, packages in parts.items():
        (root / f"{name}.txt").write_text(HEADERS[name] + render(packages, hashes), encoding="utf-8")
        print(f"wrote {name}.txt: {len(packages)} packages")


def main() -> int:
    try:
        lock()
    except (LockError, httpx.HTTPError) as exc:
        print(f"nothing written: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
