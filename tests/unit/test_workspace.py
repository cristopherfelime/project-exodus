"""Unit tests for per-client workspace resolution, slug validation, and guardrails."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from exodus.config.workspace import (
    CLIENTS_ROOT_ENV,
    RESERVED_SLUGS,
    ClientWorkspace,
    InvalidClientSlugError,
    WorkspaceLockError,
    WorkspacePathError,
    WorkspaceSecurityError,
    resolve_clients_root,
    validate_client_slug,
)


@pytest.mark.parametrize(
    "slug",
    [
        "demo",
        "a",
        "1",
        "acme-co",
        "client-01-us",
        "a" + "b" * 38 + "z",  # 40 chars max
    ],
)
def test_validate_client_slug_accepts_valid(slug: str) -> None:
    assert validate_client_slug(slug) == slug


@pytest.mark.parametrize(
    "slug",
    [
        "",
        "Demo",
        "ACME",
        "-leading",
        "trailing-",
        "has space",
        "has.dot",
        "has_underscore",
        "../escape",
        "a/b",
        "a\\b",
        "a" * 41,
    ],
)
def test_validate_client_slug_rejects_invalid(slug: str) -> None:
    with pytest.raises(InvalidClientSlugError):
        validate_client_slug(slug)


@pytest.mark.parametrize("slug", sorted(RESERVED_SLUGS))
def test_validate_client_slug_rejects_reserved(slug: str) -> None:
    with pytest.raises(InvalidClientSlugError, match="reserved"):
        validate_client_slug(slug)


def test_resolve_clients_root_precedence(tmp_path: Path) -> None:
    explicit = tmp_path / "explicit"
    env_dir = tmp_path / "from-env"
    assert (
        resolve_clients_root(explicit, env={CLIENTS_ROOT_ENV: str(env_dir)}) == explicit.resolve()
    )
    assert resolve_clients_root(None, env={CLIENTS_ROOT_ENV: str(env_dir)}) == env_dir.resolve()
    assert resolve_clients_root(None, env={}) == Path("clients").resolve()


def test_workspace_blocks_path_traversal_and_escaping_symlink(tmp_path: Path) -> None:
    root = tmp_path / "clients"
    outside = tmp_path / "outside"
    outside.mkdir(parents=True)
    ws = ClientWorkspace("acme", clients_root=root)

    with pytest.raises(WorkspacePathError):
        ws.path("..", "other", "brand.yaml")

    with pytest.raises(WorkspacePathError):
        ws.path("/etc/passwd")

    ws.client_dir.mkdir(parents=True, exist_ok=True)
    escape_link = ws.client_dir / "raw"
    escape_link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(WorkspacePathError):
        _ = ws.raw_dir


def test_ensure_runtime_dirs_is_idempotent(tmp_path: Path) -> None:
    ws = ClientWorkspace("demo", clients_root=tmp_path)
    ws.ensure_runtime_dirs()
    ws.ensure_runtime_dirs()
    for expected in (
        ws.warehouse_dir,
        ws.dbt_logs_dir,
        ws.parquet_raw_dir,
        ws.parquet_marts_dir,
        ws.slides_dir,
    ):
        assert expected.is_dir()


def test_enforce_git_boundary_rules(tmp_path: Path) -> None:
    # Outside any Git repository: non-demo client is allowed.
    external_ws = ClientWorkspace("acme", clients_root=tmp_path / "external_clients")
    external_ws.enforce_git_boundary()

    # Inside a Git repository:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".gitignore").write_text("clients_local/\n", encoding="utf-8")

    # 1. demo slug is exempt even when not ignored.
    demo_ws = ClientWorkspace("demo", clients_root=repo / "clients")
    demo_ws.enforce_git_boundary()

    # 2. non-demo slug inside tracked location fails with WorkspaceSecurityError.
    tracked_ws = ClientWorkspace("acme", clients_root=repo / "clients")
    with pytest.raises(WorkspaceSecurityError, match="not ignored by Git"):
        tracked_ws.enforce_git_boundary()

    # 3. non-demo slug inside gitignored directory is allowed.
    ignored_ws = ClientWorkspace("acme", clients_root=repo / "clients_local")
    ignored_ws.enforce_git_boundary()


def test_acquire_lock_blocks_concurrent_writer_and_releases(tmp_path: Path) -> None:
    ws = ClientWorkspace("acme", clients_root=tmp_path)

    # Acquire lock in a child process and verify this process fails fast with WorkspaceLockError.
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import sys\n"
                "from exodus.config import ClientWorkspace\n"
                f"ws = ClientWorkspace('acme', clients_root={str(tmp_path)!r})\n"
                "with ws.acquire_lock():\n"
                "    print('LOCKED', flush=True)\n"
                "    sys.stdin.read()\n"
            ),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        line = holder.stdout.readline().strip()
        assert line == "LOCKED"
        with (
            pytest.raises(WorkspaceLockError, match="already holds the lock"),
            ws.acquire_lock(),
        ):
            pass
    finally:
        if holder.stdin is not None:
            holder.stdin.close()
        holder.wait(timeout=5)

    # After child releases lock, acquisition succeeds cleanly.
    with ws.acquire_lock() as lock_path:
        assert lock_path == ws.lock_file
        assert lock_path.is_file()
