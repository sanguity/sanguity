"""Named errors: a refusal carries a code beside its sentence, {"detail": <the sentence>, "code": ..., "field": ...}
(as route_policy's demo_read_only and updating answers do), so a page reads the code and the sentence can be reworded."""
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

CODES = {   # {code: where it's used}
    "not_signed_in": "a request that needs a session and has none (main.any_user, _session_still, _session_holds)",
    "passkey_unknown": "a passkey that isn't registered here (passkeys.STALE)",
    "took_too_long_password": "the step after the password or the sign-in provider, its ticket no longer good: the password again",
    "took_too_long": "a passkey's challenge no longer good: try again",
}


class Coded(HTTPException):
    def __init__(self, status, detail, code, field=None, *, more=None):
        """more: a dict added to the answer (response)."""
        if more is not None and not isinstance(more, dict):
            raise TypeError("more is a dict")
        super().__init__(status, detail)
        self.code, self.field, self.more = code, field, more


def response(status, detail, code=None, field=None, headers=None, more=None):
    """The answer: detail alone where the refusal has no code; field left out when None; more's keys added, which
    can't say detail, code or field over (ValueError)."""
    if more and (taken := {"detail", "code", "field"} & set(more)):
        raise ValueError(f"more can't replace {', '.join(sorted(taken))}")
    body = {**(more or {}), "detail": detail}
    if code is not None:
        body["code"] = code
    if field is not None:
        body["field"] = field
    return JSONResponse(body, status_code=status, headers=headers)


async def answer(request: Request, exc: Coded):
    return response(exc.status_code, exc.detail, exc.code, exc.field, exc.headers, exc.more)
