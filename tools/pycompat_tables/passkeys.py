"""passkeys: what 0.4.2 makes of a passkey ceremony (server/passkeys.py with py_webauthn), for the Rust server's checks.
One case a line, its fields separated by tabs.

An Origin: `name  site  origin  the sites of the account's passkeys  what site() says`, the text and the list as JSON.
A refusal where none of an account's passkeys was made at the page's address: `name  none  origin  sites  whether it
has an authenticator app  the words`. What a browser is asked: `name  options  ceremony  the account's passkeys as
stored  the options`, its challenge 64 bytes of 1. An answer:

  name  ceremony  rp_id  origin  challenge  handle  stored count  stored key  the answer  what 0.4.2 says

`ceremony` is `make`, `alone` (a sign-in with a passkey alone), `second` (after the password) or `fresh`; `other` after
one of the last three means the challenge is another account's. Bytes are hex, `-` for none. The answer is the JSON a
browser sends. What 0.4.2 says is `{"ok": ...}` or `{"no": [status, words, code]}`. Where Python itself, not the
library, raised, its words are left out. A new passkey's row has a last field. Where 0.4.2 takes it: `form` for bytes
after the attestation object, `key` for a public key that is none (a point off its curve), `-` otherwise. Where 0.4.2
refuses it: what 0.4.2 says of the same answer with its attestation statement made `none`, if it then takes it and the
rest is as a browser writes it, `-` otherwise.

The keys are made up and written here, and each signature is made here, so that the table is the same everywhere."""
import base64, copy, datetime, hashlib, json, os, random, struct, subprocess, sys, tempfile

CRATE = "server"
GZIP = True

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SEED, RANDOM = 10, 300

RP, ORIGIN = "health.example.com", "https://health.example.com"
HANDLE = "aGFuZGxlLW9mLWEtbWFkZS11cC1hY2NvdW50"

# ---------------------------------------------------------------- keys and signatures, the same on every machine

P = 2**256 - 2**224 + 2**192 + 2**96 - 1
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
     0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)


def add(a, b):
    if a is None:
        return b
    if b is None:
        return a
    if a[0] == b[0]:
        if (a[1] + b[1]) % P == 0:
            return None
        m = (3 * a[0] * a[0] - 3) * pow(2 * a[1], -1, P)
    else:
        m = (b[1] - a[1]) * pow(b[0] - a[0], -1, P)
    x = (m * m - a[0] - b[0]) % P
    return x, (m * (a[0] - x) - a[1]) % P


def times(k, point=G):
    out = None
    while k:
        if k & 1:
            out = add(out, point)
        point, k = add(point, point), k >> 1
    return out


def der(r, s):
    def whole(n):
        b = n.to_bytes((n.bit_length() + 8) // 8, "big")
        return bytes([2, len(b)]) + b
    body = whole(r) + whole(s)
    return bytes([0x30, len(body)]) + body


def sha(b):
    return hashlib.sha256(b).digest()


class Es256:
    alg = -7

    def __init__(self, seed):
        self.d = int.from_bytes(sha(b"es256" + seed), "big") % (N - 1) + 1
        self.x, self.y = times(self.d)
        self.point = b"\x04" + self.x.to_bytes(32, "big") + self.y.to_bytes(32, "big")

    def cose(self):
        return {1: 2, 3: -7, -1: 1, -2: self.x.to_bytes(32, "big"), -3: self.y.to_bytes(32, "big")}

    def sign(self, data):
        k = int.from_bytes(sha(b"nonce" + self.d.to_bytes(32, "big") + data), "big") % (N - 1) + 1
        r = times(k)[0] % N
        return der(r, pow(k, -1, N) * (int.from_bytes(sha(data), "big") + r * self.d) % N)


class EdDsa:
    alg = -8

    def __init__(self, seed):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        self.key = Ed25519PrivateKey.from_private_bytes(sha(b"ed25519" + seed))
        self.x = self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)

    def cose(self):
        return {1: 1, 3: -8, -1: 6, -2: self.x}

    def sign(self, data):
        return self.key.sign(data)


RSA_2048 = (int("e8fca1c9cb3876222d26a86c6cf2aaeffd7c69a1d0f4e81ca218b8be6c616128a25301a8be58eafa4592939c9494b86acebab5d1"
                "bb4a09874b30f3d775038da2960dd6a15362dafeacd80d0c33ee7e86de2390bc589d3226352b0108457af74713d2c2fb6e52a230"
                "8f1bf9234ecc96628c75ac10ac2905e2b1aee9d396feb297", 16),
            int("bca04a4c563a854e91ca3673eea7b2eb64afa080a01b4bb5141b5d3984f2f6d8418026812906a9bacda401bd740039bf0aef5a4b"
                "ca4381ed90dce27e540c175872db115069188b7f28c0d20a5cc1137e70f7e0986997e106dc219553ea24b10644dd31b1cf85f49c"
                "d132056e904db4257a42d59526e70dc4f5e7636e2c495997", 16))
