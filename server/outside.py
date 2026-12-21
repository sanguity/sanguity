"""Outside contact: every request Sanguity's server makes to another host on someone's behalf (#59, #97, #94).

By default Sanguity makes no outside requests. The exceptions are opt-in, and each is made through net.py, the one
way out, under a permit made here from what the install was told to contact:

  for_source(db, source_id, purpose, pid, who, ip, issuer_only=False)
        a connected source an admin set up (connections.py): "Test this connection" and the start of a sign-in
        reach its issuer only; the rest of a sign-in also its token and registration endpoints' hosts, as its
        tested discovery named them. Read again before each request: removing the source stops contact.
  for_connection(db, connection_id, purpose, who, ip)
        a profile's connection (a sync, or revoking on disconnect): the hosts of its source while it's at the
        address the connection was made with (#926), and none once it is disconnected, even in the middle of a pull.
  for_link(db, pid, host, who, ip, also=())
        a SMART Health Link someone pasted and confirmed (shl.py): its host (a pasted Health Card's issuer), and also
        the hosts the link itself names (file locations, Health Card issuers) that the page named and they confirmed
        (#919): one it names beyond those is asked about before it's contacted, never contacted unconfirmed.
  oidc.client(db, who, ip)   (#1109, oidc.py)
        the install's sign-in provider an admin set up: its issuer's host, and the token endpoint's and the JWKS's
        as its own discovery document names them, for a sign-in, a link or an admin's Test connection; none while
        no provider is set up.
  notify.permit(db, who, ip, actor=None)   (#1130, notify.py)
        the install's own notification server an admin set (an ntfy topic): its host alone, for each notification
        someone turned on and an admin's Test; none while no server is set.
  for_directory(db, who, ip, actor=None)
        the provider directory's two published lists (#992; directory/update.py): the hosts directory/build.py names
        for them, only when an admin presses Add the lists or Update now, or once a week after an admin turned that
        on. Account-level: no profile is involved.
  updates.permit(db, who, ip)   (#1159, updates.py)
        GitHub's releases API (api.github.com), for Sanguity's latest release, at most once a day, only while an admin
        has turned checking for new versions on (the install setting updates.check). Account-level.
  for_ocr(db, who, ip)   (#1129, ocr.py)
        a text recognition language an admin downloads from the tesseract-ocr project's tessdata_fast: its host
        (raw.githubusercontent.com) only while an admin has turned that on (the install setting ocr.downloads), and
        contacted only when one presses Download. Account-level too.
  offsite_jobs.permit(db, who=None, ip=None, actor=None)   (#156, offsite_jobs.py)
        the off-site storage an admin set up (an S3-compatible bucket or a WebDAV folder): its host alone (bucket.host
        with S3 virtual-host addressing), to send, list, check, bring back and delete copies and the key envelope; none
        while off-site copies are off. http:// only when every address the name has is on the local network.

Each contact is recorded before the request is sent, so an attempt that fails is listed too:
  - as a profile activity entry "outside" with {"host", "purpose"} (account-level when no profile is involved);
  - in outside_contacts (schema 20): first and last contact and a count per profile, purpose and host, for the
    outside-connections view.
Only the host is kept: never the path, query, token, key or passcode.

  record(db, pid, host, purpose, who=None, ip=None, actor=None)
  recent(db, pid, limit=100) -> [{"at", "host", "purpose", "actor"}]   from the activity log
  view(db, s) -> what the Admin page's "Outside connections" section shows (GET /api/outside)
"""
import json, logging, sqlite3

from . import accounts, activity, config, crypto, db as dbm, net, settings

log = logging.getLogger("sanguity.outside")
TRACE = 5   # (#1159) main.TRACE: each contact's host and purpose, at the log level Trace

ACTION = "outside"
SOURCE = "Connected source: "                        # + sign-in, sync, disconnect, test
LINK, LINK_FILE, CARD_KEYS = "SMART Health Link", "SMART Health Link file", "Health Card issuer's keys"
DIRECTORY = "Provider directory"
NOTHING_ELSE = ("Sanguity contacts only the hosts listed here, and only for the reason given. Nothing else leaves "
                "this server: no telemetry, analytics, fonts or maps, no update check unless an admin turns it on, "
                "and no other host. Every request to another server goes through one gateway that refuses any host not "
                "listed, and records each contact here.")


