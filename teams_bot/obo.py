"""Parallel multi-resource On-Behalf-Of token acquisition.

Resource → scope mapping is consumed by ``acquire_all`` to fan out OBO calls
in parallel via :mod:`msal` with certificate auth. The certificate is loaded
from a PFX (Key Vault projects certificates as base64-PFX) and split into a
PEM private key + SHA-1 thumbprint at first use (DD-05).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
from typing import Optional

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs12
from msal import ConfidentialClientApplication

logger = logging.getLogger(__name__)


# Per-surface OBO scope mapping. Sourced from research doc lines 483-489
# (Configuration Examples block) and DD-04 in the plan.
RESOURCES: dict[str, list[str]] = {
    "arm":     ["https://management.azure.com/.default"],
    "graph":   ["https://graph.microsoft.com/.default"],
    "foundry": ["https://ai.azure.com/.default"],
    "bap":     ["https://api.bap.microsoft.com/.default"],
    "fabric":  ["https://api.fabric.microsoft.com/.default"],
}


class OboError(Exception):
    """Raised when any OBO leg fails; siblings are cancelled by the runner."""


# Cached cert material — populated once on first ``_load_cert`` call.
_CERT_MATERIAL: Optional[tuple[str, str]] = None
_CCA: Optional[ConfidentialClientApplication] = None


def _read_pfx_bytes() -> bytes:
    """Read PFX bytes from ``OBO_CERT_PFX_PATH`` (file) or ``OBO_CERT_PFX_B64`` (env)."""
    path = os.getenv("OBO_CERT_PFX_PATH")
    if path:
        with open(path, "rb") as f:
            return f.read()
    b64 = os.environ["OBO_CERT_PFX_B64"]
    return base64.b64decode(b64)


def _load_cert() -> tuple[str, str]:
    """Return ``(thumbprint_hex, private_key_pem)``; cached after first call.

    SHA-1 is intentional: it is the X5T thumbprint format that MSAL and Entra
    require for certificate-based confidential clients.
    """
    global _CERT_MATERIAL
    if _CERT_MATERIAL is not None:
        return _CERT_MATERIAL

    pfx_bytes = _read_pfx_bytes()
    private_key, cert, _ = pkcs12.load_key_and_certificates(pfx_bytes, password=None)
    if private_key is None or cert is None:
        raise OboError("PFX did not yield both a private key and a certificate")

    thumbprint = hashlib.sha1(  # noqa: S324 — X5T format requires SHA-1
        cert.public_bytes(serialization.Encoding.DER)
    ).hexdigest()
    pem_key = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()

    _CERT_MATERIAL = (thumbprint, pem_key)
    return _CERT_MATERIAL


def _get_cca() -> ConfidentialClientApplication:
    """Lazy-build the MSAL confidential client. Avoids env reads at import time."""
    global _CCA
    if _CCA is not None:
        return _CCA

    thumbprint, pem_key = _load_cert()
    _CCA = ConfidentialClientApplication(
        client_id=os.environ["BOT_APP_ID"],
        client_credential={"thumbprint": thumbprint, "private_key": pem_key},
        authority=f"https://login.microsoftonline.com/{os.environ['TENANT_ID']}",
    )
    return _CCA


async def acquire_all(user_assertion: str) -> dict[str, str]:
    """Acquire OBO tokens for every entry in :data:`RESOURCES` in parallel.

    Raises :class:`OboError` on the first failure; ``asyncio.gather`` cancels
    the still-pending sibling acquisitions.
    """
    loop = asyncio.get_running_loop()
    cca = _get_cca()

    async def one(name: str, scopes: list[str]) -> tuple[str, str]:
        result = await loop.run_in_executor(
            None, lambda: cca.acquire_token_on_behalf_of(user_assertion, scopes)
        )
        if "access_token" not in result:
            raise OboError(f"{name}: {result.get('error_description')}")
        return name, result["access_token"]

    pairs = await asyncio.gather(
        *[one(n, s) for n, s in RESOURCES.items()],
        return_exceptions=False,
    )
    return dict(pairs)
