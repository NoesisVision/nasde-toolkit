"""Sandbox setup steps shared by the configurable agents."""

from __future__ import annotations

import logging
import shlex
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from harbor.environments.base import BaseEnvironment

logger = logging.getLogger(__name__)


async def ensure_dns_resolution(environment: BaseEnvironment, dns_fix_command: str) -> None:
    """Run the agent's DNS fix command, which prepends public resolvers if its API host does not resolve.

    Cloud sandboxes (Daytona, Modal, etc.) may land on runners whose DNS
    resolvers cannot reach whitelisted domains. Prepending Google/Cloudflare
    public resolvers fixes this without affecting local Docker environments
    (Docker regenerates resolv.conf on start).
    """
    result = await environment.exec(command=dns_fix_command)
    if result.return_code == 0:
        logger.debug("DNS resolution fix applied")
    else:
        logger.warning("DNS resolution fix failed: %s", result.stderr)


async def upload_sandbox_files(environment: BaseEnvironment, uploads: Iterable[tuple[str, str]]) -> None:
    """Upload each (container path, host path) pair, creating the container parent dir first."""
    for target_path, source_path in uploads:
        resolved = Path(source_path).resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"sandbox_files: source '{source_path}' (resolved to '{resolved}') does not exist")
        parent_dir = str(PurePosixPath(target_path).parent)
        await environment.exec(command=f"mkdir -p {shlex.quote(parent_dir)}")
        await environment.upload_file(source_path=resolved, target_path=target_path)
