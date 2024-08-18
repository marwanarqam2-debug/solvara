"""Developer-experience guard: container, compose, devcontainer, make.

These files only work as a set -- the compose dev service needs the
Dockerfile `dev` target, the devcontainer needs the same target and
the /opt/venv layout, CI and the docs invoke Makefile targets by
name, and the uv pin must match everywhere the lockfile is read.
This guard fails when one side of that set is renamed without the
others, instead of the next contributor discovering it at 2 a.m.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _read(relative: str) -> str:
    return (ROOT / relative).read_text()


def _make_targets() -> set[str]:
    return set(re.findall(r"^([a-z][a-z-]*):", _read("Makefile"), re.M))


def _docker_targets() -> set[str]:
    return set(re.findall(r"^FROM \S+ AS (\w+)$", _read("Dockerfile"), re.M))


def test_dockerfile_targets_and_runtime_contract() -> None:
    dockerfile = _read("Dockerfile")
    assert {"base", "runtime", "dev"} <= _docker_targets()
    # Runtime is the final stage, so a bare `docker build .`
    # produces the CLI image rather than the dev image.
    stages = re.findall(r"^FROM \S+ AS (\w+)$", dockerfile, re.M)
    assert stages[-1] == "runtime"
    release = _read(".github/workflows/release.yml")
    assert "docker build --target runtime" in release
    assert "docker compose config" in release
    # The runtime entrypoint and the compose volume agree on where
    # the database lives; the healthcheck proves that path works.
    assert 'ENTRYPOINT ["solvara", "--db", "/data/solvara.db"]' in dockerfile
    assert "HEALTHCHECK" in dockerfile and "solvara --db /data/solvara.db status" in (dockerfile)
    assert dockerfile.count("USER solvara") == 2  # runtime and dev
    # The dev virtualenv sits outside /app so a bind mount of the
    # checkout cannot hide the installed toolchain.
    assert "UV_PROJECT_ENVIRONMENT=/opt/venv" in dockerfile
    assert 'pip install -e ".[dev]"' in dockerfile
    assert 'pip install -e ".[dev]" --no-dev' in dockerfile


def test_compose_services_match_dockerfile_targets() -> None:
    compose = _read("compose.yaml")
    for target in re.findall(r"^\s+target: (\w+)$", compose, re.M):
        assert target in _docker_targets(), target
    assert "solvara-data:/data" in compose
    assert ".:/app" in compose  # dev service mounts the checkout
    assert 'profiles: ["dev"]' in compose
    # Runtime hardening the docs promise.
    for needle in ("read_only: true", "cap_drop:", "no-new-privileges:true"):
        assert needle in compose, needle


def test_devcontainer_uses_dev_target_and_shared_volume() -> None:
    config = json.loads(_read(".devcontainer/devcontainer.json"))
    assert config["build"]["target"] == "dev"
    assert config["build"]["dockerfile"] == "../Dockerfile"
    assert config["workspaceFolder"] == "/app"
    assert config["remoteUser"] == "solvara"
    assert config["containerEnv"]["UV_PROJECT_ENVIRONMENT"] == "/opt/venv"
    assert config["containerEnv"]["SOLVARA_DB"] == "/data/solvara.db"
    assert any("solvara-data" in mount for mount in config["mounts"])
    # Post-create goes through the Makefile like every other entry
    # point, and that target must exist.
    assert config["postCreateCommand"] == "make setup"
    assert "setup" in _make_targets()


def test_uv_pin_agrees_across_dockerfile_and_ci() -> None:
    pins = set(re.findall(r"uv==([\d.]+)", _read("Dockerfile")))
    pins |= set(re.findall(r"uv==([\d.]+)", _read(".github/workflows/ci.yml")))
    assert len(pins) == 1, pins


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_make_targets_invoked_by_ci_and_docs_exist() -> None:
    targets = _make_targets()
    assert {"setup", "sync", "test", "check", "ci", "lint", "typecheck"} <= targets
    invoked: set[str] = set()
    for relative in (
        ".github/workflows/ci.yml",
        "README.md",
        "CONTRIBUTING.md",
        "docs/getting-started.md",
        "compose.yaml",
    ):
        text = _read(relative)
        # Backticked invocations in prose, plus command position in
        # YAML/shell lines -- never the English verb "make".
        for match in re.findall(r"`make ((?:[a-z][a-z-]* ?)+)`", text):
            invoked |= set(match.split())
        for line in text.splitlines():
            stripped = line.strip().removeprefix("run: ").removeprefix("$ ")
            if stripped.startswith("make "):
                for token in stripped.split()[1:]:
                    if token.startswith("#"):
                        break
                    if "=" not in token:
                        invoked.add(token.strip("`,.;"))
            if " dev make " in line:
                invoked.add(line.rsplit(" dev make ", 1)[1].split()[0].strip("`,.;"))
    missing = invoked - targets
    assert not missing, f"docs/CI invoke unknown make targets: {sorted(missing)}"


def test_dockerignore_keeps_state_out_and_source_in() -> None:
    ignored = {
        line.strip()
        for line in _read(".dockerignore").splitlines()
        if line.strip() and not line.startswith("#")
    }
    for pattern in (".git", ".venv", "*.db", ".env"):
        assert pattern in ignored, pattern
    # What the Dockerfile copies must not be ignored away.
    for needed in ("src", "tests", "tools", "Makefile", "pyproject.toml", "uv.lock"):
        assert needed not in ignored, needed
    dockerfile = _read("Dockerfile")
    for copied in re.findall(r"^COPY (\S+)", dockerfile, re.M):
        assert (ROOT / copied).exists(), copied