RSA_1024 = (int("e7b803e4c473f759dec2f1ee5c39da1634ae7bb156372d4a853d2e8b046d402e9d177c283d3f5702afef067c59597188f305898e"
                "e372a44c989d054f0edbaa51", 16),
            int("c33e7cbf50e88ec82f6e99a0b6780760c9a6bf32c96af65fd34ede5210c4f1e1a3bb6da0750703532f2d34b9799671d66327e143"
                "2f91471a8f3c98ac1e424e99", 16))


class Rs256:
    alg = -257

    def __init__(self, primes=RSA_2048, e=65537):
        p, q = primes
        self.n, self.e = p * q, e
        self.d = pow(e, -1, (p - 1) * (q - 1))
        self.size = (self.n.bit_length() + 7) // 8

    def cose(self):
        return {1: 3, 3: -257, -1: self.n.to_bytes(self.size, "big"),
                -2: self.e.to_bytes((self.e.bit_length() + 7) // 8, "big")}

    def sign(self, data):
        info = bytes.fromhex("3031300d060960864801650304020105000420") + sha(data)
        padded = b"\x00\x01" + b"\xff" * (self.size - len(info) - 3) + b"\x00" + info
        return pow(int.from_bytes(padded, "big"), self.d, self.n).to_bytes(self.size, "big")


def certificate(public):
    """A certificate of a made-up authenticator, signed with a fixed Ed25519 key so that it is the same each time"""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.x509.oid import NameOID
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "a made-up authenticator")])
    made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(public).serial_number(7)
            .not_valid_before(datetime.datetime(2020, 1, 1)).not_valid_after(datetime.datetime(2040, 1, 1))
            .sign(Ed25519PrivateKey.from_private_bytes(sha(b"issuer")), None))
    return made.public_bytes(serialization.Encoding.DER)


def es_public(key):
    from cryptography.hazmat.primitives.asymmetric import ec
    return ec.EllipticCurvePublicNumbers(key.x, key.y, ec.SECP256R1()).public_key()


# ---------------------------------------------------------------- what a browser sends

def b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def cbor(value):
    import cbor2
    return cbor2.dumps(value)


class Answer:
    """The parts of one answer, each to be altered before it is put together"""

    def __init__(self, ceremony, key, challenge, count):
        self.ceremony, self.key, self.challenge = ceremony, key, challenge
        self.client = {"type": "webauthn.create" if ceremony == "make" else "webauthn.get",
                       "challenge": b64(challenge), "origin": ORIGIN, "crossOrigin": False}
        self.client_bytes = None   # written as they are, in place of `client`
        self.rp = RP
        self.flags = 0x45 if ceremony == "make" else 0x05
        self.count = count
        self.cid = sha(b"credential" + challenge)
        self.aaguid = bytes(16)
        self.cose = key.cose()
        self.cose_bytes = None
        self.extensions = b""
        self.tail = b""          # after the authenticator's data
        self.after = b""         # after the attestation object
        self.written = lambda fmt, statement, data: cbor({"fmt": fmt, "attStmt": statement, "authData": data})
        self.fmt, self.statement = "none", {}
        self.sign_with = key
        self.signature = lambda sig: sig
        self.handle = HANDLE
        self.top = {}            # replaces or adds to the answer's own fields
        self.response = {}       # and to its response's

    def client_json(self):
        return self.client_bytes if self.client_bytes is not None else json.dumps(self.client).encode()

    def auth_data(self):
        data = sha(self.rp.encode()) + bytes([self.flags]) + struct.pack(">I", self.count)
        if self.ceremony == "make" and self.flags & 0x40 or self.flags & 0x40 and self.cose_bytes is not None:
            data += self.aaguid + struct.pack(">H", len(self.cid)) + self.cid
            data += self.cose_bytes if self.cose_bytes is not None else cbor(self.cose)
        return data + self.extensions + self.tail

    def sent(self):
        data, client = self.auth_data(), self.client_json()
        if self.ceremony == "make":
            statement = self.statement(data, sha(client)) if callable(self.statement) else self.statement
            thing = self.written(self.fmt, statement, data)
            response = {"clientDataJSON": b64(client), "attestationObject": b64(thing + self.after),
                        "transports": ["internal", "hybrid", "carrier pigeon", 5, "internal"]}
        else:
            response = {"clientDataJSON": b64(client), "authenticatorData": b64(data),
                        "signature": b64(self.signature(self.sign_with.sign(data + sha(client)))),
                        "userHandle": self.handle}
        out = {"id": b64(self.cid), "rawId": b64(self.cid), "type": "public-key", "clientExtensionResults": {},
               "response": response}
        for changes, target in ((self.response, response), (self.top, out)):
            for name, value in changes.items():
                if value is DROPPED:
                    target.pop(name, None)
                else:
                    target[name] = value
        return out


DROPPED = object()


def flipped(data, at=-1, bit=1):
    out = bytearray(data)
    out[at] ^= bit
    return bytes(out)