def record(db, pid, host, purpose, who=None, ip=None, actor=None):
    """Note that Sanguity is about to contact host for purpose (a short phrase, like "SMART Health Link")."""
    host, purpose = net.norm(str(host)[:255]), str(purpose)[:80]
    log.log(TRACE, "outside contact %s for %s", host, purpose)
    activity.log(db, ACTION, who, pid, {"host": host, "purpose": purpose}, ip, actor=actor)
    now = dbm.now()
    for r in db.execute("SELECT id, host FROM outside_contacts WHERE profile_id IS ? AND purpose=?", (pid, purpose)).fetchall():
        if crypto.dec(r["host"]) == host:
            db.execute("UPDATE outside_contacts SET last=?, count=count+1 WHERE id=?", (now, r["id"]))
            return
    db.execute("INSERT INTO outside_contacts(profile_id, purpose, host, first, last) VALUES(?, ?, ?, ?, ?)",
               (pid, purpose, crypto.enc(host), now, now))


def recent(db, pid, limit=100):
    return [{"at": r["at"], "host": r["detail"].get("host"), "purpose": r["detail"].get("purpose"), "actor": r["actor"]}
            for r in activity.for_profile(db, pid, action=ACTION, limit=limit, also=False)]


# ---------------------------------------------------------------- permits (net.Permit)

def _recorder(db, pid, who, ip, actor=None):
    return lambda host, purpose: record(db, pid, host, purpose, who, ip, actor)


def _source_hosts(db, source_id, issuer_only=False):
    from . import connections, smart
    r = db.execute("SELECT * FROM smart_clients WHERE id=?", (source_id,)).fetchone() if source_id is not None else None
    if not r or not settings.connected_sources():   # (#1096) none while connected sources are off
        return set()
    return {smart.host_of(r["issuer"])} if issuer_only else connections.hosts_for(r)


def for_source(db, source_id, purpose, pid=None, who=None, ip=None, issuer_only=False):
    return net.Permit(purpose, lambda: _source_hosts(db, source_id, issuer_only), _recorder(db, pid, who, ip))


def _connection_hosts(db, connection_id):
    """Its source's hosts while the source is at the address the connection was made with, else (the source
    removed, or moved before #926) that address's host alone."""
    from . import connections, smart
    c = db.execute("SELECT state, issuer, client_id FROM connections WHERE id=?", (connection_id,)).fetchone()
    if not c or c["state"] == "disconnected" or not settings.connected_sources():
        return set()
    r = db.execute("SELECT * FROM smart_clients WHERE id=?", (c["client_id"],)).fetchone() if c["client_id"] is not None else None
    return connections.hosts_for(r) if connections.same_server(r, c) else {smart.host_of(c["issuer"])}


def for_connection(db, connection_id, purpose, who=None, ip=None):
    c = db.execute("SELECT profile_id FROM connections WHERE id=?", (connection_id,)).fetchone()
    return net.Permit(purpose, lambda: _connection_hosts(db, connection_id), _recorder(db, c["profile_id"] if c else None, who, ip))


def for_link(db, pid, host, who=None, ip=None, also=()):
    return net.Permit(LINK, {h for h in (host, *also) if h}, _recorder(db, pid, who, ip))


def directory_hosts():
    from .directory import build
    return {net.host_of(s["url"]) for s in build.SOURCES.values() if s["url"]}


def for_directory(db, who=None, ip=None, actor=None):
    return net.Permit(DIRECTORY, lambda: directory_hosts() if settings.connected_sources() else set(), _recorder(db, None, who, ip, actor))


def ocr_hosts():
    """(#1129) tessdata_fast's host while downloading languages is on, else none."""
    from . import ocr
    return {net.host_of(ocr.DOWNLOAD)} if settings.install_value("ocr.downloads") else set()


def for_ocr(db, who=None, ip=None):
    from . import ocr
    return net.Permit(ocr.PURPOSE, ocr_hosts, _recorder(db, None, who, ip))


# ---------------------------------------------------------------- the view

