"""Errors for GitHub installation lifecycle and repository synchronization.

These are service-layer errors. An API layer added later maps them to HTTP
statuses (claimed/conflict -> 409, not-active -> 409, identity -> 400/403).
Messages never contain tokens or sensitive GitHub response data.
"""

from __future__ import annotations


class InstallationAlreadyClaimedError(PermissionError):
    """The GitHub installation is already associated with another organization."""


class InstallationIdentityMismatchError(ValueError):
    """GitHub returned an installation identity that does not match the request."""


class InstallationNotActiveError(ValueError):
    """The installation is suspended, deleted, or otherwise not usable."""


class InstallationNotFoundForLifecycleError(ValueError):
    """A lifecycle event arrived for an installation we have no row for.

    We never create an association from a bare event: association requires
    an authorized organization context (see the lifecycle service).
    """


class RepositoryOwnershipConflictError(PermissionError):
    """GitHub reports a repository that our records assign to another tenant
    or another installation. Synchronization refuses to touch it."""