def packed(key, alg=None, certified=None, signer=None, change=lambda s: s, extra=None):
    def statement(data, client_hash):
        out = {"alg": key.alg if alg is None else alg, "sig": change((signer or key).sign(data + client_hash))}
        if certified is not None:
            out["x5c"] = certified
        return {**out, **(extra or {})}
    return statement


def u2f(answer, leaf_key, chain, change=lambda s: s):
    def statement(data, client_hash):
        signed = b"\x00" + sha(answer.rp.encode()) + client_hash + answer.cid + answer.key.point
        return {"sig": change(leaf_key.sign(signed)), "x5c": chain}
    return statement


# ---------------------------------------------------------------- the cases

def setting(name, **values):
    def apply(a):
        for key, value in values.items():
            setattr(a, key, value)
    return name, apply


def client(name, **values):
    def apply(a):
        for key, value in values.items():
            if value is DROPPED:
                a.client.pop(key, None)
            else:
                a.client[key] = value
    return name, apply


def raw_client(name, make):
    def apply(a):
        a.client_bytes = make(a)
    return name, apply


def common():
    """The alterations both ceremonies take"""
    yield "ok", lambda a: None
    yield client("type-other", type="webauthn.other")
    yield client("type-number", type=5)
    yield client("type-missing", type=DROPPED)
    yield client("challenge-other", challenge=b64(bytes(64)))
    yield client("challenge-number", challenge=5)
    yield client("challenge-list", challenge=["a"])
    yield client("challenge-not-ascii", challenge="é")
    yield client("challenge-missing", challenge=DROPPED)
    yield client("origin-other", origin="https://other.example.com")
    yield client("origin-port", origin=ORIGIN + ":8443")
    yield client("origin-upper", origin=ORIGIN.upper())
    yield client("origin-dot", origin=ORIGIN + ".")
    yield client("origin-slash", origin=ORIGIN + "/")
    yield client("origin-list", origin=[ORIGIN])
    yield client("origin-quote", origin="a'\"\n\u2028")
    yield client("origin-lone", origin="\ud800")
    yield client("origin-missing", origin=DROPPED)
    yield client("cross-origin", crossOrigin=True, topOrigin="https://other.example.com")
    yield client("binding-present", tokenBinding={"status": "present", "id": 7})
    yield client("binding-supported", tokenBinding={"status": "supported"})
    yield client("binding-other", tokenBinding={"status": "not-supported"})
    yield client("binding-number", tokenBinding={"status": 1})
    yield client("binding-empty", tokenBinding={})
    yield client("binding-text", tokenBinding="x")
    yield client("binding-null", tokenBinding=None)
    yield raw_client("client-mark", lambda a: b"\xef\xbb\xbf" + json.dumps(a.client).encode())
    yield raw_client("client-repeated", lambda a: b'{"type":"x",' + json.dumps(a.client).encode()[1:])
    yield raw_client("client-nan", lambda a: b'{"x":NaN,' + json.dumps(a.client).encode()[1:])
    yield raw_client("client-list", lambda a: b"[1]")
    yield raw_client("client-cut", lambda a: json.dumps(a.client).encode()[:-1])
    yield raw_client("client-after", lambda a: json.dumps(a.client).encode() + b"x")
    yield raw_client("client-latin", lambda a: b'{"x":"\xff",' + json.dumps(a.client).encode()[1:])
    yield raw_client("client-deep", lambda a: b'{"x":' + b"[" * 100 + b"]" * 100 + b"," + json.dumps(a.client).encode()[1:])
    yield raw_client("client-deepest", lambda a: b'{"x":' + b"[" * 99 + b"]" * 99 + b"," + json.dumps(a.client).encode()[1:])
    yield raw_client("client-deep-broken", lambda a: b'}"[' + b"[" * 102)
    yield raw_client("client-brackets-in-text", lambda a: b'{"x":"' + b"[\\\"" * 150 + b'",' + json.dumps(a.client).encode()[1:])
    yield setting("rp-other", rp="other.example.com")
    yield "absent-user", lambda a: setattr(a, "flags", a.flags & ~0x01)
    yield "unverified-user", lambda a: setattr(a, "flags", a.flags & ~0x04)
    yield "backed-up-alone", lambda a: setattr(a, "flags", a.flags | 0x10)
    yield "backed-up", lambda a: setattr(a, "flags", a.flags | 0x18)
    yield "extension", lambda a: (setattr(a, "flags", a.flags | 0x80), setattr(a, "extensions", cbor({"credProtect": 2})))
    yield "extension-missing", lambda a: setattr(a, "flags", a.flags | 0x80)
    yield "extension-unflagged", setting("", extensions=cbor({"credProtect": 2}))[1]
    for name, value in (("extension-list", [1]), ("extension-number", 1)):
        yield name, lambda a, value=value: (setattr(a, "flags", a.flags | 0x80), setattr(a, "extensions", cbor(value)))
    yield setting("data-extra", tail=b"\x00")
    yield "data-short", lambda a: setattr(a, "ceremony_cut", True)
    for name in ("id", "rawId", "type", "response"):
        yield f"{name}-missing", lambda a, name=name: a.top.update({name: DROPPED})
        yield f"{name}-number", lambda a, name=name: a.top.update({name: 5})
    yield "id-other", lambda a: a.top.update(id=b64(b"other"))
    yield "id-padded", lambda a: a.top.update(id=b64(a.cid) + "=")
    yield "raw-id-padded", lambda a: a.top.update(rawId=b64(a.cid) + "=")
    yield "raw-id-one", lambda a: a.top.update(rawId="A")
    yield "raw-id-not-ascii", lambda a: a.top.update(rawId="é")
    yield "type-wrong", lambda a: a.top.update(type="password")
    yield "attachment-platform", lambda a: a.top.update(authenticatorAttachment="platform")
    yield "attachment-other", lambda a: a.top.update(authenticatorAttachment="usb")
    yield "attachment-number", lambda a: a.top.update(authenticatorAttachment=1)
    for name in ("clientDataJSON",):
        yield f"{name}-missing", lambda a, name=name: a.response.update({name: DROPPED})
        yield f"{name}-one", lambda a, name=name: a.response.update({name: "A"})
        yield f"{name}-number", lambda a, name=name: a.response.update({name: 5})