def _profiles(db, s, admin):
    """{id: name} of the profiles whose entries s sees: every profile for admins, else those s owns or edits."""
    if admin:
        rows = db.execute("SELECT id, name FROM profiles")
    else:
        rows = db.execute("""SELECT p.id, p.name FROM memberships m JOIN profiles p ON p.id = m.profile_id
                             WHERE m.user_id=? AND m.role IN ('owner', 'editor')""", (s["id"],))
    return {r["id"]: r["name"] for r in rows}


def _contacts(db, profiles, admin):
    out = []
    for r in db.execute("SELECT * FROM outside_contacts ORDER BY last DESC"):
        pid = r["profile_id"]
        if pid in profiles or (admin and pid is None):
            out.append({"profile": pid, "profile_name": profiles.get(pid), "purpose": r["purpose"],
                        "host": crypto.dec(r["host"]), "first": r["first"], "last": r["last"], "count": r["count"]})
    return out


def _last(contacts, hosts, pid=...):
    times = [c["last"] for c in contacts if c["purpose"].startswith(SOURCE) and c["host"] in hosts
             and (pid is ... or c["profile"] == pid)]
    return max(times) if times else None


def view(db, s):
    """Every host this install may contact, as s may see it, grouped by purpose, with when each was last contacted.
    Admins see the whole install; owners and editors their profiles' entries; nothing here is a health record. While
    connected sources are off (#1096), nothing of theirs: no sources, no directory, none contacted before."""
    from . import connections, smart
    admin, on = accounts.is_admin(db, s), settings.connected_sources()
    profiles = _profiles(db, s, admin)
    contacts = [c for c in _contacts(db, profiles, admin) if on or not (c["purpose"].startswith(SOURCE) or c["purpose"] == DIRECTORY)]
    live = [c for c in db.execute("SELECT * FROM connections WHERE state != 'disconnected' ORDER BY id")
            if on and c["profile_id"] in profiles]
    if not on:
        clients = []
    elif admin:
        clients = db.execute("SELECT * FROM smart_clients ORDER BY name, id").fetchall()
    else:
        ids = sorted({c["client_id"] for c in live if c["client_id"] is not None})
        clients = [db.execute("SELECT * FROM smart_clients WHERE id=?", (i,)).fetchone() for i in ids]
    sources = []

    def entry(name, vendor, issuer, conf, hosts, requested, tested, mine, kid):
        named = {"issuer": smart.host_of(issuer)}
        for k, key in (("token", "token_endpoint"), ("revocation", "revocation_endpoint"), ("registration", "registration_endpoint")):
            named[k] = net.host_of(conf[key]) if isinstance(conf.get(key), str) else None
        hosts = {net.norm(h) for h in hosts}
        return {"id": kid, "name": name, "vendor": vendor, "issuer": issuer,
                # what Set up a source calls it ("Epic (MyChart)"; #528: its key, "epic", was shown)
                "vendor_label": connections.GUIDES[vendor]["label"] if vendor in connections.GUIDES else None,
                "hosts": {k: net.norm(v) if v else None for k, v in named.items()}, "may_contact": sorted(hosts),
                "scopes_requested": requested, "tested": tested,
                "connections": [{"id": c["id"], "profile": c["profile_id"], "profile_name": profiles.get(c["profile_id"]),
                                 "state": c["state"], "scopes_granted": c["scopes"], "last_sync": c["last_sync"],
                                 "last_contact": _last(contacts, hosts, c["profile_id"])} for c in mine],
                "last_contact": _last(contacts, hosts)}

    for k in clients:
        conf = json.loads(k["discovery"]) if k["discovery"] else {}
        sources.append(entry(k["name"], k["vendor"], k["issuer"], conf, connections.hosts_for(k), k["scopes"], k["tested"],
                             [c for c in live if c["client_id"] == k["id"]], k["id"]))
    for c in live:   # a connection whose source an admin has since removed: its issuer only
        if c["client_id"] is None:
            sources.append(entry(c["source"], None, c["issuer"], {}, {smart.host_of(c["issuer"])}, None, None, [c], None))
    from . import notify, oidc
    signin = oidc.hosts(db) if admin else []   # (#1109) the sign-in provider's: an admin's to see, as the directory's
    told = sorted(notify.hosts())   # (#1130) the notification server: everyone's to see, as anyone may turn them on
    from . import ocr
    languages = sorted(ocr_hosts()) if admin else []   # (#1129) tessdata_fast's, while downloads are on
    from . import updates
    newer = sorted(updates.hosts()) if admin else []   # (#1159) GitHub's releases, while an admin has the check on
    from . import offsite_jobs
    stored = sorted(offsite_jobs.hosts()) if admin else []   # (#156) the off-site storage, once an admin set it up
    allowed = sorted({h for x in sources for h in x["may_contact"]} | set(signin) | set(told) | set(languages) | set(newer)
                     | set(stored))
    pick = lambda *ps: [c for c in contacts if c["purpose"] in ps]
    return {"nothing_else": NOTHING_ELSE, "admin": admin, **({"switches": switches()} if admin else {}), "connected_sources": on, "may_contact": allowed, "sources": sources,
            "health_links": pick(LINK, LINK_FILE), "card_keys": pick(CARD_KEYS),
            **({"directory": {"hosts": sorted(directory_hosts()), "contacts": pick(DIRECTORY)}} if admin and on else {}),
            **({"sign_in": {"hosts": signin, "contacts": pick(oidc.PURPOSE)}} if signin else {}),
            **({"notifications": {"hosts": told, "contacts": pick(notify.PURPOSE)}} if told else {}),
            **({"languages": {"hosts": languages, "contacts": pick(ocr.PURPOSE)}} if admin and (languages or pick(ocr.PURPOSE)) else {}),
            **({"updates": {"hosts": newer, "contacts": pick(updates.PURPOSE, ONE_CLICK)}}   # (#1598) one-click update's pull too
               if admin and (newer or pick(updates.PURPOSE, ONE_CLICK)) else {}),
            **({"offsite": {"hosts": stored, "contacts": pick(offsite_jobs.PURPOSE)}}   # (#156, off-site 4) the storage
               if admin and (stored or pick(offsite_jobs.PURPOSE)) else {}),
            "earlier": [c for c in contacts if c["purpose"].startswith(SOURCE) and c["host"] not in allowed]}


