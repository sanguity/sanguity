"""offsite_copy: a made-up backup as an off-site copy, sealed by server/offsite.py (its nonce prefix fixed, so that the
table is the same each time) and by the store crate's seal_copy, whose bytes are written down here: its nonce is random.
Each is opened with server/offsite.py before it is given. A line is who sealed it, the backup, the copy (both hex) and
the copy's SHA-256; the data key is bytes 0 to 31."""
import hashlib, os, sys, tempfile

CRATE = "store"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DK = bytes(range(32))
NAME = "sanguity-backup-20261115-120000.tar.gz"
PLAIN = b"Zq7 fictional backup bytes!"
RUST = ("53475331ac8a5c85aec8f11e6c8d2200100000f2bfc41521a516f4916e5d66430999cc409146d032648e19609b76a1004147"
        "c2024de5fa9afbe85d8c1dda")


class Fixed:
    """In place of crypto's secrets: zeros for each token_bytes, as V8 of tests/test_offsite.py has"""

    def token_bytes(self, size):
        return bytes(size)


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import crypto, offsite
    before = crypto.secrets
    crypto.secrets = Fixed()
    out = []
    try:
        with tempfile.TemporaryDirectory() as folder:
            backup, copy = os.path.join(folder, NAME), os.path.join(folder, NAME + offsite.SUFFIX)
            with open(backup, "wb") as f:
                f.write(PLAIN)
            offsite.seal_file(backup, copy, DK)
            with open(copy, "rb") as f:
                python = f.read().hex()
            for by, sealed in (("python", python), ("rust", RUST)):
                out.append("\t".join((by, opened(offsite, folder, by, sealed).hex(), sealed,
                                      hashlib.sha256(bytes.fromhex(sealed)).hexdigest())))
    finally:
        crypto.secrets = before
    return out


def opened(offsite, folder, by, sealed):
    """What server/offsite.py makes of a copy; its refusal is raised"""
    copy, dest = os.path.join(folder, by + ".sge"), os.path.join(folder, by)
    with open(copy, "wb") as f:
        f.write(bytes.fromhex(sealed))
    offsite.unseal_file(copy, dest, [DK])
    with open(dest, "rb") as f:
        return f.read()