def making(key):
    yield from common()
    es = isinstance(key, Es256)
    yield "attestedless", lambda a: setattr(a, "flags", a.flags & ~0x40)
    yield setting("id-empty", cid=b"")
    yield setting("id-longest", cid=bytes(1023))
    yield setting("id-too-long", cid=bytes(1024))
    for name, value in (("attestationObject-missing", DROPPED), ("attestationObject-number", 5),
                        ("attestationObject-one", "A"), ("attestationObject-empty", ""), ("attestationObject-list", b64(b"\x80"))):
        yield name, lambda a, value=value: a.response.update(attestationObject=value)
    yield setting("object-extra", after=b"\x00")

    def longer(fmt, statement, data):
        """Each head of the outer object wider than it needs"""
        def text(t):
            return b"\x79" + struct.pack(">H", len(t)) + t.encode()
        return (b"\xba" + struct.pack(">I", 3) + text("fmt") + text(fmt) + text("attStmt") + cbor(statement)
                + text("authData") + b"\x5b" + struct.pack(">Q", len(data)) + data)
    yield setting("object-longer", written=longer)
    yield setting("object-indefinite",
                  written=lambda f, s, d: b"\xbf" + cbor({"fmt": f, "attStmt": s, "authData": d})[1:] + b"\xff")
    for name, value in (("transports-text", "usb"), ("transports-none", DROPPED)):
        yield name, lambda a, value=value: a.response.update(transports=value)
    yield "format-unknown", setting("", fmt="mystery")[1]
    yield "format-number", setting("", fmt=5)[1]
    yield "none-statement", setting("", statement={"sig": b"x"})[1]
    yield "none-statement-empty", setting("", statement={"x5c": []})[1]
    yield "none-statement-null", setting("", statement={"sig": None, "other": 1})[1]
    yield "statement-number", setting("", statement=5)[1]
    yield "statement-text", setting("", statement="none")[1]
    for format in ("tpm", "apple", "android-key", "android-safetynet"):
        yield f"format-{format}", setting("", fmt=format, statement={"sig": b"x", "alg": -7, "ver": "2.0"})[1]

    def self_signed(name, **given):
        return name, lambda a: (setattr(a, "fmt", "packed"), setattr(a, "statement", packed(a.key, **given)))
    yield self_signed("packed-self")
    yield self_signed("packed-self-signature", change=flipped)
    yield self_signed("packed-self-alg", alg=-257 if es else -7)
    yield self_signed("packed-self-empty-chain", certified=[])
    yield "packed-no-signature", setting("", fmt="packed", statement={"alg": key.alg})[1]
    yield "packed-no-alg", setting("", fmt="packed", statement={"sig": b"x"})[1]
    leaf = Es256(b"leaf")
    chain = [certificate(es_public(leaf))]
    yield self_signed("packed-certified", alg=-7, certified=chain, signer=leaf)
    yield self_signed("packed-certified-signature", alg=-7, certified=chain, signer=leaf, change=flipped)
    yield self_signed("packed-certified-alg", alg=-257, certified=chain, signer=leaf)
    yield self_signed("packed-certified-cut", alg=-7, certified=[chain[0][:-1]], signer=leaf)
    yield self_signed("packed-certified-more", alg=-7, certified=[chain[0] + b"\x00"], signer=leaf)
    yield self_signed("packed-certified-text", alg=-7, certified=["x"], signer=leaf)
    yield self_signed("packed-certified-two", alg=-7, certified=chain + [b"junk"], signer=leaf)

    def old(name, leaf_key, chain_of, **given):
        def apply(a):
            a.fmt = "fido-u2f"
            if not isinstance(a.key, Es256):
                a.statement = {"sig": b"x", "x5c": chain_of}
                return
            a.statement = u2f(a, leaf_key, chain_of, **given)
        return name, apply
    yield old("u2f", leaf, chain)
    yield old("u2f-signature", leaf, chain, change=flipped)
    yield old("u2f-two", leaf, chain * 2)
    yield old("u2f-rsa-leaf", leaf, [certificate(rsa_public(Rs256()))])
    yield old("u2f-other-curve", leaf, [certificate(p384_public())])
    yield "u2f-aaguid", lambda a: (old("", leaf, chain)[1](a), setattr(a, "aaguid", bytes(15) + b"\x01"))
    yield "u2f-no-chain", setting("", fmt="fido-u2f", statement={"sig": b"x"})[1]
    yield "u2f-no-signature", setting("", fmt="fido-u2f", statement={"x5c": chain})[1]

    def keyed(name, **changes):
        def apply(a):
            for label, value in changes.items():
                label = int(label[1:]) * (-1 if label[0] == "m" else 1)
                if value is DROPPED:
                    a.cose.pop(label, None)
                else:
                    a.cose[label] = value
        return name, apply
    yield keyed("key-no-kty", k1=DROPPED)
    yield keyed("key-kty-zero", k1=0)
    yield keyed("key-kty-text", k1="OKP")
    yield keyed("key-kty-other", k1=4)
    yield keyed("key-kty-mixed", k1=2 if not es else 3)
    yield keyed("key-no-alg", k3=DROPPED)
    yield keyed("key-alg-zero", k3=0)
    yield keyed("key-alg-pss", k3=-37)
    yield keyed("key-alg-es512", k3=-36)
    yield keyed("key-alg-text", k3="ES256")
    yield keyed("key-alg-swapped", k3=-8 if es else -7)
    yield keyed("key-extra", k9=b"x")
    if es:
        yield keyed("key-curve", m1=2)
        yield keyed("key-no-curve", m1=DROPPED)
        yield keyed("key-off-curve", m3=flipped(key.cose()[-3]))
        yield keyed("key-no-y", m3=DROPPED)
        yield keyed("key-x-empty", m2=b"")
        yield keyed("key-x-long", m2=b"\x01" + key.cose()[-2])
        yield keyed("key-x-padded", m2=b"\x00" + key.cose()[-2])
    elif isinstance(key, EdDsa):
        yield keyed("key-curve", m1=1)
        yield keyed("key-short", m2=key.x[:-1])
        yield keyed("key-long", m2=key.x + b"\x00")
        yield keyed("key-no-x", m2=DROPPED)
    else:
        small = Rs256(RSA_1024)
        yield "key-small", lambda a: setattr(a, "cose", small.cose())
        yield keyed("key-n-zeros", m1=b"\x00" + key.cose()[-1])
        yield keyed("key-e-one", m2=b"\x01")
        yield keyed("key-e-even", m2=b"\x01\x00\x00")
        yield keyed("key-e-three", m2=b"\x03")
        yield keyed("key-e-huge", m2=b"\x01\x00\x00\x00\x00\x01")
        yield keyed("key-no-e", m2=DROPPED)
    yield "key-not-shortest", lambda a: setattr(a, "cose_bytes", b"\xb8" + bytes([len(a.cose)]) + cbor(a.cose)[1:])
    yield "key-indefinite", lambda a: setattr(a, "cose_bytes", b"\xbf" + cbor(a.cose)[1:] + b"\xff")
    yield "key-repeated", lambda a: setattr(a, "cose_bytes", bytes([0xa1 + len(a.cose)]) + cbor(a.cose)[1:] + b"\x01\x02")
    yield "key-list", setting("", cose_bytes=cbor([1, 2]))[1]
    yield "key-nothing", setting("", cose_bytes=b"")[1]