# ---------------------------------------------------------------- (#1159) the outbound proxy

PROXY_PASSWORD_META, PROXY_PASSWORD_ENV = "outside.proxy_password", "OUTBOUND_PROXY_PASSWORD"
PROXY_ENV_META = "outside.proxy_password_env"   # (#1553) the proxy the environment's password is bound to (first sent to)
UNREADABLE = "(a binding this install's keys can't read)"   # (oidc.py's too)
_password = {}   # the saved password, read once: {"proxy": the proxy's address it's for, "password"}
_warned = set()


def proxy_password_source(db=None, address=None):
    """Where the proxy's password comes from: "environment" (OUTBOUND_PROXY_PASSWORD or its _FILE, #1158's opt-in),
    "install" (saved here for the proxy at address: by default the one in force), or None."""
    if config.managed(PROXY_PASSWORD_ENV) is not None:
        return "environment"
    return "install" if _saved_password(db, address) else None


def _saved_password(db=None, address=None):
    from . import server_settings
    if "proxy" not in _password:
        own = db is None
        db = db or dbm.connect()
        try:
            stored = dbm.meta_get(db, PROXY_PASSWORD_META)
            _password.update(json.loads(crypto.dec(stored)) if stored else {"proxy": None})
        except (ValueError, crypto.KeyError_):   # (#1177) sealed with a key since removed: as none saved, set again
            log.warning("The outbound proxy's saved password can't be read with this install's keys; set it again.")
            _password.update(proxy=None)
        finally:
            if own:
                db.close()
    address = server_settings.value("OUTBOUND_PROXY") if address is None else address
    return _password.get("password") if address and _password.get("proxy") == address else None


