"""What the image and the gate install: every package in one version and with hashes, those that the tests ran with (ISS-0125)."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import pytest
from packaging.requirements import Requirement

from scripts import lock_requirements as lock

ROOT = Path(__file__).resolve().parent.parent


def _listed(name: str) -> dict[str, tuple[Requirement, list[str]]]:
    """{package: (its requirement, the values of its options)} of a file, a continued line being one."""
    text = (ROOT / f"{name}.txt").read_text(encoding="utf-8").replace("\\\n", " ")
    lines = [
        line.split()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith(("#", "-r "))
    ]
    return {Requirement(first).name: (Requirement(first), options) for first, *options in lines}


def test_the_installed_packages_are_those_of_the_lock_files() -> None:
    """It fails after a change of a requirements*.in, or of an installed version, that `make lock` has not seen."""
    runtime, dev = _listed(lock.RUNTIME), _listed(lock.DEV)
    assert not runtime.keys() & dev.keys()
    for listed, name in ((runtime, lock.RUNTIME), (runtime | dev, lock.DEV)):
        assert {n: str(r.specifier) for n, (r, _) in listed.items()} == {
            n: f"=={p.version}" for n, p in lock.needed(name).items()
        }


def test_every_package_has_hashes() -> None:
    packages = _listed(lock.RUNTIME) | _listed(lock.DEV)
    assert len(packages) > 60
    for name, (_, options) in packages.items():
        assert options, name
        assert all(re.fullmatch(r"--hash=sha256:[0-9a-f]{64}", option) for option in options), name


def test_nothing_else_is_installed() -> None:
    """A `pip install` of anything by name would take the newest version of the day, and no hash is asked for."""
    files = [ROOT / "Dockerfile", ROOT / "Makefile", *(ROOT / ".github" / "workflows").glob("*.yml")]
    commands = [
        c.strip()
        for file in files
        for c in re.findall(r"pip3? install(.*)", file.read_text(encoding="utf-8"))
    ]
    assert len(commands) >= 5
    assert {c.removeprefix("-q ") for c in commands} == {"-r requirements.txt", "-r requirements-dev.txt"}


@pytest.fixture
def made_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An environment with four made-up packages, and lists that name two of them."""
    needs = {
        "zzz-web": [
            "ZZZ.Common>=1",
            'zzz-arm; platform_machine == "aarch64"',
            'zzz-windows; sys_platform == "win32"',
            'zzz-fast; extra == "fast"',
        ],
        "zzz-common": [],
        "zzz-arm": ["zzz-common"],
        "zzz-fast": ['zzz-mac; sys_platform == "darwin"', "zzz-web[fast]"],
        "zzz-mac": [],
        "zzz-tool": ["zzz-common"],
    }
    for name, others in needs.items():
        folder = tmp_path / "packages" / f"{name.replace('-', '_')}-1.5.dist-info"
        folder.mkdir(parents=True)
        lines = [
            "Metadata-Version: 2.1",
            f"Name: {name}",
            "Version: 1.5",
            *(f"Requires-Dist: {o}" for o in others),
        ]
        (folder / "METADATA").write_text("\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path / "packages"))
    (tmp_path / "requirements.in").write_text("# chosen\nzzz-web==1.5  # the one\n", encoding="utf-8")
    (tmp_path / "requirements-dev.in").write_text("-r requirements.in\nzzz-tool==1.5\n", encoding="utf-8")
    return tmp_path


def test_packages_of_every_platform_are_listed(made_up: Path) -> None:
    lock.lock(made_up, lambda name, version: [f"{name}-{version}"])
    assert (made_up / "requirements.txt").read_text(encoding="utf-8") == lock.HEADERS[lock.RUNTIME] + (
        "zzz-arm==1.5 \\\n    --hash=sha256:zzz-arm-1.5\n    # via zzz-web\n"
        "zzz-common==1.5 \\\n    --hash=sha256:zzz-common-1.5\n    # via zzz-arm, zzz-web\n"
        "zzz-web==1.5 \\\n    --hash=sha256:zzz-web-1.5\n    # via requirements.in\n"
    )
    assert (made_up / "requirements-dev.txt").read_text(encoding="utf-8") == lock.HEADERS[lock.DEV] + (
        "zzz-tool==1.5 \\\n    --hash=sha256:zzz-tool-1.5\n    # via requirements-dev.in\n"
    )


def test_an_extra_brings_its_packages(made_up: Path) -> None:
    (made_up / "requirements.in").write_text("zzz-web[fast]==1.5\n", encoding="utf-8")
    lock.lock(made_up, lambda name, version: ["1", "2"])
    written = (made_up / "requirements.txt").read_text(encoding="utf-8")
    assert re.findall(r"^zzz\S+", written, re.MULTILINE) == [
        f"zzz-{n}==1.5" for n in ("arm", "common", "fast", "mac", "web[fast]")
    ]
    assert "zzz-mac==1.5 \\\n    --hash=sha256:1 \\\n    --hash=sha256:2\n    # via zzz-fast\n" in written


@pytest.mark.parametrize(
    ("line", "says"),
    [
        ("zzz-web==1.6", "requirements.in needs zzz-web==1.6, and 1.5 is installed here"),
        ("zzz-other==1", "requirements.in needs zzz-other==1, which is not installed here"),
    ],
)
def test_a_version_that_was_not_tested_is_not_written(made_up: Path, line: str, says: str) -> None:
    (made_up / "requirements.in").write_text(line + "\n", encoding="utf-8")
    with pytest.raises(lock.LockError, match=re.escape(says)):
        lock.lock(made_up, lambda name, version: ["1"])
    assert not (made_up / "requirements.txt").exists()


def test_another_python_writes_nothing(made_up: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "version_info", (3, 13, 1))
    with pytest.raises(lock.LockError, match=r"runs on Python 3\.12"):
        lock.lock(made_up, lambda name, version: ["1"])


@pytest.mark.parametrize(
    "files",
    [[], [{"yanked": False, "digests": {"sha256": "a"}}, {"yanked": True, "digests": {"sha256": "b"}}]],
)
def test_a_version_that_was_withdrawn_is_refused(files: list[Any], monkeypatch: pytest.MonkeyPatch) -> None:
    class Answer:
        def raise_for_status(self) -> None: ...

        def json(self) -> dict[str, Any]:
            return {"urls": files}

    monkeypatch.setattr(lock.httpx, "get", lambda url, timeout: Answer())
    with pytest.raises(lock.LockError, match=r"zzz-web 1\.5"):
        lock.hashes_from_pypi("zzz-web", "1.5")