def rsa_public(key):
    from cryptography.hazmat.primitives.asymmetric import rsa
    return rsa.RSAPublicNumbers(key.e, key.n).public_key()


def p384_public():
    from cryptography.hazmat.primitives.asymmetric import ec
    return ec.derive_private_key(int.from_bytes(sha(b"p384"), "big"), ec.SECP384R1()).public_key()


def using(key, other):
    yield from common()

    def signed(name, change):
        return name, lambda a: setattr(a, "signature", change)
    yield signed("signature-bit", flipped)
    yield signed("signature-first", lambda s: flipped(s, 0))
    yield signed("signature-cut", lambda s: s[:-1])
    yield signed("signature-extra", lambda s: s + b"\x00")
    yield signed("signature-empty", lambda s: b"")
    if isinstance(key, Es256):
        yield signed("signature-long-form", lambda s: b"\x30\x81" + s[1:])
        yield signed("signature-high", lambda s: der(*high(s)))
        yield signed("signature-padded", lambda s: bytes([0x30, s[1] + 1, 2, s[3] + 1, 0]) + s[4:])
    yield setting("signature-other-key", sign_with=other)
    for name, value in (("signature-missing", DROPPED), ("signature-number", 5), ("signature-one", "A")):
        yield name, lambda a, value=value: a.response.update(signature=value)
    for name, value in (("authenticatorData-missing", DROPPED), ("authenticatorData-number", 5),
                        ("authenticatorData-one", "A"), ("authenticatorData-empty", "")):
        yield name, lambda a, value=value: a.response.update(authenticatorData=value)
    for name, value in (("handle-none", None), ("handle-empty", ""), ("handle-zero", 0), ("handle-one", 1),
                        ("handle-other", b64(b"someone else")), ("handle-list", []), ("handle-padded", HANDLE + "=="),
                        ("handle-missing", DROPPED)):
        yield name, lambda a, value=value: a.response.update(userHandle=value)
    yield setting("count-equal", count=5)
    yield setting("count-less", count=4)
    yield setting("count-zero", count=0)
    yield setting("count-most", count=0xFFFFFFFF)
    yield "attested-in-use", lambda a: (setattr(a, "flags", a.flags | 0x40), setattr(a, "cose_bytes", cbor(a.cose)))
    yield "attested-cut", lambda a: setattr(a, "flags", a.flags | 0x40)