def _env_proxy(address=None, claim=False, db=None):
    """(#1553) The proxy address the environment's password is bound to: None while it's bound to none, or UNREADABLE.
    With claim, unbound, it's bound to address. The binding follows the proxy, not the value: a changed password stays
    bound where the first went, until `python -m server.manage secrets-rebind` clears it. Read at each use (that
    command runs in another process)."""
    own = db is None
    db = db or dbm.connect()
    try:
        stored = dbm.meta_get(db, PROXY_ENV_META)
        if stored:
            try:
                return json.loads(crypto.dec(stored))["proxy"]
            except (ValueError, KeyError, TypeError, crypto.KeyError_):   # sent nowhere, never taken for unbound
                if PROXY_ENV_META not in _warned:
                    _warned.add(PROXY_ENV_META)
                    log.warning("Where %s was first sent can't be read with this install's keys, so it isn't sent: "
                                "python -m server.manage secrets-rebind binds it to the proxy in force.", PROXY_PASSWORD_ENV)
                return UNREADABLE
        if not (claim and address):
            return None
        try:
            if own:   # (from inside an outbound connection: never wait on another connection's write, nor fail on it)
                db.execute("PRAGMA busy_timeout=0")
            dbm.meta_set(db, PROXY_ENV_META, crypto.enc(json.dumps({"proxy": address})))
        except sqlite3.OperationalError as e:
            # proxy()'s own connection, locked: bound at a later use (unbound, the proxy in force is the one it would be
            # bound to, and an admin's change binds that first). Anywhere else (keep_env_password, on the admin's
            # request) it's raised: the change is refused rather than leaving the next proxy the first it goes to
            if not own or "database is locked" not in str(e):
                raise
        return address
    finally:
        if own:
            db.close()


def keep_env_password(db):
    """(#1553) As an admin changes the proxy: the environment's password is bound to the one in force, if it was sent
    to none yet (an install just upgraded), so the next isn't the first it's sent to."""
    from . import server_settings
    address = server_settings.value("OUTBOUND_PROXY")
    if config.managed(PROXY_PASSWORD_ENV) is not None and address:
        _env_proxy(address, claim=True, db=db)


def rebind_env_password(db):
    """(#1553) Clear where the environment's password is bound (secrets-rebind): it's bound to the proxy in force at its
    next use. The address it was bound to, UNREADABLE, or None when it was bound to none."""
    was = _env_proxy(db=db)
    dbm.meta_set(db, PROXY_ENV_META, None)
    _warned.discard(PROXY_ENV_META)   # (this process's: the running app's own says it once more only after a restart)
    return was


def proxy_password_elsewhere(address):
    """Whether the environment's password is bound to another proxy than address, so isn't sent to it."""
    return bool(address) and config.managed(PROXY_PASSWORD_ENV) is not None and _env_proxy() not in (None, address)


def set_proxy_password(db, value, for_proxy):
    """A password for the proxy for_proxy (the address it's kept for: sent to no other); "" removes it."""
    value = (value or "").strip()
    if len(value) > 200 or any(not 0x20 <= ord(c) <= 0x7e for c in value):
        raise ValueError("A proxy password is up to 200 letters, digits, spaces and signs.")
    dbm.meta_set(db, PROXY_PASSWORD_META, crypto.enc(json.dumps({"proxy": for_proxy, "password": value})) if value else None)
    _password.clear()


def proxy():
    """The outbound proxy in force (net.PROXY): a setting that needs a restart, with its password, or None."""
    from . import server_settings
    address = server_settings.value("OUTBOUND_PROXY")
    if not address:
        return None
    scheme, rest = address.split("://", 1)
    host, port = rest.rsplit(":", 1)
    user = server_settings.value("OUTBOUND_PROXY_USER")
    password = config.managed(PROXY_PASSWORD_ENV)
    if password is not None and user and _env_proxy(address, claim=True) != address:
        password = ""   # (#1553) the environment's goes only to the proxy it was first sent to
    elif password is None and user:
        password = _saved_password() or ""
    return net.Proxy(scheme, host.strip("[]"), int(port), user, password or "",
                     [b.strip() for b in server_settings.value("OUTBOUND_PROXY_BYPASS").split(",")])


net.PROXY = proxy


# ---------------------------------------------------------------- (#1167) the kinds' switches, the master switch, blocks

