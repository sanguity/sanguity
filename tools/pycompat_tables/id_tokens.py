"""id_tokens: what server/oidc.py's verify() answers for made-up ID tokens, each signed or altered here. A line's
first column says what it is:

  want    the issuer, client id, nonce, the acr of two factors and the time every token is checked at
  set     a name, and a provider's keys (its JWKS) as JSON
  token   a name, the set its keys come from, the token, and the answer as JSON: ["ok", subject, two factors,
          auth_time, shown name, times the keys were asked], ["no", words, times] or ["raises", times]

Text is a JSON string. Signing is done here, so that the table is the same on every machine."""
import base64, hashlib, hmac, json, os, sys

CRATE = "server"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ISSUER, CLIENT, NONCE, ACR = "https://idp.example.test/realms/home", "sanguity-test", "a made-up nonce", "gold"
NOW = 1_800_000_000

# Throwaway keys, made for this table alone: they protect nothing and no one uses them. RSA as (modulus, private
# exponent), the public exponent 65537; P-256 as the private number.
RSA_ONE = (int(
    "99d30a296d7d401287d1a5b1d8dc028996e73a9ad50feb5865aec628aa97ad259aa9a540f92043d12c08491b0194de2dff17"
    "250aae16cdc438d1394394c805d9403c0e91d5894875505c09b93a9a25a652fd27936893eb02c9a62b69b95b7db7e47a38f4"
    "af8fa6bf26a44c29b7cca529470de5828945aca04d536a8bf88c879dd0d81ca6b6005c1ad9f6829128b0a4395d2deb50b077"
    "6d443b3ddb76b50b28c5416678a4b9905f4e894128828b864838a62d162fc6d1730a04c18f17c6097432b6c42cb5c96aad4d"
    "dea7e2c706d55a92cd65f5920b48d0691c023a128b45c337f73b963cc53943f3a16c4a2dba581a1e7dc30360ec0dca45b0f9"
    "30fcf4d7df8f", 16), int(
    "33515cca85648bc3a2dc265336edef4ac7b54cafeaf4eca709054dc6b362f6b8dce84be1693b82647e34256f850f8d2ffb32"
    "558142a308f2b5a1d760dc79feb983dc855fd1c5830ee04854561f5eddc0a75f1d9ce7feb120b4f562f65a885360ce30985f"
    "c9523b66fa1545f3850618f3b468c670ce2b18744257d9ebe877b9a64062e7f377e8819ae3ffc46597274025fbb0daa22979"
    "9a005659fc34e0a3704c90bc18563179b720e2e49d3e587866e11d24d6b8d4225c47755b1302857d9dd74f277187a392d81e"
    "024f4cccbbdff88b7562e97d8c8ffcbcb564ca4a12cb4838c3fec4f201f967bb4905b00bb1bb3a588a6ff46be0c692c8c0ce"
    "d6ae75aff41", 16))
RSA_TWO = (int(
    "abf1d9a4c72030dc646a40a341b1b2f4459af492c6133e44e9b40304c6ac689bdd988682d5a3193b9d8e44682cc950e7ec70"
    "d9f1dec191c28105109e4296b199f026a899e932c3ccb8a448ba758efe5f6b33913329352d8237cb86550005403493b71962"
    "9018324534682671e500d9fa8cb3bcc142fde0c6d21d93d1ca299a2ae355f5e72d533bfebd4b9ecd14bb6d2f10432300ef5b"
    "40522afcbf2d10464dfc63ff31d42a8130f1fc30e0e97ebf657900ed3aae5561cc24392c5ced5cfb612f4672df382c42843f"
    "57427e26b686f199c031aad2be3607c260f630215245495b6b5cf90cde19518cfa8afebc73290dae7fce3c2edf1613d42f62"
    "c35fdf388a0d", 16), int(
    "a78801a9db93f481d404be4de8458fc36dd8eca18c0133e41775739a11518011d460fdf7154bc58ee9542f0df9b79beb51fa"
    "84492611c88c53f7c56b06afaeb79ebc600c36deae5ad17d9c0efde323c0477252cdf90c2b4b2f9b79d889a306b669369e34"
    "ff9fb6220bdad5c86fac929044241d345e74e822c8a636c7fc2a574b75843bef40f9677810dde8e850b0f459d7996253ab32"
    "e00ab1c50fccfe9a0c2afd434e2c59b5cb06e8f842793fc175148e54b75d08efe2acc7cc67eb1992b161de2e64aaff969f75"
    "86312869695529c4fbcde5488a51834d620544ab85d11f8430f26e8a2cae042e0ce8ec31687d484d463292e4f3aae79547a2"
    "d3017b481", 16))