def high(sig):
    r_len = sig[3]
    r = int.from_bytes(sig[4:4 + r_len], "big")
    s = int.from_bytes(sig[6 + r_len:], "big")
    return r, N - s


def alterations(rng, answer):
    """One byte of one part of the answer altered, dropped or added, and the name of the part"""
    sent = answer.sent()
    parts = [k for k, v in sent["response"].items() if isinstance(v, str)]
    part = rng.choice(parts)
    raw = bytearray(base64.urlsafe_b64decode(sent["response"][part] + "==="))
    how = rng.choice(("flip", "flip", "flip", "set", "drop", "add", "cut"))
    at = rng.randrange(len(raw)) if raw else 0
    if how == "flip" and raw:
        raw[at] ^= 1 << rng.randrange(8)
    elif how == "set" and raw:
        raw[at] = rng.choice((0, 0x1f, 0x22, 0x5b, 0x7b, 0x80, 0x9f, 0xa0, 0xbf, 0xf6, 0xff, rng.randrange(256)))
    elif how == "drop" and raw:
        del raw[at]
    elif how == "cut":
        del raw[at:]
    else:
        raw.insert(at, rng.randrange(256))
    sent["response"][part] = b64(bytes(raw))
    return sent


def cases(seed, many):
    """(name, ceremony, key, count stored, the answer, the challenge)"""
    rng = random.Random(seed)
    keys = {"es256": Es256(b"one"), "eddsa": EdDsa(b"one"), "rs256": Rs256()}
    others = {"es256": Es256(b"two"), "eddsa": EdDsa(b"two"), "rs256": Rs256(RSA_1024)}

    def challenge(name):
        return hashlib.sha512(name.encode()).digest()

    for label, key in keys.items():
        # what is about the answer's shape is the same for every key: asked of one
        for ceremony, listed, count, sent_count in (("make", making(key), 0, 0),
                                                    ("second", using(key, others[label]), 5, 6)):
            for name, apply in listed:
                if label != "es256" and not name.startswith(("ok", "key", "signature", "packed")):
                    continue
                full = f"{label}-{ceremony}-{name}"
                answer = Answer(ceremony, key, challenge(full), sent_count)
                apply(answer)
                if getattr(answer, "ceremony_cut", False):
                    whole = answer.auth_data
                    answer.auth_data = lambda whole=whole: whole()[:36]
                yield full, ceremony, key, count, answer.sent(), answer.challenge
        for ceremony in ("alone", "fresh", "second other", "fresh other"):
            for name, flags, count, sent_count in (("ok", 0x05, 0, 0), ("unverified", 0x01, 0, 1),
                                                   ("counting", 0x05, 7, 8), ("counted-back", 0x05, 7, 0)):
                full = f"{label}-{ceremony.replace(' ', '-')}-{name}"
                answer = Answer("get", key, challenge(full), sent_count)
                answer.flags = flags
                yield full, ceremony, key, count, answer.sent(), answer.challenge
    for i in range(many):
        label = rng.choice(list(keys))
        key = keys[label]
        ceremony = rng.choice(("make", "second"))
        full = f"random-{i}-{label}-{ceremony}"
        answer = Answer(ceremony, key, challenge(full), 0 if ceremony == "make" else 6)
        yield full, ceremony, key, 0 if ceremony == "make" else 5, alterations(rng, answer), answer.challenge


# ---------------------------------------------------------------- 0.4.2's own answer

