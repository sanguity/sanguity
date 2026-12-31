"""second_step: the codes server/twofactor.py makes and takes, for fixed secrets and times. A line's first column says
what it is:

  code    a secret, a time step, its code
  verify  a secret, a typed text, the last step used, the time in seconds, the step verify() answers: a number, -
          for none, or ! where Python raises
  digit   a character verify() reads as a digit (its code point in hex), and the digit
  space   a character verify() passes over (its code point in hex)

Text is a JSON string. The digits and spaces are every one this Python knows."""
import base64, hashlib, json, os, sys, unicodedata

CRATE = "vault"
UNICODE = "15.0.0"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RFC = base64.b32encode(b"12345678901234567890").decode()   # RFC 6238's secret


def made_up(n, size=20):
    """A secret as new_secret() writes one, from made-up bytes"""
    return base64.b32encode(hashlib.sha256(b"made-up secret %d" % n).digest()[:size]).decode().rstrip("=")


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import twofactor
    out = []
    secrets = [RFC, made_up(1), made_up(2), made_up(3, 16), made_up(4, 10), made_up(5, 32), made_up(6, 1)]
    for secret in secrets:
        for step in (0, 1, 2, 59 // 30, 1111111109 // 30, 1234567890 // 30, 2000000000 // 30, 20000000000 // 30,
                     2 ** 40):
            out.append(f"code\t{json.dumps(secret)}\t{step}\t{twofactor._code(secret, step)}")

    def verify(secret, typed, last_step, now):
        try:
            step = twofactor.verify(secret, typed, last_step, now)
            said = "-" if step is None else str(step)
        except (ValueError, OverflowError, __import__("struct").error):
            said = "!"
        out.append(f"verify\t{json.dumps(secret)}\t{json.dumps(typed)}\t{last_step}\t{now}\t{said}")

    for secret in secrets[:3]:
        for now in (1700000010, 1700000039, 1700000040):
            current = now // 30
            for offset in (-2, -1, 0, 1, 2):
                code = twofactor._code(secret, current + offset)
                for last in (0, current + offset - 1, current + offset, current + offset + 1):
                    verify(secret, code, last, now)
    now, current = 1111111109, 1111111109 // 30
    code = twofactor._code(RFC, current)

    def shifted(zero):
        return "".join(chr(zero + int(d)) for d in code)

    typed = [code, shifted(0x0660), shifted(0xff10), shifted(0x06f0), shifted(0x1d7ce), code[:2] + shifted(0x0966)[2:],
             f"{code[:3]} {code[3:]}", f"  {code}\n", "\t".join(code), code[:3] + "\u00a0" + code[3:],
             code[:3] + "\u3000" + code[3:], code[:3] + "\x1f" + code[3:], code[:3] + "\u200b" + code[3:],
             code[:3] + "-" + code[3:], code[:5], code + "0", "0" + code, code[:5] + " ", code[:5] + "a",
             code[:5] + "\u00b2", code[:5] + "\u2460", code[:5] + "\u4e00", "+" + code[1:], "-" + code[1:], "",
             "      ", "abcdef", "000000", code + " " * 500]
    for text in typed:
        verify(RFC, text, 0, now)
    for secret in ("", RFC.lower(), RFC + "=", RFC[:-1], RFC + " ", "not base32!", "MFRGG===", "\u00e9" * 8):
        verify(secret, code, 0, now)
    for last, when in ((-1, 1), (-5, 29), (0, 29), (0, 30), (0, 59), (-1, -1), (0, -100)):
        for step in (0, 1, 2):
            verify(RFC, twofactor._code(RFC, step), last, when)

    for n in range(sys.maxunicode + 1):
        digit = unicodedata.decimal(chr(n), None)
        if digit is not None:
            out.append(f"digit\t{n:x}\t{digit}")
    out += [f"space\t{n:x}" for n in range(sys.maxunicode + 1) if chr(n).isspace()]
    return out