RSA_SMALL = (int(
    "c14c72e13bd785f7b958f44a9f3093c8febbb17d1a2db6779d3943e18c6f15c6025f76be8eaf68b8c8d1863acc698d92d97a"
    "64c94bbaa55970ffd529b381a60bad1eef505e24ecce18c0e076c07421fcef200c22cf6a13f87bb95a37461659d5bd25f064"
    "2a61bb70798e5fde04743ba75c3bfd9525ce47aca79dcbf77da24a1b", 16), int(
    "3997536af3ef64c4c7fe4edaa4cf4e58c63c99c71233a877beea3ee546781a5ea27a5ae0af96677716ae0676224d18973620"
    "9742ba4363dc6024791831996124f8bfff62753b7ea8d465ca96afd0c70ebe58bdfc6af93f4628f4edd9272808c3ca6f96ba"
    "46e1cd8249e79dff8b3c92976a134571623d47c49363ea5103312091", 16))
EC_ONE = int.from_bytes(hashlib.sha256(b"a throwaway key of this table, one").digest(), "big")
EC_TWO = int.from_bytes(hashlib.sha256(b"a throwaway key of this table, two").digest(), "big")

# ---------------------------------------------------------------- signing

P = 2**256 - 2**224 + 2**192 + 2**96 - 1
N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
G = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
     0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)


def add(a, b):
    if a is None:
        return b
    if b is None:
        return a
    if a[0] == b[0]:
        if (a[1] + b[1]) % P == 0:
            return None
        slope = (3 * a[0] * a[0] - 3) * pow(2 * a[1], -1, P) % P
    else:
        slope = (b[1] - a[1]) * pow(b[0] - a[0], -1, P) % P
    x = (slope * slope - a[0] - b[0]) % P
    return x, (slope * (a[0] - x) - a[1]) % P