def oracle(seed, many):
    """Run where server/ is imported from an empty data folder, with no socket that connects"""
    import socket, sqlite3

    def refuse(*a, **kw):
        raise RuntimeError("no network here")
    socket.socket.connect = socket.socket.connect_ex = socket.getaddrinfo = refuse
    sys.path.insert(0, ROOT)
    from server import passkeys
    from webauthn.helpers.exceptions import WebAuthnException

    def plain(check):
        def run(**kw):
            try:
                return check(**kw)
            except RecursionError:
                raise
            except WebAuthnException:
                raise
            except Exception:
                raise ValueError("") from None
        return run
    library = passkeys.webauthn

    class Library:
        verify_registration_response = staticmethod(plain(library.verify_registration_response))
        verify_authentication_response = staticmethod(plain(library.verify_authentication_response))
        generate_registration_options = staticmethod(library.generate_registration_options)
        generate_authentication_options = staticmethod(library.generate_authentication_options)
        options_to_json = staticmethod(library.options_to_json)
    passkeys.webauthn = Library
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, webauthn_handle TEXT)")
    db.execute("CREATE TABLE passkeys(id INTEGER PRIMARY KEY, user_id, credential_id, public_key, sign_count, rp_id, "
               "name, transports, created, last_used)")
    db.execute("INSERT INTO users VALUES(1, ?)", (HANDLE,))
    stored = {}
    yield from asked(passkeys, db)
    def register(sent, challenge):
        db.execute("DELETE FROM passkeys")
        state = passkeys.challenges.issue(kind="register", uid=1, challenge=challenge, rp_id=RP, origin=ORIGIN)
        passkeys.register(db, {"id": 1}, state, copy.deepcopy(sent), "a key")
        row = db.execute("SELECT * FROM passkeys").fetchone()
        return {"ok": [row["credential_id"], bytes(row["public_key"]).hex(), row["sign_count"],
                       json.loads(row["transports"])]}

    def unjudged(sent, challenge):
        """0.4.2's answer to the same, its attestation statement made none, where it takes that"""
        import cbor2
        try:
            written = base64.urlsafe_b64decode(sent["response"]["attestationObject"] + "===")
            thing = cbor2.loads(written)
            if not isinstance(thing["fmt"], str) or trailing(written):
                return "-"
            thing.update(fmt="none", attStmt={})
            plain = copy.deepcopy(sent)
            plain["response"]["attestationObject"] = b64(cbor(thing))
            said = register(plain, challenge)
        except Exception:
            return "-"
        return json.dumps(said, separators=(",", ":")) if odd_of(sent, said["ok"][1]) == "-" else "-"

    for name, ceremony, key, count, sent, challenge in cases(seed, many):
        # the row the account's passkey has: what 0.4.2 stored of this key, else the key as its authenticator wrote it
        kept = stored.get(key_name(key)) or cbor(key.cose())
        db.execute("DELETE FROM passkeys")
        kind = ceremony.split()[0]
        try:
            if kind == "make":
                said = register(sent, challenge)
                if name.endswith("-make-ok"):
                    stored[key_name(key)] = bytes.fromhex(said["ok"][1])
                kept = b""
            else:
                cid = sent.get("id")
                db.execute("INSERT INTO passkeys(user_id, credential_id, public_key, sign_count, rp_id, name) "
                           "VALUES(1, ?, ?, ?, ?, 'a key')",
                           (cid if isinstance(cid, str) and cid else "-", kept, count, RP))
                uid = None if kind == "alone" else 2 if ceremony.endswith("other") else 1
                state = passkeys.challenges.issue(kind="fresh check" if kind == "fresh" else "sign-in", uid=uid,
                                                  challenge=challenge, rp_id=RP, origin=ORIGIN,
                                                  verify=kind != "second", ticket=None)
                _, _, verified = passkeys.authenticate(db, state, copy.deepcopy(sent), fresh=kind == "fresh")
                said = {"ok": [db.execute("SELECT sign_count FROM passkeys").fetchone()[0], verified]}
        except passkeys.PasskeyError as e:
            said = {"no": [e.status, str(e), e.code]}
        except Exception:
            said = {"no": [500, "", None]}
        odd = []
        if kind == "make":
            odd = [odd_of(sent, said["ok"][1]) if "ok" in said else unjudged(sent, challenge)]
        yield "\t".join([name, ceremony, RP, ORIGIN, challenge.hex(), HANDLE, str(count), kept.hex() or "-",
                          json.dumps(sent, separators=(",", ":")), json.dumps(said, separators=(",", ":"))] + odd)


def trailing(written):
    """Whether bytes follow the value"""
    import cbor2, io
    stream = io.BytesIO(written)
    cbor2.load(stream, read_size=1)
    return stream.tell() != len(written)


def odd_of(sent, key):
    """What no browser writes in a new passkey 0.4.2 took, told without the code under test"""
    from webauthn.helpers import decode_credential_public_key, decoded_public_key_to_cryptography
    if trailing(base64.urlsafe_b64decode(sent["response"]["attestationObject"] + "===")):
        return "form"
    try:
        decoded_public_key_to_cryptography(decode_credential_public_key(bytes.fromhex(key)))
    except Exception:
        return "key"
    return "-"