# updates.PURPOSE; an admin's Test under Outside connections; offsite_jobs.PURPOSE (#156: OFFSITE itself, so this module
# needn't import offsite_jobs)
UPDATES, PROBE, OFFSITE = "Update check", "Reachability test", "Off-site backups"
ONE_CLICK = "One-click update"   # updater.PURPOSE (#1598): the Docker daemon's pull from ghcr.io, which the updater asks for
# kind -> (its name, the install setting that switches it, what it's for, what stops while it's off)
KINDS = {
    "sources": ("Connected sources", "experimental.connectedSources", "Patient portals and health plans connected from "
                "Sources: their sign-ins, syncs and disconnects, and an admin's tests.", "Nothing is synced and nobody is "
                "contacted for them; connections and what they brought are kept."),
    "health_links": ("Health Link fetching", "outside.healthLinks", "A SMART Health Link or Health Card someone pastes and "
                     "confirms: its files, and its issuer's keys.", "A pasted link isn't fetched; the page says why."),
    "sign_in": ("Sign-in provider", "outside.signIn", "Signing in, linking an identity and an admin's test with the "
                "install's sign-in provider.", "Nobody can sign in with the provider: people sign in with a password or "
                "a passkey."),
    "notifications": ("Notifications", "outside.notifications", "What people turned on, sent to the install's own "
                      "notification server.", "Nothing is sent: one due meanwhile is tried a few times, then dropped, as Install activity says."),
    "directory": ("Provider directory updates", "outside.directory", "Epic's and Oracle Health's lists for Find your "
                  "provider, read when an admin asks or weekly.", "The lists aren't read; the ones kept stay."),
    "languages": ("Text-recognition language downloads", "ocr.downloads", "A language file an admin downloads from the "
                  "tesseract-ocr project.", "Nothing is downloaded; a language file can still be imported."),
    "updates": ("Update check", "updates.check", "Sanguity's latest release, from GitHub, once a day.",
                "Nobody is asked about new versions."),
    "offsite": ("Off-site backups", "outside.offsite", "Copies of backups sent to the target an admin set up.",
                "Nothing is sent or checked; copies already there are kept."),   # (#156)
}


CS_KINDS = ("sources", "directory")   # (#1442) the kinds only connected sources use: not listed while they're off


def kind_of(purpose):
    """The kind a permit's purpose is (None: an admin's reachability test, which only the master switch and the blocks
    govern)."""
    purpose = str(purpose)
    if purpose.startswith(SOURCE):
        return "sources"
    return {LINK: "health_links", LINK_FILE: "health_links", CARD_KEYS: "health_links", "Sign-in provider": "sign_in",
            "Notification server": "notifications", DIRECTORY: "directory", "Text recognition language": "languages",
            UPDATES: "updates", ONE_CLICK: "updates", OFFSITE: "offsite"}.get(purpose)


def kind_on(kind):
    return bool(settings.install_value(KINDS[kind][1]))


def blocked():
    return set(settings.install_value("outside.blocked") or ())


def _name(host):
    """host without its port ("[::1]:8443" -> "::1"), lowercased: blocks are of a host whatever its port (#1167's review)."""
    host = net.norm(host)
    if host.startswith("["):
        return host[1:host.index("]")] if "]" in host else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def blocked_names():
    return {_name(h) for h in blocked()}


def _address(text):
    """An address as ipaddress has it (an IPv4-mapped IPv6 one as its IPv4 address), or None for a name."""
    import ipaddress
    try:
        a = ipaddress.ip_address(str(text).split("%")[0])
    except ValueError:
        return None
    return a.ipv4_mapped or a if a.version == 6 else a


def blocked_addresses():
    return {a for a in map(_address, blocked_names()) if a is not None}


# (#1718) not UNREADABLE, the #1553 bindings' marker above, which secrets-rebind prints
SAVED_UNREADABLE = "the saved settings can't be read just now, so no outside connections are made until they can be"


def _none_why(said=None):
    """Why every outside connection is refused: "No outside connections at all", or (#1718) saved settings that can't be
    read, none read before, which never let the defaults (none off, no host blocked) through meanwhile. said: for the
    sign-in page (anyone's), without the admin's page's words."""
    if not settings.saved_unreadable():
        return "“No outside connections at all” is on, under Outside connections"
    return SAVED_UNREADABLE + ("" if said else " (Outside connections' switches and blocked hosts aren't known yet)")


def address_refusal(ip):
    """(#1167's review) Why Sanguity won't connect to the address ip a name resolved to, or None: it's blocked (by itself,
    whatever the port), or every outside connection is off."""
    if settings.install_value("outside.none"):
        return f"Sanguity won't contact {ip}: {_none_why()}."
    a = _address(ip)
    if (a is not None and a in blocked_addresses()) or _name(str(ip)) in blocked_names():   # (#1159's re-review: as addresses)
        return f"Sanguity won't contact {ip}: it's blocked under Outside connections."
    return None


