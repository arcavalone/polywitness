"""ES256 WebAuthn for a desktop-confirmed credential. No attestation trust."""

import base64
import hashlib
import json
from dataclasses import replace
from secrets import compare_digest

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from .phone import Phone


def encode(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def require(condition):
    if not condition:
        raise ValueError("Phone verification failed")


def decode(value, limit):
    require(type(value) is str and value.isascii() and 0 < len(value) <= 2 * limit)
    raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    require(len(raw) <= limit and encode(raw) == value)
    return raw


def parse(pairs):
    obj = dict(pairs)
    require(len(pairs) == len(obj))
    return obj


def public(spki):
    try:
        raw = decode(spki, 256)
        key = serialization.load_der_public_key(raw)
        require(
            isinstance(key, ec.EllipticCurvePublicKey) and isinstance(key.curve, ec.SECP256R1)
        )
        require(
            key.public_bytes(
                serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
            )
            == raw
        )
        return key
    except UnsupportedAlgorithm as exc:
        raise ValueError("Unsupported phone key") from exc


def common(data, rp, origin, challenge, create):
    require(type(data) is dict)
    client = decode(data.get("client"), 4096)
    auth = decode(data.get("auth"), 4096)
    info = json.loads(client.decode(), object_pairs_hook=parse)
    require(
        type(info) is dict
        and info.get("type") == ("webauthn.create" if create else "webauthn.get")
    )
    require(
        info.get("challenge") == challenge
        and info.get("origin") == origin
        and info.get("crossOrigin", False) is False
        and "topOrigin" not in info
    )
    require(len(auth) >= 37 and compare_digest(auth[:32], hashlib.sha256(rp.encode()).digest()))
    flags = auth[32]
    require(flags & 5 == 5 and bool(flags & 64) == create and (not flags & 16 or flags & 8))
    return auth, client, int.from_bytes(auth[33:37], "big")


def register(data, rp, origin, challenge):
    auth, _, counter = common(data, rp, origin, challenge, True)
    cid = decode(data.get("id"), 1023)
    require(
        len(auth) > 55 + len(cid)
        and int.from_bytes(auth[53:55], "big") == len(cid)
        and compare_digest(auth[55 : 55 + len(cid)], cid)
    )
    public(data.get("spki"))
    return Phone(rp, data["id"], data["spki"], counter)


def verify(data, phone, origin, challenge):
    require(type(data) is dict and data.get("id") == phone.id)
    auth, client, counter = common(data, phone.rp, origin, challenge, False)
    require((counter == phone.counter == 0) or counter > phone.counter)
    try:
        public(phone.spki).verify(
            decode(data.get("sig"), 80),
            auth + hashlib.sha256(client).digest(),
            ec.ECDSA(hashes.SHA256()),
        )
    except InvalidSignature as exc:
        raise ValueError("Phone verification failed") from exc
    return replace(phone, counter=counter)
