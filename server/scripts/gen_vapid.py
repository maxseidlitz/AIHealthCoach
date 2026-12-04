"""Generate a VAPID key pair for Web Push (docs/setup-push.md).

Usage (from ``server/``)::

    python -m scripts.gen_vapid

Prints ``VAPID_PUBLIC_KEY`` / ``VAPID_PRIVATE_KEY`` lines for ``.env``: the private key as the
base64url raw 32-byte scalar (accepted by py_vapid ``Vapid.from_string``), the public key as the
base64url uncompressed P-256 point, i.e. the ``applicationServerKey`` of ``pushManager.subscribe``.
VAPID: https://www.rfc-editor.org/rfc/rfc8292 (key format section 3.2: P-256, uncompressed point).
The private key goes only into ``.env``; never commit it.
"""

from __future__ import annotations

import base64
import sys

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def generate() -> tuple[str, str]:
    """Return ``(public_key, private_key)`` as base64url strings."""
    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_numbers().private_value.to_bytes(32, "big")
    public = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return _b64url(public), _b64url(private)


def main() -> int:
    public, private = generate()
    print(f"VAPID_PUBLIC_KEY={public}")
    print(f"VAPID_PRIVATE_KEY={private}")
    print("VAPID_SUBJECT=mailto:you@example.com  # replace with your address", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
