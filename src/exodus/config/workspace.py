"""Per-client workspace resolution, slug validation, and isolation guardrails.

Every command resolves paths exclusively through :class:`ClientWorkspace` so that:

* ``client_slug`` is validated once (regex + reserved names),
* every derived path is resolved and asserted to stay inside ``clients_root``
  (symlinks that escape the root are rejected),
* non-``demo`` clients cannot live in a Git-tracked location, and
* two concurrent runs of the same client are prevented by an advisory lock.

See docs/SYSTEM_DESIGN.md section 4 and docs/DATA_CONTRACTS.md section 1.0.
"""

from __future__ import annotations

import fcntl
import os
import re
import subprocess
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

CLIENT_SLUG_PATTERN = r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$"
CLIENT_SLUG_RE = re.compile(CLIENT_SLUG_PATTERN)
RESERVED_SLUGS: frozenset[str] = frozenset({"con", "nul", "prn", "aux", "tmp", "shared", "all"})
DEMO_SLUG = "demo"
CLIENTS_ROOT_ENV = "EXODUS_CLIENTS_ROOT"
DEFAULT_CLIENTS_ROOT = Path("clients")


class WorkspaceError(ValueError):
    """Base class for workspace resolution and guardrail failures."""


class InvalidClientSlugError(WorkspaceError):
    """The client slug fails the slug regex or is a reserved name."""


class WorkspacePathError(WorkspaceError):
    """A derived path escapes the resolved clients root (path traversal or symlink)."""


class WorkspaceSecurityError(WorkspaceError):
    """A non-demo client directory is inside a Git repository and not ignored."""


class WorkspaceLockError(RuntimeError):
    """Another Exodus process already holds the per-client lock."""


def validate_client_slug(client_slug: str) -> str:
    """Return ``client_slug`` unchanged if valid, else raise :class:`InvalidClientSlugError`."""
    if not isinstance(client_slug, str) or not CLIENT_SLUG_RE.fullmatch(client_slug):
        raise InvalidClientSlugError(
            f"Invalid client_slug {client_slug!r}: must match {CLIENT_SLUG_PATTERN} "
            "(1-40 chars, lowercase letters, digits, and inner hyphens only)."
        )
    if client_slug in RESERVED_SLUGS:
        raise InvalidClientSlugError(
            f"Invalid client_slug {client_slug!r}: reserved name "
            f"(reserved: {', '.join(sorted(RESERVED_SLUGS))})."
        )
    return client_slug


