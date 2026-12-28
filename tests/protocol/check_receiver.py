#!/usr/bin/env python3
"""Posts the payload vectors to a receiver over HTTP and checks what a response shows.

    python3 vectors/check_receiver.py http://127.0.0.1:8765/ --secret "$SECRET"
    python3 vectors/check_receiver.py --start "node receiver.ts --port {port}"
    python3 vectors/check_receiver.py --list --level may

Every request of a case is posted with its exact bytes and headers. Checked: that every request
gets a response (R39), the status of each (any 2xx where the case says 200, else exactly 401 or
400), and that no response carries what the app would take for a signed answer (R12). Where a
request says "status_level": "should", the exact status is a SHOULD and is checked from --level
should on; at --level must such a request has to get a response, and the state says the rest.

A run checks status only, or status and storage, and says which in its first and its last lines.
What a receiver stores does not show over HTTP, so it is checked only with --state-command. Most
cases differ in what is held afterwards, not in the status: a run on status only does not show
that a receiver conforms, and a forwarder that stores nothing passes it. Only a run on status and
storage in which every MUST case passes ends with the line that says so.

With a URL, the receiver runs already, with the secret given by --secret or LIFE_DASHBOARD_SECRET,
and the cases signed with another secret are skipped. With --start, this script starts the
receiver itself once for every secret the cases use, with LIFE_DASHBOARD_SECRET set to it and
{port} in the command replaced by a free port, so every case runs.

With --start and --state-command, the receiver is started fresh for every case, and after the
case's requests the state command has to print what the receiver holds as JSON in the shape of
the case's "state". {port} is replaced in it too, and {dir} in both commands by an empty directory
made for that case.

A receiver is held to what it keeps (R4), and the state command says what that is: a type it prints
in any case, an empty one included, and a field it prints on any record, day or bucket of that type.
Of such a type, every record, day and bucket of the case has to be there by its uuid, date or
bucket_start, and no other; of each, every such field with the case's value, and no field the case
does not have. A type or field printed in no case is not compared. So every case is judged once all
states are in. A case with nothing of a kept type, in its state or its bodies, passes on status
only and is counted apart, and a run whose state command prints no type at all compares nothing:
its result says so, and it exits with 1.

    python3 vectors/check_receiver.py --level may \\
        --start "python3 receiver.py --port {port} --db {dir}/r.db" \\
        --state-command "python3 receiver.py --db {dir}/r.db --state"

A receiver orders payloads of different installs by their timestamp, or by its own clock when a
timestamp lies after that (R41). So every request carries "clock", the receiver's clock at the
moment that request arrives, and --clock-header NAME sends it in that header for a receiver that
takes its clock from it while it is tested. A case marked "needs_clock" is not reached on the
clock of the machine that runs the test, which is later than every timestamp in it: such a case
is skipped without --clock-header. All of them are SHOULD cases.

Standard library only, Python 3.11 or newer. Exit status: 0 when every case run passes, 1 when
one fails or the state command printed no type, 2 when the receiver cannot be reached or started,
or an option is wrong. The exit status says what passed of what was checked; the last lines say
what that was.
"""

from __future__ import annotations

import argparse
import base64
import http.client
import ipaddress
import json
import math
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