def times(k, point):
    out = None
    while k:
        if k & 1:
            out = add(out, point)
        point, k = add(point, point), k >> 1
    return out


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64n(i, size=None):
    return b64(i.to_bytes(size or (i.bit_length() + 7) // 8 or 1, "big"))


def sign_rsa(key, signed):
    n, d = key
    size = (n.bit_length() + 7) // 8
    info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(signed).digest()
    block = b"\x00\x01" + b"\xff" * (size - len(info) - 3) + b"\x00" + info
    return pow(int.from_bytes(block, "big"), d, n).to_bytes(size, "big")


def ec_numbers(d, signed):
    """(r, s), with a k made from the key and what is signed"""
    z = int.from_bytes(hashlib.sha256(signed).digest(), "big")
    k = int.from_bytes(hmac.new(d.to_bytes(32, "big"), signed, hashlib.sha256).digest(), "big") % (N - 1) + 1
    r = times(k, G)[0] % N
    return r, pow(k, -1, N) * (z + r * d) % N


def sign_ec(d, signed):
    r, s = ec_numbers(d, signed)
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def der(d, signed):
    parts = b""
    for v in ec_numbers(d, signed):
        raw = v.to_bytes(v.bit_length() // 8 + 1, "big")
        parts += b"\x02" + bytes([len(raw)]) + raw
    return b"\x30" + bytes([len(parts)]) + parts


# ---------------------------------------------------------------- keys

def rsa_jwk(key, kid="rsa-1", **more):
    return changed({"kty": "RSA", "kid": kid, "use": "sig", "alg": "RS256", "n": b64n(key[0]), "e": "AQAB"}, more)


def ec_jwk(d, kid="ec-1", **more):
    x, y = times(d, G)
    return changed({"kty": "EC", "kid": kid, "use": "sig", "alg": "ES256", "crv": "P-256", "x": b64n(x, 32),
                    "y": b64n(y, 32)}, more)


DROP = object()


def changed(base, more):
    out = {**base, **more}
    return {k: v for k, v in out.items() if v is not DROP}


def sets():
    one, two = rsa_jwk(RSA_ONE), ec_jwk(EC_ONE)
    x = times(EC_ONE, G)[0]
    out = {"usual": [one, two], "none": [], "not a list": {"kid": "rsa-1"}, "not objects": ["x", 1, None, one, two],
           "bare": [rsa_jwk(RSA_ONE, use=DROP, alg=DROP, kid=DROP), ec_jwk(EC_ONE, use=DROP, alg=DROP)],
           "encrypting": [rsa_jwk(RSA_ONE, use="enc"), ec_jwk(EC_ONE, use="enc")],
           "use null": [rsa_jwk(RSA_ONE, use=None)], "alg null": [rsa_jwk(RSA_ONE, alg=None)],
           "other alg": [rsa_jwk(RSA_ONE, alg="RS512"), ec_jwk(EC_ONE, alg="ES384")],
           "crossed alg": [rsa_jwk(RSA_ONE, alg="ES256"), ec_jwk(EC_ONE, alg="RS256")],
           "other kind": [changed(one, {"kty": "oct", "k": b64(b"a made-up shared secret")})],
           "other curve": [ec_jwk(EC_ONE, crv="P-384")], "no curve": [ec_jwk(EC_ONE, crv=DROP)],
           "ops verify": [rsa_jwk(RSA_ONE, key_ops=["verify"])], "ops encrypt": [rsa_jwk(RSA_ONE, key_ops=["encrypt"])],
           "ops text": [rsa_jwk(RSA_ONE, key_ops="verify")],
           "two of one id": [rsa_jwk(RSA_TWO), one], "ten before": [rsa_jwk(RSA_TWO)] * 9 + [one],
           "eleven before": [rsa_jwk(RSA_TWO)] * 10 + [one],
           "fiftieth": [rsa_jwk(RSA_TWO, kid="other")] * 49 + [one],
           "fifty first": [rsa_jwk(RSA_TWO, kid="other")] * 50 + [one],
           "another only": [rsa_jwk(RSA_TWO, kid="rsa-2")], "number kid": [rsa_jwk(RSA_ONE, kid=7)],
           "small": [rsa_jwk(RSA_SMALL)], "no n": [rsa_jwk(RSA_ONE, n=DROP)], "n a number": [rsa_jwk(RSA_ONE, n=5)],
           "n not base64": [rsa_jwk(RSA_ONE, n="!!" + b64n(RSA_ONE[0]))],
           "n padded": [rsa_jwk(RSA_ONE, n=b64n(RSA_ONE[0]) + "==")],
           "n zero led": [rsa_jwk(RSA_ONE, n=b64(b"\x00" + RSA_ONE[0].to_bytes(256, "big")))],
           "n even": [rsa_jwk(RSA_ONE, n=b64n(RSA_ONE[0] - 1))],
           "e one": [rsa_jwk(RSA_ONE, e="AQ")], "e even": [rsa_jwk(RSA_ONE, e="AQAA")],
           "e empty": [rsa_jwk(RSA_ONE, e="")],
           "off curve": [ec_jwk(EC_ONE, x=b64n((x + 1) % P, 32))], "x long": [ec_jwk(EC_ONE, x=b64n(x, 33))],
           "x too long": [ec_jwk(EC_ONE, x=b64(b"\x01" + x.to_bytes(32, "big")))], "no y": [ec_jwk(EC_ONE, y=DROP)],
           "ec other": [ec_jwk(EC_TWO)]}
    return {name: {"keys": keys} for name, keys in out.items()}


# ---------------------------------------------------------------- tokens

def claims(**more):
    return changed({"iss": ISSUER, "aud": CLIENT, "sub": "kim-subject-1", "exp": NOW + 300, "iat": NOW,
                    "auth_time": NOW, "nonce": NONCE, "preferred_username": "kim (fictional)"}, more)


def header(alg="RS256", **more):
    return changed({"alg": alg, "typ": "JWT", "kid": "ec-1" if alg == "ES256" else "rsa-1"}, more)


def text(v):
    return v if isinstance(v, bytes) else v.encode() if isinstance(v, str) else json.dumps(v).encode()


def token(head=None, body=None, how="RS256", sig=None):
    """head and body: an object, or the JSON as text or bytes; how: what signs it; sig: a change to the signature"""
    head = header("ES256" if how == "ES256" else "RS256") if head is None else head
    signed = (b64(text(head)) + "." + b64(text(claims() if body is None else body))).encode()
    if how == "none":
        made = b""
    elif how == "mac":   # a MAC with the public key as its secret
        made = hmac.new(json.dumps(rsa_jwk(RSA_ONE)).encode(), signed, hashlib.sha256).digest()
    elif how == "ES256":
        made = sign_ec(EC_ONE, signed)
    elif how == "der":
        made = der(EC_ONE, signed)
    elif how == "ec two":
        made = sign_ec(EC_TWO, signed)
    else:
        made = sign_rsa({"RS256": RSA_ONE, "two": RSA_TWO, "small": RSA_SMALL}[how], signed)
    return signed.decode() + "." + b64(made if sig is None else sig(made))


def loose(part):
    """The same bytes, written with a bit set that names nothing; or None where there is no such bit"""
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    return part[:-1] + alphabet[alphabet.index(part[-1]) ^ 1] if len(part) % 4 else None


def of_length(size):
    """A signed token of exactly that many characters: base64url grows by one or two at a time, so the header is
    padded as well as the claims"""
    plain = len(token())
    for extra in range(8):
        head = header(p="y" * extra)
        near = (size - plain) * 3 // 4
        for pad in range(near - 40, near + 1):
            body = claims(pad="x" * pad)
            if len(b64(text(head))) + len(b64(text(body))) + 344 == size:
                made = token(head, body)
                assert len(made) == size
                return made
    raise AssertionError(size)


def cases():
    """(name, set, token)"""
    out = []

    def case(name, made, keys="usual"):
        out.append((name, keys, made))

    good, ecgood = token(), token(how="ES256")
    case("good rs256", good)
    case("good es256", ecgood)
    # the header
    for alg in ("none", "HS256", "HS384", "HS512", "RS384", "RS512", "PS256", "ES384", "EdDSA", "rs256", "", "RS256 "):
        case(f"alg {alg!r}", token(header(alg)))
    for name, value in (("missing", DROP), ("null", None), ("a number", 256), ("a list", ["RS256"]), ("true", True),
                        ("long", "RS256" * 20)):
        case(f"alg {name}", token(header(alg=value)))
    case("unsigned none", token(header("none"), how="none"))
    case("mac with the public key", token(header("HS256"), how="mac"))
    case("mac called rs256", token(how="mac"))
    case("rsa signature called es256", token(header("ES256"), how="RS256"))
    case("ec signature called rs256", token(header("RS256"), how="ES256"))
    case("rs256 naming the ec key", token(header("RS256", kid="ec-1")))
    for name in ("crit", "jwk", "jku", "x5u"):
        for value in (["exp"] if name == "crit" else "https://keys.elsewhere.test/jwks", None):
            case(f"header {name} {'null' if value is None else 'set'}", token(header(**{name: value})))
    case("header x5c, signed by the key", token(header(x5c=["MIIB"])))
    case("header x5c, signed by another", token(header(x5c=["MIIB"]), how="two"))
    case("header more fields", token(header(x5t="abc", cty="JWT")))
    for name, value in (("unknown", "a-key-it-doesnt-have"), ("null", None), ("missing", DROP), ("a number", 7),
                        ("a list", ["rsa-1"]), ("empty", "")):
        case(f"kid {name}", token(header(kid=value)))
    case("kid a number, as the key's", token(header(kid=7)), "number kid")
    case("header not an object", token("[1]"))
    case("header a text", token('"RS256"'))
    case("header not json", token("{alg"))
    case("header empty", token(""))
    case("header repeated name", token('{"alg":"none","alg":"RS256","kid":"rsa-1"}'))
    case("header with trailing text", token(json.dumps(header()) + " x"))
    case("header trailing space", token(json.dumps(header()) + " \n"))
    case("header with a mark", token(b"\xef\xbb\xbf" + text(header())))
    case("header utf 16", token(json.dumps(header()).encode("utf-16-le")))
    case("header half a character", token('{"alg":"RS256","kid":"rsa-1","a":"\\ud800"}'))
    case("header not utf 8", token(b'{"alg":"RS256","kid":"rsa-1","a":"\xff"}'))
    case("header a hundred deep", token('{"alg":"RS256","kid":"rsa-1","a":' + "[" * 99 + "]" * 99 + "}"))
    case("header too deep", token('{"alg":"RS256","kid":"rsa-1","a":' + "[" * 100 + "]" * 100 + "}"))
    # the shape
    head, body, sig = good.split(".")
    for name, made in (("empty", ""), ("one part", head), ("two parts", f"{head}.{body}"), ("four parts", good + ".x"),
                       ("no signature", f"{head}.{body}."), ("padded header", f"{head}==.{body}.{sig}"),
                       ("padded signature", good + "=="), ("signature with a plus", good[:-2] + "+/"),
                       ("signature with a space", good + " "), ("signature with a line end", good + "\n"),
                       ("signature one over four", f"{head}.{body}.AAAAA"), ("header not base64", f"!.{body}.{sig}"),
                       ("claims not base64", f"{head}.!.{sig}"), ("claims swapped", f"{head}.{b64(text(claims(sub='lee')))}.{sig}"),
                       ("huge", token(body=claims(pad="x" * 40000)))):
        case(name, made)
    for name, size in (("as long as is read", 16384), ("one longer than is read", 16385)):
        case(f"length {name}", of_length(size))
    loose_sig = loose(sig)
    case("signature written loosely", f"{head}.{body}.{loose_sig}")
    # the signature
    case("signed by another key", token(how="two"))
    case("signed by another ec key", token(header("ES256"), how="ec two"))
    for name, change in (("a bit off", lambda s: s[:-1] + bytes([s[-1] ^ 1])), ("short", lambda s: s[:-1]),
                         ("long", lambda s: s + b"\x00"), ("led by a zero", lambda s: b"\x00" + s),
                         ("empty", lambda s: b""), ("all zero", lambda s: bytes(len(s)))):
        case(f"rs256 signature {name}", token(sig=change))
        case(f"es256 signature {name}", token(how="ES256", sig=change))
    case("es256 signature in der", token(header("ES256"), how="der"))
    case("es256 signature r of the order", token(how="ES256", sig=lambda s: N.to_bytes(32, "big") + s[32:]))
    case("es256 signature the other s", token(how="ES256", sig=lambda s: s[:32] + (N - int.from_bytes(s[32:], "big")).to_bytes(32, "big")))
    # the keys
    for name in sets():
        if name != "usual":
            case(f"set {name}", good, name)
            case(f"set {name}, es256", ecgood, name)
    case("set small, its own signature", token(how="small"), "small")
    case("no kid, two of a kind", token(header(kid=DROP)), "two of one id")
    case("no kid, bare keys", token(header(kid=DROP)), "bare")
    # the claims
    for name, value in (("another", "https://idp.elsewhere.test"), ("with a slash", ISSUER + "/"), ("missing", DROP),
                        ("null", None), ("a list", [ISSUER]), ("long", "x" * 300), ("upper", ISSUER.upper())):
        case(f"iss {name}", token(body=claims(iss=value)))
    for name, value, more in (("another", "someone-else", {}), ("missing", DROP, {}), ("empty list", [], {}),
                              ("list of ours", [CLIENT], {}), ("two", [CLIENT, "other"], {}),
                              ("two, azp ours", [CLIENT, "other"], {"azp": CLIENT}),
                              ("two, azp theirs", [CLIENT, "other"], {"azp": "other"}),
                              ("with a number", [CLIENT, 1], {}), ("a number", 1, {}), ("an object", {CLIENT: 1}, {}),
                              ("not ours in a list", ["other"], {}), ("upper", CLIENT.upper(), {}),
                              ("ours, azp theirs", CLIENT, {"azp": "other"}), ("ours, azp ours", CLIENT, {"azp": CLIENT}),
                              ("ours, azp null", CLIENT, {"azp": None}), ("ours, azp a list", CLIENT, {"azp": [CLIENT]})):
        case(f"aud {name}", token(body=claims(aud=value, **more)))
    edges = {"exp": [NOW - 119, NOW - 120, NOW - 121, NOW + 10**9, NOW - 120 + 0.5],
             "iat": [NOW + 120, NOW + 121, NOW - 720, NOW - 721, NOW + 120.5, NOW - 720.5],
             "nbf": [NOW + 120, NOW + 121, NOW - 10**6, 0], "auth_time": [NOW - 10**6, NOW + 10**6, NOW + 0.9, 0]}
    odd = [("missing", DROP), ("null", None), ("true", True), ("false", False), ("a text", str(NOW)), ("a list", [NOW]),
           ("negative", -1), ("past the latest", 10**12 + 1), ("the latest", 10**12), ("1e99", 1e99),
           ("thirty digits", 10**30), ("nan", float("nan")), ("infinity", float("inf")),
           ("minus infinity", float("-inf"))]
    for claim, values in edges.items():
        for value in values:
            case(f"{claim} {value - NOW:+}" if value else f"{claim} zero", token(body=claims(**{claim: value})))
        for name, value in odd:
            case(f"{claim} {name}", token(body=claims(**{claim: value})))
    for name, value in (("another", "not-this-sign-ins"), ("missing", DROP), ("null", None), ("a number", 5),
                        ("longer", NONCE + "x"), ("shorter", NONCE[:-1]), ("empty", ""),
                        ("one letter changed", NONCE[:-1] + "f")):
        case(f"nonce {name}", token(body=claims(nonce=value)))
    for name, value in (("missing", DROP), ("empty", ""), ("a number", 7), ("of 255", "s" * 255), ("of 256", "s" * 256),
                        ("of 255 wide", "\u00e9" * 255), ("with a space", "kim lee")):
        case(f"sub {name}", token(body=claims(sub=value)))
    for amr in (["mfa"], ["pwd"], ["pwd", "mfa"], ["pwd", "otp"], ["pwd", "pin"], ["otp", "sms"], ["pwd", "hwk"],
                ["fpt", "face"], ["otp", "fpt"], ["kba", "sc", "rba"], ["pwd", "rba"], ["pwd", "geo"], ["pwd", "user"],
                ["swk", "pop"], ["pwd", "mca", "wia"], ["otp", "otp"], ["pwd", "made-up"], ["tel", "kba"],
                ["iris", "retina"], ["vbm", "pwd"], ["MFA"], [1, "pwd"], [["mfa"]], [], "mfa", {"mfa": 1}, None):
        case(f"amr {json.dumps(amr)}", token(body=claims(amr=amr)))
    for acr in (ACR, "silver", "Gold", "", None, [ACR], 1):
        case(f"acr {json.dumps(acr)}", token(body=claims(acr=acr)))
    case("at_hash of nothing", token(body=claims(at_hash="not-a-hash-of-anything")))
    case("shown first of three", token(body=claims(email="kim@example.test", name="Kim Example")))
    for name, more in (("email", {"preferred_username": DROP, "email": "kim@example.test"}),
                       ("name", {"preferred_username": "  ", "name": " Kim \u00a0 Example\n"}),
                       ("no name", {"preferred_username": 4}), ("long name", {"preferred_username": "k" * 200})):
        case(f"shown {name}", token(body=claims(**more)))
    case("claims not an object", token(body="[1]"))
    case("claims not json", token(body="{"))
    case("claims repeated name", token(body=json.dumps(claims(nonce="x"))[:-1] + ',"nonce":' + json.dumps(NONCE) + "}"))
    case("claims with trailing text", token(body=json.dumps(claims()) + "{}"))
    case("claims with a mark", token(body=b"\xef\xbb\xbf" + text(claims())))
    case("claims half a character", token(body=json.dumps(claims(x="\ud800"))))
    case("claims a long number", token(body=json.dumps(claims())[:-1] + ',"x":' + "9" * 5000 + "}"))
    case("claims nan elsewhere", token(body=claims(x=float("nan"))))
    return out


def answer(keys, made):
    from server import oidc
    held = keys.get("keys")
    held = [k for k in held if isinstance(k, dict)][:50] if isinstance(held, list) else []
    asked = []
    try:
        said = oidc.verify(made, lambda force: asked.append(force) or held, ISSUER, CLIENT, NONCE, now=float(NOW))
        return ["ok", said["sub"], oidc.multi_factor(said, ACR), oidc.signed_in_at(said), oidc.shown_name(said), len(asked)]
    except oidc.OidcError as e:
        assert e.status == 401
        return ["no", str(e), len(asked)]
    except Exception:   # no answer of 0.4.2 to compare with
        return ["raises", len(asked)]


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    keys, made = sets(), cases()
    assert len({name for name, _, _ in made}) == len(made)
    out = ["\t".join(["want", *(json.dumps(v) for v in (ISSUER, CLIENT, NONCE, ACR, NOW))])]
    out += [f"set\t{json.dumps(name)}\t{json.dumps(value)}" for name, value in keys.items()]
    out += ["\t".join(["token", json.dumps(name), json.dumps(of), json.dumps(t), json.dumps(answer(keys[of], t))])
            for name, of, t in made]
    return out
