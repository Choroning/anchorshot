"""Demo PKI for C2PA signing.

Production would use a certificate from a CA on the C2PA trust list. For the
demo we generate:
  * AnchorShot Demo Root CA  -> "AnchorShot Intake Signer" (credentials we issue)
  * Demo Device Vendor CA    -> "Demo Phone Camera" / "Demo AI Image Generator"
    (stand-ins for phone makers and AI generators, used only by seed data)
Both roots are configured as trust anchors in the verifier.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from .config import PKI_DIR


@dataclass
class SignerMaterial:
    chain_pem: bytes
    key_pem: bytes


def _name(org: str, cn: str) -> x509.Name:
    return x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "KR"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, org),
        x509.NameAttribute(NameOID.COMMON_NAME, cn),
    ])


def _ku(ca: bool) -> x509.KeyUsage:
    return x509.KeyUsage(
        digital_signature=True, key_cert_sign=ca, crl_sign=ca, content_commitment=False,
        key_encipherment=False, data_encipherment=False, key_agreement=False,
        encipher_only=False, decipher_only=False,
    )


def _make_root(org: str, cn: str):
    now = dt.datetime.now(dt.timezone.utc)
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name(org, cn)).issuer_name(_name(org, cn))
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(_ku(True), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    return key, cert


def _make_leaf(root_key, root_cert, org: str, cn: str) -> SignerMaterial:
    now = dt.datetime.now(dt.timezone.utc)
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name(org, cn)).issuer_name(root_cert.subject)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=730))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(_ku(False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.EMAIL_PROTECTION]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()), critical=False)
        .sign(root_key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    chain = cert.public_bytes(pem) + root_cert.public_bytes(pem)
    key_pem = key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return SignerMaterial(chain, key_pem)


def _write(path: Path, data: bytes) -> None:
    path.write_bytes(data)


def ensure_pki() -> None:
    """Create demo CAs and signers once; idempotent."""
    if (PKI_DIR / "trust_anchors.pem").exists():
        return
    pem = serialization.Encoding.PEM
    ol_key, ol_root = _make_root("AnchorShot", "AnchorShot Demo Root CA")
    vd_key, vd_root = _make_root("Demo Device Vendor", "Demo Device Vendor CA")
    signers = {
        "intake": _make_leaf(ol_key, ol_root, "AnchorShot", "AnchorShot Intake Signer"),
        "camera": _make_leaf(vd_key, vd_root, "Demo Device Vendor", "Demo Phone Camera"),
        "aigen": _make_leaf(vd_key, vd_root, "Demo AI Lab", "Demo AI Image Generator"),
        "rogue": _make_leaf(*_make_root("Unknown", "Unknown Root"), "Unknown", "Unverified Editor"),
    }
    for name, m in signers.items():
        _write(PKI_DIR / f"{name}_chain.pem", m.chain_pem)
        _write(PKI_DIR / f"{name}_key.pem", m.key_pem)
    _write(PKI_DIR / "trust_anchors.pem", ol_root.public_bytes(pem) + vd_root.public_bytes(pem))


def signer_material(name: str) -> SignerMaterial:
    ensure_pki()
    return SignerMaterial(
        (PKI_DIR / f"{name}_chain.pem").read_bytes(),
        (PKI_DIR / f"{name}_key.pem").read_bytes(),
    )


def trust_anchors_pem() -> str:
    ensure_pki()
    return (PKI_DIR / "trust_anchors.pem").read_text()