LEVELS = ["must", "should", "may"]
LEVEL_NAMES = {"must": "MUST", "should": "MUST and SHOULD", "may": "MUST, SHOULD and MAY"}
TIMEOUT = 10  # seconds: the apps give up after 10 without progress
SECRET_ENV = "LIFE_DASHBOARD_SECRET"
STATE_PARTS = ("records", "days", "buckets", "hrv")
TYPED_PARTS = ("records", "days", "buckets")
STATE_KEYS = {"records": "uuid", "days": "date", "buckets": "bucket_start"}
# A private address: private, loopback, link-local and unique-local ranges, and .local names.
PRIVATE = [ipaddress.ip_network(net) for net in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16", "::1/128", "fe80::/10", "fc00::/7")]


class SetupError(Exception):
    """The receiver could not be started or reached. Exit status 2."""


def post(url: str, body: bytes, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    """One POST without following redirects: a 3xx is the answer, as it is to the app."""
    parts = urlsplit(url)
    connection_class = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = connection_class(parts.hostname or "", parts.port, timeout=TIMEOUT)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    try:
        connection.request("POST", path, body=body, headers={**headers, "Content-Length": str(len(body))})
        response = connection.getresponse()
        return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read(1 << 20)
    finally:
        connection.close()


def wire(request: dict) -> bytes:
    """The bytes on the wire: the body's UTF-8, or body_base64 decoded when the bytes are not UTF-8."""
    return request["body"].encode("utf-8") if "body" in request else base64.b64decode(request["body_base64"])


def content_type(body: bytes) -> str:
    """What the app that wrote this body sends: iOS without a charset, Android with one."""
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    if isinstance(payload, dict) and payload.get("source") == "healthkit_ios":
        return "application/json"
    return "application/json; charset=utf-8"


def signed_answer_marks(headers: dict[str, str], body: bytes) -> list[str]:
    """What R12 keeps out of the response of a receiver without the signed answer."""
    marks = ["an X-Signature header"] if "x-signature" in headers else []
    try:
        answer = json.loads(body)
    except ValueError:
        answer = None
    if isinstance(answer, dict):
        if "life_dashboard_signed" in answer:
            marks.append("a life_dashboard_signed key")
        if isinstance(answer.get("life_dashboard"), dict) and "signed_body" in answer["life_dashboard"]:
            marks.append("a life_dashboard object with signed_body")
    return marks


def status_matches(expected: int, status: int) -> bool:
    return 200 <= status < 300 if expected == 200 else status == expected


def run_case(url: str, case: dict, extra: dict[str, str], signed_answer: bool, answered: list[bool],
             clock_header: str | None = None, should: bool = True) -> tuple[list[str], list[str], int]:
    """The statuses seen, the problems found, and how many of those break a SHOULD only. answered holds
    whether this receiver answered a request before: one that never did cannot be reached, which
    raises SetupError, and one that did and now does not has failed the request (R39). should says
    whether the run holds a status that is a SHOULD to the letter."""
    statuses, problems, only_should = [], [], 0
    total = len(case["requests"])
    for number, request in enumerate(case["requests"], 1):
        body = wire(request)
        headers = {"Content-Type": content_type(body), **extra}
        if request["signature"] is not None:
            headers["X-Signature"] = request["signature"]
        if clock_header and "clock" in request:
            headers[clock_header] = request["clock"]
        try:
            status, response_headers, answer = post(url, body, headers)
        except (OSError, http.client.HTTPException) as error:
            if not answered[0]:
                raise SetupError(f"request {number} of {case['name']}: no response ({type(error).__name__}: {error})")
            statuses.append("none")
            problems.append(f"request {number} of {total}: no response ({type(error).__name__}). Every request gets an "
                            "HTTP status, whatever its body holds (R39)")
            continue
        answered[0] = True
        statuses.append(str(status))
        expected = request["expect"]["status"]
        a_should = request["expect"].get("status_level") == "should"
        if not status_matches(expected, status) and (should or not a_should):
            wanted = "a 2xx" if expected == 200 else str(expected)
            problems.append(f"request {number} of {total}: expected {wanted}, got {status}"
                            + (". The status is a SHOULD here; that nothing is stored is the MUST" if a_should else ""))
            only_should += a_should
        if not signed_answer:
            for mark in signed_answer_marks(response_headers, answer):
                problems.append(f"request {number} of {total}: the response has {mark} (R12)")
    return statuses, problems, only_should


def same_value(expected: object, held: object) -> bool:
    """Two values that are not objects or arrays. Numbers may differ in the last digits."""
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (expected, held)):
        return math.isclose(expected, held, rel_tol=1e-9)
    return expected == held and type(expected) is type(held)


def differences(expected: object, held: object, path: str = "state") -> list[str]:
    """Where two values differ in anything, every key and every item: what two receivers hold."""
    if isinstance(expected, dict) and isinstance(held, dict):
        found = [f"{path}.{key} is missing" for key in expected.keys() - held.keys()]
        found += [f"{path}.{key} should not be there" for key in held.keys() - expected.keys()]
        for key in expected.keys() & held.keys():
            found += differences(expected[key], held[key], f"{path}.{key}")
        return sorted(found)
    if isinstance(expected, list) and isinstance(held, list) and len(expected) == len(held):
        return [d for index, pair in enumerate(zip(expected, held)) for d in differences(*pair, f"{path}[{index}]")]
    return [] if same_value(expected, held) else [f"{path} is {json.dumps(held)[:60]}, expected {json.dumps(expected)[:60]}"]


def read_state(command: str, case: dict, env: dict[str, str]) -> dict:
    """Runs the state command and returns what it prints, once it has the shape of a case's state."""
    try:
        done = subprocess.run(command, shell=True, env=env, capture_output=True, timeout=30)
        held = json.loads(done.stdout)
    except (subprocess.TimeoutExpired, ValueError) as error:
        raise SetupError(f"the state command for {case['name']} printed no JSON ({type(error).__name__})")
    if done.returncode != 0:
        raise SetupError(f"the state command for {case['name']} exited with status {done.returncode}")
    if not isinstance(held, dict):
        raise SetupError(f"the state command for {case['name']} printed JSON that is not an object")
    if set(held) - set(STATE_PARTS):
        raise SetupError(f"the state command for {case['name']} printed {', '.join(sorted(set(held) - set(STATE_PARTS)))}, "
                         f"which is none of {', '.join(STATE_PARTS)}")
    for part in TYPED_PARTS:
        kinds = held.get(part, {})
        if not isinstance(kinds, dict) or not all(isinstance(entries, dict) and all(isinstance(entry, dict)
                                                  for entry in entries.values()) for entries in kinds.values()):
            raise SetupError(f"the state command for {case['name']} printed {part} in another shape than a case's "
                             f"state: an object by type, then by {STATE_KEYS[part]}, each an object")
    if not isinstance(held.get("hrv", {}), dict):
        raise SetupError(f"the state command for {case['name']} printed hrv as something else than an object")
    return held


def field_paths(value: object, path: str = "") -> set[str]:
    """The fields of a record, a day or a bucket, nested ones as stages[].uuid. A null counts as left out."""
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if item is not None:
                inner = f"{path}.{key}" if path else key
                found |= {inner} | field_paths(item, inner)
    elif isinstance(value, list):
        for item in value:
            found |= field_paths(item, f"{path}[]")
    return found


class Kept:
    """What a receiver keeps, as its state command shows it over the whole run: every type it prints in
    any case, an empty one included, every field it prints on an entry of that type in any case, and
    whether it prints hrv. A type or field printed in one case is compared in every case."""

    def __init__(self, states: list[dict]) -> None:
        self.types: set[tuple[str, str]] = set()
        self.fields: dict[tuple[str, str], set[str]] = {}
        self.hrv = any("hrv" in held for held in states)
        for held in states:
            for part in TYPED_PARTS:
                for kind, entries in held.get(part, {}).items():
                    self.types.add((part, kind))
                    for entry in entries.values():
                        self.fields.setdefault((part, kind), set()).update(field_paths(entry))

    def field_count(self) -> int:
        return sum(len(fields) for fields in self.fields.values())

    def describe(self) -> str:
        """Such as: records of 2 types and days of 1 type, with 9 fields."""
        groups = [f"{part} of {plural(sum(p == part for p, _ in self.types), 'type')}"
                  for part in TYPED_PARTS if any(p == part for p, _ in self.types)]
        listed = " and ".join(groups) if len(groups) < 3 else f"{groups[0]}, {groups[1]} and {groups[2]}"
        return (f"{listed}, with {plural(self.field_count(), 'field')}" if groups else "no type") \
            + (", and the hrv method" if self.hrv else "")


def compare_entry(expected: object, held: object, fields: set[str], path: str, shown: str) -> list[str]:
    """One record, day or bucket that the case and the receiver both hold, on the fields the receiver keeps.
    A field it keeps has to be there with the case's value, and a field it prints has to be in the case."""
    if isinstance(expected, dict) and isinstance(held, dict):
        found = []
        for key in sorted(expected):
            inner = f"{path}.{key}" if path else key
            if inner not in fields:
                continue
            if held.get(key) is None:
                found.append(f"{shown}.{key} is missing")
            else:
                found += compare_entry(expected[key], held[key], fields, inner, f"{shown}.{key}")
        found += [f"{shown}.{key} should not be there" for key in sorted(held)
                  if key not in expected and held[key] is not None]
        return found
    if isinstance(expected, list) and isinstance(held, list):
        if len(expected) != len(held):
            return [f"{shown} has {plural(len(held), 'item')}, expected {len(expected)}"]
        return [d for index, (one, other) in enumerate(zip(expected, held))
                for d in compare_entry(one, other, fields, f"{path}[]", f"{shown}[{index}]")]
    if same_value(expected, held):
        return []
    return [f"{shown} is {json.dumps(held)[:60]}, expected {json.dumps(expected)[:60]}"]


def named_kinds(case: dict) -> set[str]:
    """The top-level keys of the bodies of a case and the types in their deleted_records: what a receiver
    might hold, or hold no longer, after it."""
    names: set[str] = set()
    for request in case["requests"]:
        try:
            body = json.loads(wire(request))
        except (ValueError, RecursionError):
            continue
        if not isinstance(body, dict):
            continue
        names.update(body)
        deleted = body.get("deleted_records")
        for entry in deleted if isinstance(deleted, list) else []:
            if isinstance(entry, dict) and isinstance(entry.get("type"), str):
                names.add(entry["type"])
    return names


def compare_state(case: dict, held: dict, kept: Kept) -> tuple[list[str], bool]:
    """What the receiver holds after a case against the case's state, on what it keeps (Kept). Of every
    type it keeps, every record, day and bucket of the case has to be there under its uuid, date or
    bucket_start, and nothing else; of each one, every field it keeps. Returns the differences, and
    whether the case was compared on storage at all: it was when it holds something of a type the
    receiver keeps, when its bodies carry or delete such a type, or when it holds nothing and the
    receiver keeps any type."""
    expected, found = case["state"], []
    for part, kind in sorted(kept.types):
        want, have = expected[part].get(kind, {}), held.get(part, {}).get(kind, {})
        shown = f"state.{part}.{kind}"
        found += [f"{shown}.{key} is missing" for key in sorted(want.keys() - have.keys())]
        found += [f"{shown}.{key} should not be there" for key in sorted(have.keys() - want.keys())]
        for key in sorted(want.keys() & have.keys()):
            found += compare_entry(want[key], have[key], kept.fields.get((part, kind), set()), "", f"{shown}.{key}")
    if kept.hrv and "hrv" in case:
        # The method of the heart rate variability of the types it keeps, by uuid or bucket_start.
        hrv_types = [(part, "heart_rate_variability") for part in ("records", "buckets")
                     if (part, "heart_rate_variability") in kept.types]
        want_keys = {key for part, kind in hrv_types for key in expected[part].get(kind, {})}
        have_keys = {key for part, kind in hrv_types for key in held.get(part, {}).get(kind, {})}
        want = {key: method for key, method in case["hrv"].items() if key in want_keys}
        have = held.get("hrv", {})
        found += [f"state.hrv.{key} is missing" for key in sorted(want) if key not in have]
        found += [f"state.hrv.{key} is {json.dumps(have[key])[:60]}, expected {json.dumps(method)}"
                  for key, method in sorted(want.items()) if key in have and have[key] != method]
        found += [f"state.hrv.{key} should not be there" for key in sorted(have_keys & have.keys() - want.keys())]
    holds = {(part, kind) for part in TYPED_PARTS for kind, entries in expected[part].items() if entries}
    named = named_kinds(case)
    touched = holds | {(part, kind) for part, kind in kept.types if kind in named}
    compared = bool(touched & kept.types) if touched else bool(kept.types)
    return found[:3] + ([f"and {len(found) - 3} more differences in the state"] if len(found) > 3 else []), compared


def not_printed(cases: list[dict], kept: Kept) -> list[str]:
    """The types and fields the cases hold that the state command printed in no case."""
    types: set[str] = set()
    fields: dict[str, set[str]] = {}
    for case in cases:
        for part in TYPED_PARTS:
            for kind, entries in case["state"][part].items():
                if not entries:
                    continue
                if (part, kind) not in kept.types:
                    types.add(f"{part}.{kind}")
                    continue
                for entry in entries.values():
                    fields.setdefault(f"{part}.{kind}", set()).update(
                        field_paths(entry) - kept.fields.get((part, kind), set()))
    return sorted(types) + [f"{name}.{field}" for name, missing in sorted(fields.items()) for field in sorted(missing)]


def private_address(host: str) -> bool:
    try:
        return any(ipaddress.ip_address(host) in net for net in PRIVATE)
    except ValueError:
        return host == "localhost" or host.endswith(".local")


def wait_for(url: str, seconds: float, process: subprocess.Popen | None = None) -> None:
    """Until the receiver answers a GET with any status: a GET stores nothing. A connection that is
    accepted is not enough, since a proxy in front, such as Docker's, accepts before the receiver
    listens. A receiver that never answers a GET is taken as ready when the time is up and it
    accepts connections."""
    parts = urlsplit(url)
    address = (parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80))
    connection_class = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    deadline = time.monotonic() + seconds
    while True:
        if process is not None and process.poll() is not None:
            raise SetupError(f"the receiver exited with status {process.returncode} before it listened")
        connection = connection_class(*address, timeout=2)
        try:
            connection.request("GET", (parts.path or "/") + (f"?{parts.query}" if parts.query else ""))
            connection.getresponse()
            return
        except (OSError, http.client.HTTPException) as error:
            if time.monotonic() >= deadline:
                try:
                    socket.create_connection(address, timeout=1).close()
                    return
                except OSError:
                    raise SetupError(f"nothing listens on {address[0]}:{address[1]} ({error})")
        finally:
            connection.close()
        time.sleep(0.2)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def stop(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "posix":
        os.killpg(process.pid, signal.SIGTERM)  # the shell and the receiver it started
    else:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def print_log(log) -> None:
    log.seek(0)
    lines = log.read().decode("utf-8", "replace").splitlines()
    if lines:
        print("  The receiver's last output:")
        for line in lines[-20:]:
            print(f"  | {line}")


def plural(count: int, word: str) -> str:
    return f"{count} {word}" + ("" if count == 1 else "s")


def describe_state(state: dict) -> str:
    records = sum(len(by_uuid) for by_uuid in state.get("records", {}).values())
    days = sum(len(by_date) for by_date in state.get("days", {}).values())
    return f"{plural(records, 'record')}, {plural(days, 'day')}" if records or days else "empty"


def list_cases(cases: list[dict], secrets: list[str]) -> None:
    width = max(len(case["name"]) for case in cases)
    print(f"{'level':<7}{'case':<{width + 2}}{'secret':<8}{'statuses':<22}state after the last request "
          "(checked with --state-command)")
    for case in cases:
        statuses = " ".join(str(request["expect"]["status"]) for request in case["requests"])
        letter = chr(ord("A") + secrets.index(case["secret"]))
        print(f"{case['level']:<7}{case['name']:<{width + 2}}{letter:<8}{statuses:<22}{describe_state(case['state'])}"
              + (", needs --clock-header" if case.get("needs_clock") else ""))
    print()
    for index, secret in enumerate(secrets):
        count = sum(case["secret"] == secret for case in cases)
        if count:
            print(f"Secret {chr(ord('A') + index)}, {plural(count, 'case')}: {secret}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Post the Life Dashboard Protocol payload vectors to a receiver and check the statuses, and "
                    "with --state-command what it stores.",
        epilog="What a receiver stores is not visible over HTTP: it is checked only with --state-command. A run "
               "on status only does not show that a receiver conforms, see vectors/README.md.",
    )
    parser.add_argument("url", nargs="?", help="the receiver's address, such as http://127.0.0.1:8765/. "
                        "With --start it may contain {port}, and defaults to http://127.0.0.1:{port}/")
    parser.add_argument("--secret", default=os.environ.get(SECRET_ENV),
                        help=f"the secret the running receiver has; defaults to ${SECRET_ENV}. "
                        "Cases signed with another secret are skipped")
    parser.add_argument("--start", metavar="COMMAND",
                        help=f"start the receiver with this shell command once per secret, with ${SECRET_ENV} "
                        "set to it and {port} replaced by a free port, and stop it afterwards")
    parser.add_argument("--state-command", metavar="COMMAND",
                        help="with --start: start the receiver fresh for every case, run this shell command after "
                        "the case's requests, and compare the JSON it prints with the case's state. {port} is "
                        "replaced, and {dir} in both commands by an empty directory made for the case")
    parser.add_argument("--level", type=str.lower, choices=LEVELS, default="must",
                        help="run the cases up to this level: must (default), should adds the SHOULD cases, may all")
    parser.add_argument("--case", action="append", metavar="NAME", help="run only this case; can be repeated")
    parser.add_argument("--header", action="append", default=[], metavar="'NAME: VALUE'",
                        help="send this header with every request too, such as an Authorization header; can be repeated")
    parser.add_argument("--signed-answer", action="store_true",
                        help="the receiver implements the optional signed answer: skip the R12 check")
    parser.add_argument("--clock-header", metavar="NAME",
                        help="send the clock of every request in this header, such as X-Test-Clock, to a receiver "
                        "that takes its clock from it while it is tested. Without it the cases that need the "
                        "receiver's clock set are skipped")
    parser.add_argument("--wait", type=float, metavar="SECONDS",
                        help="wait this long for the receiver to accept connections (default 0, with --start 30)")
    parser.add_argument("--vectors", type=Path, default=Path(__file__).resolve().parent / "payloads.json",
                        help="payloads.json; defaults to the one next to this script")
    parser.add_argument("--list", action="store_true", help="list the cases these options select and exit")
    args = parser.parse_args(argv)

    vectors = json.loads(args.vectors.read_text(encoding="utf-8"))
    levels = LEVELS[: LEVELS.index(args.level) + 1]
    names = {case["name"] for case in vectors["cases"]}
    for name in args.case or []:
        if name not in names:
            parser.error(f"no case {name!r}; --list --level may shows them all")
    cases = [case for case in vectors["cases"]
             if case["level"] in levels and (not args.case or case["name"] in args.case)]
    secrets = list(dict.fromkeys(case["secret"] for case in vectors["cases"]))
    left_out = 0 if args.case else sum(case["level"] not in levels for case in vectors["cases"])
    if not cases:
        parser.error("these options select no case")

    if args.list:
        list_cases(cases, secrets)
        if left_out:
            print(f"{plural(left_out, 'more case')} left out by --level {args.level}: --level may lists them all")
        return 0

    extra: dict[str, str] = {}
    for header in args.header:
        name, colon, value = header.partition(":")
        if not colon or not name.strip():
            parser.error(f"--header {header!r} is not 'Name: value'")
        extra[name.strip()] = value.strip()

    if args.state_command and not args.start:
        parser.error("--state-command needs --start: the state of a case is that of a receiver started for it")
    if args.clock_header is not None and not args.clock_header.strip():
        parser.error("--clock-header needs the name of a header")
    # Reached only on the clock the case gives: without a header to send it in, such a case is skipped.
    no_clock = [] if args.clock_header else [case for case in cases if case.get("needs_clock")]
    cases = [case for case in cases if case not in no_clock]
    if not cases:
        parser.error("every selected case needs the receiver's clock set: give --clock-header")
    if args.start:
        url_template = args.url or "http://127.0.0.1:{port}/"
        wait = 30.0 if args.wait is None else args.wait
        if args.state_command:
            runs = [(case["secret"], [case]) for case in cases]  # a fresh receiver for every case
        else:
            runs = [(secret, [case for case in cases if case["secret"] == secret]) for secret in secrets]
        runs = [(secret, selected) for secret, selected in runs if selected]
        skipped: list[dict] = []
    else:
        if not args.url:
            parser.error("give the receiver's URL, or --start to start it here")
        if not args.secret:
            parser.error(f"give the secret the receiver was started with, by --secret or ${SECRET_ENV}; "
                         "--list shows the secrets the cases use")
        if urlsplit(args.url).scheme not in ("http", "https"):
            parser.error(f"{args.url} is not an http:// or https:// URL")
        url_template, wait = args.url, args.wait or 0.0
        runs = [(args.secret, [case for case in cases if case["secret"] == args.secret])]
        skipped = [case for case in cases if case["secret"] != args.secret]
        cases = [case for case in cases if case not in skipped]
        if not runs[0][1]:
            parser.error("no selected case is signed with that secret: start the receiver with a secret "
                         "the cases use, --list shows them")

    checking = "status and storage" if args.state_command else "status only"
    print(f"Life Dashboard Protocol {vectors['spec']}, payload vectors version {vectors['version']}, "
          f"{LEVEL_NAMES[args.level]} cases")
    print(f"Checking: {checking}" + ("" if args.state_command else
                                      ". What the receiver stores is not checked: that takes --start and --state-command"))
    if args.state_command:
        print("A fresh receiver for every case. The lines follow once every case has run: a type or a field the "
              "state command prints in one case is compared in every case.")
    width = max(len(case["name"]) for case in cases + skipped + no_clock)
    passed, failed, status_only, must_failed = 0, 0, 0, 0
    # With a state command every case is judged once every state is in, on what the receiver keeps.
    collected: list[tuple[dict, list[str], list[str], int, dict]] = []
    unstored: list[dict] = []  # cases that hold nothing of a type the receiver keeps: compared on status only
    kept = Kept([])

    def report(case: dict, statuses: list[str], problems: list[str], only_should: int, note: str = "") -> None:
        nonlocal passed, failed, must_failed
        if problems:
            failed += 1
            must_failed += case["level"] == "must" and len(problems) > only_should
            print(f"FAIL  {case['level']:<7}{case['name']:<{width + 2}}{problems[0]}")
            for problem in problems[1:]:
                print(f"      {'':<7}{'':<{width + 2}}{problem}")
        else:
            passed += not note
            print(f"ok    {case['level']:<7}{case['name']:<{width + 2}}{' '.join(statuses)}{note}")

    def judge() -> Kept:
        """Every case run with a state command, on the types and fields its state command printed in any case."""
        kept = Kept([held for *_, held in collected])
        for case, statuses, problems, only_should, held in collected:
            found, compared = compare_state(case, held, kept)
            if not compared and not problems + found:
                unstored.append(case)
            report(case, statuses, problems + found, only_should,
                   "" if compared else "  state not compared: nothing in the case is of a type the state command prints")
        return kept

    try:
        for secret, selected in runs:
            process, log, folder = None, None, None
            env = {**os.environ, SECRET_ENV: secret}
            if args.start:
                port = free_port()
                folder = tempfile.TemporaryDirectory()

                def filled(command: str) -> str:
                    return command.replace("{port}", str(port)).replace("{dir}", folder.name)

                url = url_template.replace("{port}", str(port))
                log = tempfile.TemporaryFile()
                process = subprocess.Popen(filled(args.start), shell=True, env=env, stdout=log,
                                           stderr=subprocess.STDOUT, start_new_session=os.name == "posix")
                if not args.state_command:
                    print(f"\nStarted the receiver at {url} with secret {chr(ord('A') + secrets.index(secret))} "
                          f"({plural(len(selected), 'case')})")
            else:
                url = url_template
                print(f"\nReceiver at {url}")
            answered = [False]
            try:
                if wait or process is not None:
                    wait_for(url, wait, process)
                    answered[0] = True
                for case in selected:
                    statuses, problems, only_should = run_case(url, case, extra, args.signed_answer, answered,
                                                               args.clock_header, "should" in levels)
                    if args.state_command:
                        collected.append((case, statuses, problems, only_should,
                                          read_state(filled(args.state_command), case, env)))
                        continue
                    if not any(request["expect"]["status"] != 200 for request in case["requests"]):
                        status_only += 1
                    report(case, statuses, problems, only_should)
            except SetupError:
                if log is not None:
                    print_log(log)
                raise
            finally:
                if process is not None:
                    stop(process)
                if log is not None:
                    log.close()
                if folder is not None:
                    folder.cleanup()
    except SetupError as error:
        judge()
        print(f"\nStopped: {error}")
        return 2
    if args.state_command:
        kept = judge()

    for case in skipped:
        print(f"skip  {case['level']:<7}{case['name']:<{width + 2}}signed with secret "
              f"{chr(ord('A') + secrets.index(case['secret']))}, not the receiver's")
    for case in no_clock:
        print(f"skip  {case['level']:<7}{case['name']:<{width + 2}}needs the receiver's clock set: --clock-header")
    print(f"\n{passed} passed, {failed} failed, {len(skipped) + len(no_clock)} skipped"
          + (f", {len(unstored)} not compared on storage" if unstored else "")
          + (f", {left_out} left out by --level {args.level}" if left_out else ""))
    if skipped:
        print("A case skipped for its secret needs a receiver started with that secret (--list shows them): "
              "run again against one with --secret, or use --start to run every case.")
    if no_clock:
        print(f"{plural(len(no_clock), 'case')} skipped for the clock: what they expect depends on the receiver's clock "
              "at the moment each request arrives (R41), which the case gives. Run them with --clock-header NAME "
              "against a receiver that reads its clock from that header while it is tested, see vectors/README.md.")
    print(f"Checked: {checking}. That every request got a response (R39), the status of every request"
          + (", not R12 (--signed-answer)" if args.signed_answer else ", no signed-answer marks in a response (R12)")
          + (", and what the receiver holds after every case, as far as the state command prints it."
             if args.state_command else "."))
    if args.state_command and kept.types:
        missing = not_printed([case for case, *_ in collected], kept)
        print(f"Compared: {kept.describe()}, as the state command printed them. Of every type it printed in any "
              "case: every record, day and bucket the case holds, by uuid, date or bucket_start, and no other. "
              "Of each of those: every field it printed in any case, with the value the case gives."
              + (f" Printed in no case, so not compared: {', '.join(missing[:12])}"
                 + (f" and {len(missing) - 12} more." if len(missing) > 12 else ".") if missing else ""))
    elif args.state_command:
        print("Compared: nothing. The state command printed no type of records, days or buckets in any case.")
    if unstored and kept.types:
        print(f"{plural(len(unstored), 'case')} {'has' if len(unstored) == 1 else 'have'} nothing of a type the "
              "state command prints, in the state or in the bodies, and passed on status only: "
              + ", ".join(f"{case['name']} ({case['level']})" for case in unstored) + ".")
    # Every MUST case ran: no --case, and with a state command each case gets a receiver with its own secret.
    every_must = not args.case and not any(case["level"] == "must" for case in skipped + no_clock)
    if not args.state_command:
        print("Not checked: what the receiver stores, which HTTP does not show."
              + (f" {status_only} of the {passed + failed} cases run expect only 2xx: a receiver that accepts the "
                 "bodies passes them here, while the case is about what it stores, such as duplicates, deletions, "
                 "tombstones, late payloads, merged days, buckets or a test ping that stores nothing."
                 if status_only else ""))
        print("Result: status only. This run does not show that the receiver passes the MUST cases, and gives no "
              "right to say that it speaks the Life Dashboard Protocol: a forwarder that stores nothing passes it "
              "too. Run with --start and --state-command for status and storage, see vectors/README.md.")
    elif not kept.types:
        print("Result: status and storage, but nothing the receiver stores was compared: the state command printed "
              "no type of records, days or buckets in any case. This run does not show that the receiver passes the "
              "MUST cases. Print every type it keeps, one that holds nothing as {}, see vectors/README.md.")
    elif must_failed or not every_must:
        print("Result: status and storage. " + (f"{plural(must_failed, 'MUST case')} failed." if must_failed else
                                                "Not every MUST case ran, so this run does not show that the "
                                                "receiver passes them: run without --case."))
    else:
        must_unstored = sum(case["level"] == "must" for case in unstored)
        print("Result: status and storage. This receiver passes the MUST cases of the Life Dashboard Protocol "
              f"{vectors['spec']} vectors, on the status of every response and on what it stores, as far as its "
              f"state command prints it: {kept.describe()}."
              + (f" {plural(must_unstored, 'MUST case')} had nothing of those types and passed on status only."
                 if must_unstored else "")
              + (f" {plural(failed, 'case')} failed on what is a SHOULD or a MAY." if failed else ""))
    host = urlsplit(url_template).hostname or ""
    if not args.start and urlsplit(url_template).scheme == "http" and not private_address(host):
        print(f"Note: {host} is reached over plain http and is not a private address. "
              "A receiver should be reachable over https (R26).")
    return 1 if failed or (args.state_command and not kept.types) else 0


if __name__ == "__main__":
    sys.exit(main())