def resolve_clients_root(
    clients_root: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Resolve clients root: explicit arg, then ``EXODUS_CLIENTS_ROOT``, then ``./clients``."""
    environ = os.environ if env is None else env
    if clients_root is not None and str(clients_root).strip():
        candidate = Path(clients_root)
    elif environ.get(CLIENTS_ROOT_ENV, "").strip():
        candidate = Path(environ[CLIENTS_ROOT_ENV].strip())
    else:
        candidate = DEFAULT_CLIENTS_ROOT
    return candidate.expanduser().resolve(strict=False)


class ClientWorkspace:
    """Validated, traversal-safe view of ``<clients_root>/<client_slug>/``."""

    def __init__(
        self,
        client_slug: str,
        clients_root: str | os.PathLike[str] | None = None,
        *,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self._client_slug = validate_client_slug(client_slug)
        self._clients_root = resolve_clients_root(clients_root, env)
        # Validate the client directory itself eagerly so misconfiguration fails fast.
        self._client_dir = self._contained(self._clients_root / self._client_slug)
        if self._client_dir == self._clients_root:
            raise WorkspacePathError("client directory must not equal the clients root")

    def __repr__(self) -> str:
        return (
            f"ClientWorkspace(client_slug={self._client_slug!r}, "
            f"clients_root={str(self._clients_root)!r})"
        )

    # ------------------------------------------------------------------ core
    @property
    def client_slug(self) -> str:
        return self._client_slug

    @property
    def clients_root(self) -> Path:
        return self._clients_root

    @property
    def is_demo(self) -> bool:
        return self._client_slug == DEMO_SLUG

    def _contained(self, path: Path) -> Path:
        resolved = path.resolve(strict=False)
        if not resolved.is_relative_to(self._clients_root):
            raise WorkspacePathError(
                f"Resolved path {resolved} escapes clients root {self._clients_root} "
                "(path traversal or symlink outside the clients root)."
            )
        return resolved

    def path(self, *parts: str) -> Path:
        """Return a traversal-checked path under the client directory."""
        candidate = self._clients_root / self._client_slug
        for part in parts:
            candidate = candidate / part
        resolved = self._contained(candidate)
        client_dir = self._contained(self._clients_root / self._client_slug)
        if not resolved.is_relative_to(client_dir):
            raise WorkspacePathError(
                f"Resolved path {resolved} escapes client directory {client_dir}."
            )
        return resolved

    def relative(self, path: Path) -> str:
        """Return ``path`` relative to the client directory as a POSIX string."""
        return path.resolve(strict=False).relative_to(self.client_dir).as_posix()

    # --------------------------------------------------------------- inputs
    @property
    def client_dir(self) -> Path:
        return self._contained(self._clients_root / self._client_slug)

    @property
    def brand_yaml(self) -> Path:
        return self.path("brand.yaml")

    @property
    def raw_dir(self) -> Path:
        return self.path("raw")

    @property
    def seeds_dir(self) -> Path:
        return self.path("seeds")

    @property
    def shopify_orders_csv(self) -> Path:
        return self.path("raw", "shopify_orders.csv")

    @property
    def meta_ads_csv(self) -> Path:
        return self.path("raw", "meta_ads.csv")

    @property
    def google_ads_csv(self) -> Path:
        return self.path("raw", "google_ads.csv")

    @property
    def campaign_utm_map_csv(self) -> Path:
        return self.path("seeds", "campaign_utm_map.csv")

    # -------------------------------------------------------------- runtime
    @property
    def warehouse_dir(self) -> Path:
        return self.path("warehouse")

    @property
    def duckdb_path(self) -> Path:
        return self.path("warehouse", f"{self._client_slug}.duckdb")

    @property
    def dbt_target_dir(self) -> Path:
        return self.path("warehouse", "dbt_target")

    @property
    def dbt_logs_dir(self) -> Path:
        return self.path("warehouse", "dbt_target", "logs")

    @property
    def lock_file(self) -> Path:
        return self.path("warehouse", ".exodus.lock")

    @property
    def parquet_raw_dir(self) -> Path:
        return self.path("parquet", "raw")

    @property
    def parquet_marts_dir(self) -> Path:
        return self.path("parquet", "marts")

    @property
    def manifest_path(self) -> Path:
        return self.path("parquet", "raw", "_ingest_manifest.json")

    @property
    def output_dir(self) -> Path:
        return self.path("output")

    @property
    def slides_dir(self) -> Path:
        return self.path("output", "slides")

    def ensure_runtime_dirs(self) -> None:
        """Create the runtime directories (idempotent)."""
        for directory in (
            self.warehouse_dir,
            self.dbt_logs_dir,
            self.parquet_raw_dir,
            self.parquet_marts_dir,
            self.slides_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
            # Re-check after creation in case a component was a pre-existing symlink.
            self._contained(directory)

    # ------------------------------------------------------------ guardrails
    def enforce_git_boundary(self) -> None:
        """Refuse non-demo clients that live inside a Git repository without being ignored.

        The synthetic ``demo`` client is exempt. For every other slug the client directory
        must be outside any Git work tree, or ignored by Git (``git check-ignore``).
        """
        if self.is_demo:
            return
        client_dir = self.client_dir
        anchor = client_dir
        while not anchor.exists() and anchor != anchor.parent:
            anchor = anchor.parent
        try:
            top = subprocess.run(
                ["git", "-C", str(anchor), "rev-parse", "--show-toplevel"],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            return  # git is not installed, so the directory cannot be committed by Git.
        if top.returncode != 0 or not top.stdout.strip():
            return  # Not inside a Git work tree.
        toplevel = Path(top.stdout.strip()).resolve(strict=False)
        ignored = subprocess.run(
            ["git", "-C", str(toplevel), "check-ignore", "-q", "--", str(client_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        if ignored.returncode != 0:
            raise WorkspaceSecurityError(
                f"Refusing to use client directory {client_dir} for client_slug "
                f"{self._client_slug!r}: it is inside the Git repository at {toplevel} and is "
                "not ignored by Git. Real client data must never be committed. Use an external "
                "location via --clients-root / EXODUS_CLIENTS_ROOT (outside the repository), "
                "or the gitignored ./clients_local/ directory."
            )

    @contextmanager
    def acquire_lock(self) -> Iterator[Path]:
        """Hold a non-blocking exclusive ``flock`` on ``warehouse/.exodus.lock``."""
        self.warehouse_dir.mkdir(parents=True, exist_ok=True)
        lock_path = self.lock_file
        handle = open(lock_path, "a+", encoding="utf-8")  # noqa: SIM115 - held for the context
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            handle.close()
            raise WorkspaceLockError(
                f"Another Exodus run already holds the lock for client {self._client_slug!r} "
                f"({lock_path}). Wait for it to finish; concurrent runs of the same client are "
                "not allowed (DuckDB permits a single writer)."
            ) from exc
        try:
            handle.seek(0)
            handle.truncate()
            handle.write(f"{os.getpid()}\n")
            handle.flush()
            yield lock_path
        finally:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()