ORIGINS = (
    "https://health.example.com", "HTTPS://Health.EXAMPLE.com", " https://health.example.com ", "https://health.example.com:8443",
    "https://health.example.com:443", "https://health.example.com.", "https://health.example.com/", "https://health.example.com/a?b#c",
    "https://xn--bcher-kva.example", "https://b\u00fccher.example", "https://B\u00dcCHER.example", "https://user@health.example.com:1",
    "http://health.example.com", "http://localhost", "http://localhost:8000", "HTTP://LocalHost:08000", "http://app.localhost",
    "http://localhost.", "https://localhost.", "http://localhost.example.com", "http://127.0.0.1:8000", "http://127.9.9.9",
    "https://192.168.1.5", "https://192.168.1.5.", "http://192.168.1.5:80", "http://[::1]:8000", "https://[2001:db8::1]",
    "http://[::ffff:127.0.0.1]", "https://[fe80::1%eth0]:1", "https://0127.0.0.1", "https://127.1", "https://10.0.0.1",
    "ftp://health.example.com", "ws://localhost", "file://", "null", "", "   ", "health.example.com", "//health.example.com",
    "https://", "https://:443", "https:health.example.com", "https://health.example.com\t", "https://hea\rlth.example.com",
)
MADE = ([], ["health.example.com"], ["localhost"], ["app.localhost", "other.example.com"])


def asked(passkeys, db):
    """The sites, their refusals and the options"""
    def said(make):
        try:
            return {"ok": make()}
        except passkeys.PasskeyError as e:
            return {"no": [e.status, str(e), e.code]}
        except Exception:
            return {"no": [500, "", None]}

    def row(*fields):
        return "\t".join(f if isinstance(f, str) else json.dumps(f, separators=(",", ":")) for f in fields)
    for i, origin in enumerate(ORIGINS):
        for j, made in enumerate(MADE):
            yield row(f"site-{i}-{j}", "site", json.dumps(origin), made, said(lambda: list(passkeys.site(origin, made))))

    def passkeys_of(rows):
        db.execute("DELETE FROM passkeys")
        for cid, rp, transports in rows:
            db.execute("INSERT INTO passkeys(user_id, credential_id, rp_id, transports, created) VALUES(1, ?, ?, ?, 0)",
                       (cid, rp, transports))
    db.execute("ALTER TABLE users ADD COLUMN totp_secret TEXT")
    for i, origin in enumerate(("https://health.example.com", "http://localhost:8000", "http://app.localhost")):
        for j, made in enumerate((["other.example.com"], ["localhost"], ["app.localhost", "other.example.com"])):
            for code in (False, True):
                if origin.split("/")[2].split(":")[0] in made:
                    continue
                passkeys_of([("YWJj", rp, "[]") for rp in made])
                db.execute("UPDATE users SET totp_secret=?", ("x" if code else None,))
                words = said(lambda: passkeys.authentication_options(db, origin, 1))["no"][1]
                yield row(f"none-{i}-{j}-{int(code)}", "none", json.dumps(origin), made, "1" if code else "0", json.dumps(words))
    stored = [["aWQtb25l", None], ["aWQtdHdv", "[]"], ["aWQtdGhyZWU=", '["usb","nfc","x",5,"smart-card","usb"]'],
              ["a-_w", '["hybrid","cable","ble","internal"]']]
    for label, ceremony, uid, fresh in (("make", "make", 1, False), ("second", "second", 1, False),
                                        ("alone", "alone", None, False), ("fresh", "fresh", 1, True)):
        for i, has in enumerate((stored, [])):
            passkeys_of([(cid, RP, transports) for cid, transports in has])
            if ceremony == "make":
                options = passkeys.registration_options(db, {"id": 1, "username": "Ana \"A\" \u00e9"}, ORIGIN)[1]
            elif ceremony == "alone" or has:
                options = passkeys.authentication_options(db, ORIGIN, uid, fresh=fresh)[1]
            else:
                continue
            options["challenge"] = b64(bytes([1]) * 64)
            yield row(f"options-{label}-{i}", "options", ceremony, has, options)
    passkeys.challenges._c = {}


def key_name(key):
    return json.dumps({str(k): v.hex() if isinstance(v, bytes) else v for k, v in key.cose().items()})


def lines(seed=SEED, many=RANDOM):
    # in a process of its own: the server reads its settings as it is imported
    with tempfile.TemporaryDirectory() as data:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SANGUITY_", "CONNECTED_"))}
        env.update(SANGUITY_DATA=data, SANGUITY_KEY_FILE=os.path.join(data, "keys", "data_key"),
                   SANGUITY_BACKUPS=os.path.join(data, "backups"), SANGUITY_RECORDS=os.path.join(data, "records"))
        made = subprocess.run([sys.executable, os.path.abspath(__file__), str(seed), str(many)], env=env, cwd=ROOT,
                              check=True, capture_output=True, text=True, encoding="ascii")
    return made.stdout.splitlines()


if __name__ == "__main__":
    for line in oracle(int(sys.argv[1]), int(sys.argv[2])):
        print(line)