def refusal(purpose, host, said=None):
    """Why Sanguity won't contact host for purpose, whatever the permit says (net.py asks before anything is sent), or
    None: "No outside connections at all" is on, host is blocked, or its kind is switched off. said: what the reason
    calls it instead of its host (#1592: the sign-in page's, for anyone signed out)."""
    host = net.norm(host)
    who = said or host
    if settings.install_value("outside.none"):
        return f"Sanguity won't contact {who}: {_none_why(said)}."
    a = _address(_name(host))
    if _name(host) in blocked_names() or (a is not None and a in blocked_addresses()):   # whatever the port
        return f"Sanguity won't contact {who}: it's blocked under Outside connections."
    kind = kind_of(purpose)
    if kind and not kind_on(kind):
        return f"Sanguity won't contact {who}: {KINDS[kind][0]} is off under Outside connections."
    return None


net.POLICY, net.ADDRESS_POLICY = refusal, address_refusal


def _covers(blocks, host):
    """Whether the blocked hosts blocks cover host, as refusal() has it: by name whatever the port, or as an address."""
    names = {_name(b) for b in blocks}
    a = _address(_name(net.norm(host)))
    return _name(net.norm(host)) in names or (a is not None and a in {_address(n) for n in names})


def _locks_out(db, before, after, request=None, s=None, *, key):
    """Turning the sign-in provider off (or every outside connection) while Sign in with OIDC only is on: everyone who
    signs in with it is locked out until it's on again; asked first. (#1711) In the words of the rules then in force
    (main._oidc_only): a password and a passkey on its own are refused too, so nobody new signs in at all. (#1719) So
    is a block that covers one of the provider's hosts (its issuer's, its token endpoint's or its JWKS's) none before
    did; its way back puts the blocks from before back."""
    from . import oidc
    if key == "outside.blocked":
        newly = [h for h in oidc.hosts(db) if _covers(after or (), h) and not _covers(before or (), h)]
        off = bool(newly)
        what = (f"{' and '.join(newly)} {'is' if len(newly) == 1 else 'are'} the sign-in provider's, so once "
                f"{'it is' if len(newly) == 1 else 'they are'} blocked")
        back = (f"python -m server.manage config set outside.blocked '{json.dumps(list(before))}' (the hosts blocked "
                "before this)" if before else "python -m server.manage config reset outside.blocked")
        title, action = "Block the sign-in provider?", "Block it"
    else:
        off = (after is False) if key == "outside.signIn" else (after is True)
        what, back = "so while the sign-in provider can't be contacted", f"python -m server.manage config reset {key}"
        title, action = "Turn off signing in with the provider?", "Turn it off"
    if not off or not oidc.only(db):
        return None
    return {"count": 1, "type": "lock them out", "title": title, "action": action,
            "message": f"Sign in with OIDC only is on, {what} nobody can sign in, "
                       "admins included: not with the provider, and not with a password, nor a passkey on its own. "
                       f"Anyone signed in now stays signed in. To put it back, on the server's command line: {back} "
                       "(or python -m server.manage oidc-only off, which lets passwords and passkeys sign in again)."}


for _k in ("outside.signIn", "outside.none", "outside.blocked"):
    settings.SETTINGS[_k].confirm = (lambda k: lambda *a, **kw: _locks_out(*a, **kw, key=k))(_k)


def _hidden_kinds():
    return () if settings.connected_sources() else CS_KINDS


def switches():
    """The kinds as Outside connections shows them: each one's name, setting, what it's for and what stops, and whether
    it's on; and the master switch."""
    gone = settings.saved_unreadable()   # (#1718) said, and the way back
    return {"none": bool(settings.install_value("outside.none")), "blocked": sorted(blocked()),
            "unreadable": (f"The saved settings can't be read just now ({gone}), so no outside connections are made "
                           "until they can be: the switches and blocked hosts saved here apply again by themselves once "
                           "the database can be read. If this stays, check the server's log and that the database file "
                           "is readable by the app's user.") if gone else None,
            "kinds": [{"kind": k, "name": n, "key": key, "for": what, "off": stops, "on": kind_on(k)}
                      for k, (n, key, what, stops) in KINDS.items() if k not in _hidden_kinds()]}


