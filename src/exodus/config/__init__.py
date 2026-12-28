"""Configuration: per-client workspace resolution and ``brand.yaml`` validation."""

from exodus.config.brand import BrandConfig, BrandConfigError, load_brand_config, parse_brand_config
from exodus.config.workspace import (
    CLIENT_SLUG_PATTERN,
    CLIENTS_ROOT_ENV,
    RESERVED_SLUGS,
    ClientWorkspace,
    InvalidClientSlugError,
    WorkspaceError,
    WorkspaceLockError,
    WorkspacePathError,
    WorkspaceSecurityError,
    resolve_clients_root,
    validate_client_slug,
)

__all__ = [
    "CLIENTS_ROOT_ENV",
    "CLIENT_SLUG_PATTERN",
    "RESERVED_SLUGS",
    "BrandConfig",
    "BrandConfigError",
    "ClientWorkspace",
    "InvalidClientSlugError",
    "WorkspaceError",
    "WorkspaceLockError",
    "WorkspacePathError",
    "WorkspaceSecurityError",
    "load_brand_config",
    "parse_brand_config",
    "resolve_clients_root",
    "validate_client_slug",
]
