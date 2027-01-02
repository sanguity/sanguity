"""Made-up certificates and throwaway keys for the table server_settings, the same bytes on every run: every key comes
of a seeded random, every certificate is written out here byte by byte and signed with one RSA key (PKCS#1 v1.5, which
has no random in it). So a certificate can be any shape: version 1, an extension nobody knows, any kind of key.

  k  the key's name  its PEM
  p  the certificate's shape  the key's name  the certificate's file  the key's file, or null where it's the k row's
     what the Rust server does: taken, kind (a key it can't use), label (a heading it doesn't read), apart"""
import base64, random

from cryptography.hazmat.primitives import hashes, serialization as s
from cryptography.hazmat.primitives.asymmetric import dsa, ec, ed448, ed25519, padding, rsa

RSA, PSS, SHA256_RSA = "1.2.840.113549.1.1.1", "1.2.840.113549.1.1.10", "1.2.840.113549.1.1.11"
NAME = "health.example.test"


def tlv(tag, *parts):
    body = b"".join(parts)
    size = len(body)
    long = size.to_bytes((size.bit_length() + 7) // 8, "big")
    return bytes([tag]) + (bytes([size]) if size < 128 else bytes([128 + len(long)]) + long) + body


def seq(*parts):
    return tlv(0x30, *parts)


def integer(n):
    return tlv(2, n.to_bytes(n.bit_length() // 8 + 1, "big"))


def oid(text):
    first, second, *rest = map(int, text.split("."))
    out = bytearray([40 * first + second])
    for n in rest:
        digits = [n & 127]
        while n := n >> 7:
            digits.append(128 + (n & 127))
        out.extend(reversed(digits))
    return tlv(6, bytes(out))


def bits(data):
    return tlv(3, b"\0", data)


def pem(label, der):
    text = base64.b64encode(der).decode("ascii")
    lines = "".join(text[i:i + 64] + "\n" for i in range(0, len(text), 64))
    return f"-----BEGIN {label}-----\n{lines}-----END {label}-----\n"


def _prime(rng, size, e):
    small = [p for p in range(3, 2000, 2) if all(p % q for q in range(3, int(p ** .5) + 1, 2))]
    while True:
        n = rng.getrandbits(size) | (3 << (size - 2)) | 1   # two top bits: the product has all its bits
        if any(n % p == 0 for p in small) or (n - 1) % e == 0:
            continue
        d, r = n - 1, 0
        while d % 2 == 0:
            d, r = d // 2, r + 1
        for a in (2, 3, 5, 7, 11, 13):
            x = pow(a, d, n)
            if x in (1, n - 1):
                continue
            for _ in range(r - 1):
                x = x * x % n
                if x == n - 1:
                    break
            else:
                break
        else:
            return n


def rsa_key(size, e=65537):
    rng = random.Random(f"rsa {size} {e}")
    p, q = _prime(rng, (size + 1) // 2, e), _prime(rng, size // 2, e)
    d = pow(e, -1, (p - 1) * (q - 1))
    public = rsa.RSAPublicNumbers(e, p * q)
    return rsa.RSAPrivateNumbers(p, q, d, d % (p - 1), d % (q - 1), pow(q, -1, p), public).private_key()


def ec_key(curve):
    return ec.derive_private_key(random.Random(f"ec {curve.name}").getrandbits(curve.key_size - 8) + 2, curve)


def spki(key):
    return key.public_key().public_bytes(s.Encoding.DER, s.PublicFormat.SubjectPublicKeyInfo)


def written(key, form=s.PrivateFormat.PKCS8):
    return key.private_bytes(s.Encoding.PEM, form, s.NoEncryption()).decode("ascii")


def _der_of(text):
    return base64.b64decode("".join(text.splitlines()[1:-1]))


def as_pss(der, key):
    """A PKCS#8 key or a public key's info of an RSA key, marked as one for RSA-PSS alone"""
    plain = seq(oid(RSA), tlv(5))
    at = der.index(plain)
    body = der[:at] + seq(oid(PSS)) + der[at + len(plain):]
    head = 2 + (body[1] & 127 if body[1] & 128 else 0)
    return seq(body[head:])


def extension(number, value, critical=False):
    return seq(oid(number), *([tlv(1, b"\xff")] if critical else []), tlv(4, value))


SAN = extension("2.5.29.17", seq(tlv(0x82, NAME.encode())))


def certificate(signer, public, version=3, extensions=(SAN,), name=NAME):
    subject = seq(tlv(0x31, seq(oid("2.5.4.3"), tlv(0x0C, name.encode()))))
    algorithm = seq(oid(SHA256_RSA), tlv(5))
    parts = [integer(4096), algorithm, subject, seq(tlv(0x17, b"250101000000Z"), tlv(0x18, b"20560101000000Z")),
             subject, public]
    if version == 3:
        parts = [tlv(0xA0, integer(2))] + parts
        if extensions:
            parts.append(tlv(0xA3, seq(*extensions)))
    body = seq(*parts)
    return seq(body, algorithm, bits(signer.sign(body, padding.PKCS1v15(), hashes.SHA256())))


def keys():
    """Name, its PEM as PKCS#8, its public key's info, and whether the Rust server can use its kind"""
    good = [("rsa2048", rsa_key(2048)), ("rsa3072", rsa_key(3072)), ("rsa4096", rsa_key(4096)),
            ("rsa-e3", rsa_key(2048, 3)), ("p256", ec_key(ec.SECP256R1())), ("p384", ec_key(ec.SECP384R1())),
            ("p521", ec_key(ec.SECP521R1())),
            ("ed25519", ed25519.Ed25519PrivateKey.from_private_bytes(bytes(range(32))))]
    unused = [("rsa2040", rsa_key(2040)), ("rsa1024", rsa_key(1024)), ("p224", ec_key(ec.SECP224R1())),
              ("secp256k1", ec_key(ec.SECP256K1())), ("brainpool", ec_key(ec.BrainpoolP256R1())),
              ("ed448", ed448.Ed448PrivateKey.from_private_bytes(bytes(range(57))))]
    made = [(name, written(key), spki(key), "taken") for name, key in good]
    made += [(name, written(key), spki(key), "kind") for name, key in unused]
    pss = dict(good)["rsa2048"]
    made.append(("pss", pem("PRIVATE KEY", as_pss(_der_of(written(pss)), pss)), as_pss(spki(pss), pss), "kind"))
    p = rsa_key(2048, 5)   # only for the prime: DSA's numbers are made up, as nothing signs with them
    q = _prime(random.Random("dsa q"), 224, 3)
    params = dsa.DSAParameterNumbers(p.private_numbers().p, q, 2)
    public = seq(seq(oid("1.2.840.10040.4.1"), seq(integer(params.p), integer(q), integer(2))),
                 bits(integer(pow(2, 12345, params.p))))
    private = seq(integer(0), seq(oid("1.2.840.10040.4.1"), seq(integer(params.p), integer(q), integer(2))),
                  tlv(4, integer(12345)))
    made.append(("dsa", pem("PRIVATE KEY", private), public, "kind"))
    return made


def pairs(signer, made):
    """Shape, key, the certificate's file, the key's file (None: the key's own), and what is done with them"""
    plain_ca = certificate(signer, spki(signer), name="ca.example.test")
    policies = extension("2.5.29.32", seq(seq(oid("1.3.6.1.4.1.99999.1"))), critical=True)
    unknown = extension("1.3.6.1.4.1.99999.2", tlv(5), critical=True)
    usual = extension("2.5.29.19", seq(), critical=True)
    for name, _, public, outcome in made:
        shapes = {
            "v1": pem("CERTIFICATE", certificate(signer, public, version=1)),
            "v3": pem("CERTIFICATE", certificate(signer, public, extensions=(SAN, usual))),
            "policies": pem("CERTIFICATE", certificate(signer, public, extensions=(SAN, policies))),
            "unknown": pem("CERTIFICATE", certificate(signer, public, extensions=(SAN, unknown))),
            "chain": pem("CERTIFICATE", certificate(signer, public)) + pem("CERTIFICATE", plain_ca),
        }
        shapes["bom"] = "\ufeff" + shapes["v3"]
        for shape, cert in shapes.items():
            yield shape, name, cert, None, outcome
        yield "bom-key", name, shapes["v3"], "\ufeff" + dict((n, k) for n, k, _, _ in made)[name], outcome
    held = {name: (key, public) for name, key, public, _ in made}
    for name in ("rsa2048", "p256"):
        key, public = held[name]
        der = certificate(signer, public)
        for label in ("X509 CERTIFICATE", "TRUSTED CERTIFICATE"):
            yield label, name, pem(label, der), None, "label"
            yield "chain, then " + label, name, pem("CERTIFICATE", der) + pem(label, plain_ca), None, "label"
        cert = pem("CERTIFICATE", der)
        yield "both in one file", name, cert + key, cert + key, "taken"
        yield "CRLF", name, cert.replace("\n", "\r\n"), key.replace("\n", "\r\n"), "taken"
        yield "words before", name, "Bag Attributes\n" + cert, "Key Attributes\n" + key, "taken"
    rsa_one, ec_one = rsa_key(2048), ec_key(ec.SECP256R1())
    old = s.PrivateFormat.TraditionalOpenSSL
    yield "PKCS#1", "rsa2048", pem("CERTIFICATE", certificate(signer, spki(rsa_one))), written(rsa_one, old), "taken"
    sec1 = written(ec_one, old)
    cert = pem("CERTIFICATE", certificate(signer, spki(ec_one)))
    yield "SEC1", "p256", cert, sec1, "taken"
    parameters = pem("EC PARAMETERS", oid("1.2.840.10045.3.1.7"))
    yield "SEC1 after its parameters", "p256", cert, parameters + sec1, "taken"
    point = ec_one.public_key().public_bytes(s.Encoding.X962, s.PublicFormat.CompressedPoint)
    short = seq(seq(oid("1.2.840.10045.2.1"), oid("1.2.840.10045.3.1.7")), bits(point))
    yield "compressed point", "p256", pem("CERTIFICATE", certificate(signer, short)), None, "taken"
    bare = seq(seq(oid(RSA)), spki(rsa_one)[spki(rsa_one).index(b"\x03\x82"):])
    yield "no NULL", "rsa2048", pem("CERTIFICATE", certificate(signer, bare)), None, "taken"
    yield "another's key", "p256", pem("CERTIFICATE", certificate(signer, spki(rsa_one))), None, "apart"
    other = ec.derive_private_key(12345, ec.SECP256R1())
    yield "another of its kind", "p256", pem("CERTIFICATE", certificate(signer, spki(other))), None, "apart"
    # compressed points that aren't the key's: another's, and its own with the other mark
    compressed = (ec.derive_private_key(n, ec.SECP256R1()).public_key().public_bytes(
        s.Encoding.X962, s.PublicFormat.CompressedPoint) for n in range(2, 99))
    theirs = next(held for held in compressed if held[0] == point[0])   # marked as the key's own is
    for shape, held in (("another's compressed point", theirs),
                        ("the other mark", bytes([point[0] ^ 1]) + point[1:])):
        der = certificate(signer, seq(seq(oid("1.2.840.10045.2.1"), oid("1.2.840.10045.3.1.7")), bits(held)))
        yield shape, "p256", pem("CERTIFICATE", der), None, "apart"
    # the key's own point under another curve's name
    whole = ec_one.public_key().public_bytes(s.Encoding.X962, s.PublicFormat.UncompressedPoint)
    misnamed = seq(seq(oid("1.2.840.10045.2.1"), oid("1.3.132.0.34")), bits(whole))
    yield "another curve's name", "p256", pem("CERTIFICATE", certificate(signer, misnamed)), None, "apart"
    # a locked key is said to be one, whatever the certificate's kind
    locked = dict((n, k) for n, k, _, _ in made)["secp256k1"].replace("PRIVATE KEY", "ENCRYPTED PRIVATE KEY")
    public = dict((n, p) for n, _, p, _ in made)["secp256k1"]
    yield "locked", "secp256k1", pem("CERTIFICATE", certificate(signer, public)), locked, "apart"
    # another heading in a file whose lines end in a bare return
    der = certificate(signer, spki(ec_one))
    yield "X509 with bare returns", "p256", (
        pem("CERTIFICATE", der) + pem("X509 CERTIFICATE", der)).replace("\n", "\r"), None, "label"
    # a certificate that says one thing twice, or that has something in it no reader makes sense of
    names_bad = extension("2.5.29.17", b"\x01\x02")
    limits = extension("2.5.29.19", seq(), critical=True)
    odd = extension("1.3.6.1.4.1.99999.2", tlv(5))
    public = spki(ec_one)
    for shape, extensions in (("names that can't be read", (names_bad,)), ("names twice", (SAN, SAN)),
                              ("one extension twice", (SAN, odd, odd)), ("limits twice", (SAN, limits, limits)),
                              ("limits that can't be read", (SAN, extension("2.5.29.19", b"\x04\x01")))):
        der = certificate(signer, public, extensions=extensions)
        yield shape, "p256", pem("CERTIFICATE", der), None, "apart"
    yield "bytes after it", "p256", pem("CERTIFICATE", certificate(signer, public) + b"\x05\x00"), None, "apart"
    # a modulus of 2048 to 8192 bits is a kind that is used: none of these has a key here
    for size, outcome in ((2047, "kind"), (2048, "apart"), (8192, "apart"), (8200, "kind")):
        public = seq(seq(oid(RSA), tlv(5)), bits(seq(integer((1 << (size - 1)) + 1), integer(65537))))
        yield f"{size} bits", "rsa2048", pem("CERTIFICATE", certificate(signer, public)), None, outcome


def lines(compact):
    signer = rsa_key(2048, 17)
    made = keys()
    for name, key, _, _ in made:
        yield "\t".join(("k", name, compact(key)))
    for shape, name, cert, key, outcome in pairs(signer, made):
        yield "\t".join(("p", shape, name, compact(cert), compact(key), outcome))
