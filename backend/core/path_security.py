"""
Path traversal protection and filename/session validation utilities for Veridocs.
Ensures all file reads, writes, and deletions stay strictly within the canonical UPLOAD_DIR.
"""

import re
from pathlib import Path, PurePosixPath, PureWindowsPath

# Allows UUIDs, demo-session, session-123, alphanumeric with '.', '_', '-' (no '..' or separators)
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class PathSecurityError(ValueError):
    """Raised when a filename, session ID, or resolved path violates upload directory boundaries."""


def validate_session_id(session_id: str) -> str:
    """
    Validate an untrusted session_id before using it in filenames or paths.
    Preserves legitimate formats (UUIDs, 'demo-session', 'session-123', etc.)
    while rejecting path traversal, separators, null bytes, and empty values.
    """
    if not isinstance(session_id, str) or not session_id or not session_id.strip():
        raise PathSecurityError("Invalid session_id: must be a non-empty string.")
    if "\x00" in session_id:
        raise PathSecurityError("Invalid session_id: null byte is not permitted.")
    if "/" in session_id or "\\" in session_id or ".." in session_id:
        raise PathSecurityError("Invalid session_id: path separators or traversal sequences are not permitted.")
    if not _SESSION_ID_RE.match(session_id):
        raise PathSecurityError(
            "Invalid session_id: must start with an alphanumeric character and contain only letters, digits, '.', '_', or '-'."
        )
    return session_id


def sanitize_filename(name: str) -> str:
    """
    Extract and validate a safe single-component filename.
    Handles both Unix ('/') and Windows ('\\') path separators regardless of OS,
    and rejects traversal attempts, absolute paths, null bytes, and directory-only names.
    """
    if not isinstance(name, str) or not name or not name.strip():
        raise PathSecurityError("Invalid filename: must be a non-empty string.")
    if len(name) > 255:
        raise PathSecurityError("Invalid filename: exceeds maximum length of 255 characters.")
    if "\x00" in name:
        raise PathSecurityError("Invalid filename: null byte is not permitted.")

    # Reject explicit traversal segments, absolute paths, or directory separators
    if "/" in name or "\\" in name:
        raise PathSecurityError("Invalid filename: path separators are not permitted.")

    win_path = PureWindowsPath(name)
    posix_path = PurePosixPath(name)
    if win_path.drive or win_path.is_absolute() or posix_path.is_absolute():
        raise PathSecurityError("Invalid filename: absolute paths are not permitted.")

    # Defense-in-depth basename extraction across both path flavors
    basename = PureWindowsPath(PurePosixPath(name).name).name
    if not basename or not basename.strip() or basename in (".", "..") or basename != name:
        raise PathSecurityError("Invalid filename: directory-only or malformed name.")

    return basename


def resolve_upload_path(base_dir: Path, name: str) -> Path:
    """
    Resolve a filename within the canonical upload directory and verify it cannot escape base_dir.

    - Canonicalizes base_dir with Path.resolve().
    - Validates/sanitizes the filename across Unix and Windows path conventions.
    - Resolves symlinks on the target path and verifies Path.is_relative_to(base_resolved).
    - Prevents base_dir itself from being treated as a file.
    """
    base_resolved = Path(base_dir).resolve()
    safe_name = sanitize_filename(name)

    candidate = base_resolved / safe_name
    resolved_target = candidate.resolve()

    if resolved_target == base_resolved:
        raise PathSecurityError("Invalid path: target resolves to upload directory itself.")
    if not resolved_target.is_relative_to(base_resolved):
        raise PathSecurityError("Invalid path: resolved target escapes upload directory.")

    return resolved_target


def resolve_session_upload_path(base_dir: Path, session_id: str, filename: str) -> Path:
    """Validate both session_id and filename and resolve '{session_id}_{filename}' within base_dir."""
    valid_sid = validate_session_id(session_id)
    safe_filename = sanitize_filename(filename)
    return resolve_upload_path(base_dir, f"{valid_sid}_{safe_filename}")
