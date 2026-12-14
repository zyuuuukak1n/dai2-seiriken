"""Generate a VAPID keypair (URL-safe base64) for Web Push notifications."""

from __future__ import annotations

import base64

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import serialization


def generate_vapid_keys() -> tuple[str, str]:
    private_key = ec.generate_private_key(ec.SECP256R1())
    private_value = private_key.private_numbers().private_value
    private_bytes = private_value.to_bytes(32, byteorder="big")
    public_bytes = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    priv_b64 = base64.urlsafe_b64encode(private_bytes).rstrip(b"=").decode("ascii")
    pub_b64 = base64.urlsafe_b64encode(public_bytes).rstrip(b"=").decode("ascii")
    return pub_b64, priv_b64


if __name__ == "__main__":
    pub, priv = generate_vapid_keys()
    print("# Add the following lines to your .env file (DO NOT commit to Git):")
    print(f"VAPID_PUBLIC_KEY={pub}")
    print(f"VAPID_PRIVATE_KEY={priv}")
    print("VAPID_SUBJECT=mailto:admin@example.com")