def history(db, s, kind=None, host=None, since=None, until=None, limit=200):
    """(#1167) Recent contacts from the activity log, as s may see them (admins: the install's, members: their
    profiles'), filtered by kind, host (a part of it) and time (epoch seconds, inclusive), newest first."""
    admin = accounts.is_admin(db, s)
    profiles = _profiles(db, s, admin)
    where, args = ["action=?"], [ACTION]
    if since:
        where.append("at >= ?"), args.append(int(since))
    if until:
        where.append("at <= ?"), args.append(int(until))
    host = (host or "").strip().lower()
    hidden = _hidden_kinds()
    out = []
    for r in db.execute(f"SELECT at, profile_id, actor, detail FROM activity WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT 5000", args):
        pid = r["profile_id"]
        if not (pid in profiles or (admin and pid is None)):
            continue
        d = json.loads(crypto.dec(r["detail"])) if r["detail"] else {}
        k = kind_of(d.get("purpose", ""))
        if k in hidden:
            continue
        if (kind and (k or "test") != kind) or (host and host not in str(d.get("host", ""))):
            continue
        out.append({"at": r["at"], "host": d.get("host"), "purpose": d.get("purpose"), "kind": k or "test",
                    "profile": pid, "profile_name": profiles.get(pid), "actor": r["actor"]})
        if len(out) >= limit:
            break
    return out


def clear(db):
    """Clear the history of outside contacts (the counts and every contact's activity entry, each profile's own among
    them): {profile id: how many of its went} (None: the install's own), each profile's then said in its own log by
    the caller (#1556)."""
    per = {r[0]: r[1] for r in db.execute("SELECT profile_id, COUNT(*) FROM activity WHERE action=? GROUP BY profile_id", (ACTION,))}
    db.execute("DELETE FROM activity WHERE action=?", (ACTION,))
    db.execute("DELETE FROM outside_contacts")
    return per


def probe(db, s, host, ip=None):
    """(#1167) Test whether a listed host is reachable: its name, a connection and (for https) TLS, through the
    outbound proxy where one is set; nothing is sent beyond the TLS handshake. Under a permit for that host alone,
    governed by the master switch and the blocks; recorded as any contact is."""
    host = net.norm(host)
    permit = net.Permit(PROBE, {host}, _recorder(db, None, s, ip))
    return net.probe(permit, f"{schemes(db).get(host, 'https')}://{host}/")


def schemes(db):
    """{host: "https" | "http"}: the scheme each listed host is reached with, from the addresses it was configured by
    (a connected source's issuer and the endpoints its discovery named, the sign-in provider's, the notification
    server, the directory's lists, tessdata, GitHub's releases, the off-site storage, #156). A host reached both ways is
    https's. Its port is in the host where it isn't the scheme's own (net.host_of), so the test reaches the port the
    feature does."""
    from . import notify, oidc, ocr, offsite_jobs, updates
    urls = [notify.url(), ocr.DOWNLOAD, updates.RELEASES, offsite_jobs.url()]
    from .directory import build
    urls += [x["url"] for x in build.SOURCES.values() if x["url"]]
    for r in db.execute("SELECT issuer, discovery FROM smart_clients"):
        urls.append(r["issuer"])
        conf = json.loads(r["discovery"]) if r["discovery"] else {}
        urls += [v for k, v in conf.items() if k.endswith(("_endpoint", "_uri")) and isinstance(v, str)]
    cfg = oidc.load(db)
    if oidc.configured(cfg):
        urls.append(cfg["issuer"])
        with oidc._cache.lock:
            conf = (oidc._cache.disc.get(cfg["issuer"]) or (0, None))[1] or {}
        urls += [v for k, v in conf.items() if k.endswith(("_endpoint", "_uri")) and isinstance(v, str)]
    out = {}
    for u in urls:
        scheme = str(u).split("://", 1)[0].lower() if "://" in str(u) else ""
        if scheme in ("http", "https"):
            h = net.host_of(u)
            out[h] = "https" if out.get(h) == "https" else scheme
    return out
