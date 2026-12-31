-- The tables of Sanguity's database, schema version 78, as server/db.py's steps leave them.
-- Written by tools/store_schema.py: run it again rather than editing this.
CREATE TABLE memberships(
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK(role IN ('owner', 'editor', 'viewer')),
        PRIMARY KEY(user_id, profile_id));

CREATE INDEX memberships_profile ON memberships(profile_id);

CREATE TABLE documents(
        id TEXT PRIMARY KEY,                       -- random, so ids can't be guessed or enumerated
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        path TEXT NOT NULL,
        ext TEXT NOT NULL, import_id INTEGER REFERENCES imports(id) ON DELETE CASCADE, sha TEXT, rules_run INTEGER NOT NULL DEFAULT 0);

CREATE INDEX documents_profile ON documents(profile_id);

CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);

CREATE TABLE devices(
        token_hash TEXT NOT NULL,                  -- SHA-256 of the sg_device cookie; one browser, so a shared
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,   -- tablet has a row per account
        created INTEGER NOT NULL,
        last_seen INTEGER NOT NULL,
        PRIMARY KEY(token_hash, user_id));

CREATE INDEX devices_user ON devices(user_id);

CREATE TABLE activity(
        id INTEGER PRIMARY KEY,
        at INTEGER NOT NULL,
        profile_id INTEGER REFERENCES profiles(id) ON DELETE CASCADE,   -- NULL: an account event
        actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        actor TEXT NOT NULL,                       -- the username then (or "command line", "setup build")
        action TEXT NOT NULL,
        detail TEXT,                               -- JSON
        ip TEXT,
        session_id INTEGER, item TEXT);

CREATE INDEX activity_profile ON activity(profile_id, id);

CREATE TABLE recovery_codes(
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        code_hash TEXT NOT NULL,                   -- SHA-256 of the code; the code itself is shown once
        used_at INTEGER,
        PRIMARY KEY(user_id, code_hash));

CREATE INDEX activity_seen ON activity(session_id, profile_id, action, item);

CREATE TABLE signin_failures(
        at INTEGER NOT NULL,
        ip TEXT,
        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
        step TEXT);

CREATE INDEX signin_failures_at ON signin_failures(at);

CREATE TABLE results(                          -- one value of a series
        id INTEGER PRIMARY KEY,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        import_id INTEGER NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
        series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
        body TEXT NOT NULL);

CREATE INDEX results_series ON results(series_id);

CREATE INDEX results_import ON results(import_id);

CREATE TABLE upload_files(                     -- the files of an upload still receiving, one row each so a
        upload_id INTEGER NOT NULL REFERENCES uploads(id) ON DELETE CASCADE,   -- folder of thousands doesn't
        name TEXT NOT NULL,                        -- rewrite the manifest each time; they become the manifest
        file TEXT NOT NULL,                        -- its random name on disk
        path TEXT NOT NULL,                        -- relative path, encrypted
        bytes INTEGER NOT NULL,
        PRIMARY KEY(upload_id, name));

CREATE TABLE import_undos(
        id INTEGER PRIMARY KEY,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        import_id INTEGER NOT NULL,                -- no reference: the import is gone (and its id may come again)
        at INTEGER NOT NULL,                       -- when it was undone
        by_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        by_name TEXT NOT NULL,                     -- the username then
        entry TEXT NOT NULL);

CREATE INDEX import_undos_profile ON import_undos(profile_id);

CREATE TABLE settings(
        id INTEGER PRIMARY KEY,
        key TEXT NOT NULL,                         -- the setting's key in the registry ("overview.keyLabs")
        profile_id INTEGER REFERENCES profiles(id) ON DELETE CASCADE,
        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
        value TEXT,                                -- JSON, for a setting that holds no health information
        sealed TEXT,                               -- JSON, encrypted, for one that can
        changed INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,   -- NULL: a migration, import or the setup build
        CHECK(profile_id IS NULL OR user_id IS NULL),
        CHECK((value IS NULL) != (sealed IS NULL)));

CREATE UNIQUE INDEX settings_key ON settings(key, IFNULL(profile_id, 0), IFNULL(user_id, 0));

CREATE INDEX settings_profile ON settings(profile_id);

CREATE INDEX settings_user ON settings(user_id);

CREATE TABLE connect_pending(
        state_hash TEXT PRIMARY KEY,               -- SHA-256 of state; state itself is only in the browser's URL
        session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        client_id INTEGER NOT NULL REFERENCES smart_clients(id) ON DELETE CASCADE,
        connection_id INTEGER REFERENCES connections(id) ON DELETE CASCADE,   -- set: reconnecting this one
        verifier TEXT NOT NULL,                    -- the PKCE code_verifier, encrypted
        redirect_uri TEXT NOT NULL,
        scopes TEXT NOT NULL,
        token_url TEXT NOT NULL,                   -- from discovery at the start: the code goes nowhere else
        expires INTEGER NOT NULL, kinds TEXT, since TEXT);

CREATE TABLE sync_changes(
        id INTEGER PRIMARY KEY,
        import_id INTEGER NOT NULL REFERENCES imports(id) ON DELETE CASCADE,   -- the sync that made the change
        event_id INTEGER REFERENCES events(id) ON DELETE CASCADE,             -- an event updated in place...
        meta_import INTEGER REFERENCES imports(id) ON DELETE CASCADE,         -- ...or an entry of this import's meta
        previous TEXT NOT NULL,                    -- JSON, encrypted: what it was before
        CHECK((event_id IS NULL) != (meta_import IS NULL)));

CREATE INDEX sync_changes_import ON sync_changes(import_id);

CREATE INDEX sync_changes_event ON sync_changes(event_id);

CREATE INDEX sync_changes_meta ON sync_changes(meta_import);

CREATE TABLE outside_contacts(
        id INTEGER PRIMARY KEY,
        profile_id INTEGER REFERENCES profiles(id) ON DELETE CASCADE,
        purpose TEXT NOT NULL,                     -- "Connected source: sync", "SMART Health Link", ...
        host TEXT NOT NULL,                        -- host[:port], encrypted; never a path or query
        first INTEGER NOT NULL,
        last INTEGER NOT NULL,
        count INTEGER NOT NULL DEFAULT 1);

CREATE INDEX outside_contacts_profile ON outside_contacts(profile_id, purpose);

CREATE TABLE sync_removed(
        id INTEGER PRIMARY KEY,
        import_id INTEGER NOT NULL REFERENCES imports(id) ON DELETE CASCADE,   -- the removal, in the history
        home_import INTEGER NOT NULL REFERENCES imports(id) ON DELETE CASCADE, -- where the row was
        what TEXT NOT NULL CHECK(what IN ('event', 'series', 'meta')),
        row TEXT NOT NULL);

CREATE INDEX sync_removed_import ON sync_removed(import_id);

CREATE TABLE cost_marks(
        id INTEGER PRIMARY KEY,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        target TEXT NOT NULL,                      -- keyed hash (security.pepper_mac) of the payment's or claim's key
        target_key TEXT NOT NULL,                  -- the key, encrypted
        value TEXT NOT NULL,                       -- JSON, encrypted: {hsa?, claim?, same?}
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        at INTEGER NOT NULL,
        UNIQUE(profile_id, target));

CREATE TABLE "imports"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        at INTEGER NOT NULL,
        origin TEXT NOT NULL,                      -- build | dataset | upload | manual | sync (version 10 says each)
        format TEXT NOT NULL,                      -- the reader that produced it ("sanguity-data": a data.json)
        meta TEXT,                                 -- JSON: when it was built, its source, the profile-wide lists
        synced INTEGER,                            -- (version 17)
        connection_id INTEGER REFERENCES connections(id) ON DELETE SET NULL,   -- (version 19)
        note TEXT,                                 -- (version 21)
        name TEXT,                                 -- (version 25)
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL);

CREATE INDEX imports_profile ON imports(profile_id);

CREATE INDEX imports_connection ON imports(connection_id);

CREATE TABLE "users"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        pw_hash TEXT NOT NULL,
        is_admin INTEGER NOT NULL DEFAULT 0,
        disabled INTEGER NOT NULL DEFAULT 0,
        must_change_pw INTEGER NOT NULL DEFAULT 0,
        created INTEGER NOT NULL,
        totp_secret TEXT,
        totp_pending TEXT,
        totp_last_step INTEGER NOT NULL DEFAULT 0,
        pw_short INTEGER NOT NULL DEFAULT 0,
        webauthn_handle TEXT,
        temp_pw_expires INTEGER, totp_fails INTEGER NOT NULL DEFAULT 0);

CREATE TABLE "profiles"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        created INTEGER NOT NULL,
        linked_build INTEGER NOT NULL DEFAULT 0,
        build_mtime,
        watch_file TEXT,
        records_rev INTEGER NOT NULL DEFAULT 0,
        settings_seeded INTEGER NOT NULL DEFAULT 0, uid TEXT);

CREATE TABLE "sessions"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        token_hash TEXT NOT NULL UNIQUE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created INTEGER NOT NULL,
        last_seen INTEGER NOT NULL,
        expires INTEGER NOT NULL,
        ip TEXT,
        agent TEXT,
        verified_at INTEGER, idp_mfa INTEGER NOT NULL DEFAULT 0, stepped_at INTEGER, device_hash TEXT);

CREATE INDEX sessions_user ON sessions(user_id);

CREATE TABLE "passkeys"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        credential_id TEXT NOT NULL UNIQUE,
        public_key BLOB NOT NULL,
        sign_count INTEGER NOT NULL DEFAULT 0,
        rp_id TEXT NOT NULL,
        name TEXT NOT NULL,
        transports TEXT,
        created INTEGER NOT NULL,
        last_used INTEGER);

CREATE INDEX passkeys_user ON passkeys(user_id);

CREATE TABLE "uploads"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        created INTEGER NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        state TEXT NOT NULL CHECK(state IN ('receiving', 'ready', 'discarded')),
        files INTEGER NOT NULL DEFAULT 0,
        bytes INTEGER NOT NULL DEFAULT 0,
        manifest TEXT, put_back INTEGER NOT NULL DEFAULT 0);

CREATE INDEX uploads_profile ON uploads(profile_id);

CREATE TABLE "jobs"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        upload_id INTEGER NOT NULL REFERENCES uploads(id) ON DELETE CASCADE,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        state TEXT NOT NULL CHECK(state IN ('queued', 'running', 'preview', 'done', 'failed', 'discarded')),
        stage TEXT CHECK(stage IN ('detecting', 'parsing', 'saving')),
        importer TEXT,
        message TEXT,
        warnings TEXT,
        summary TEXT,
        import_id INTEGER REFERENCES imports(id) ON DELETE SET NULL,
        created INTEGER NOT NULL,
        started INTEGER,
        finished INTEGER,
        confirmed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        keep TEXT,
        labs TEXT,
        same TEXT, aside INTEGER REFERENCES uploads(id) ON DELETE SET NULL, units TEXT);

CREATE INDEX jobs_profile ON jobs(profile_id, id);

CREATE INDEX jobs_state ON jobs(state);

CREATE INDEX jobs_upload ON jobs(upload_id);

CREATE TABLE "events"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        import_id INTEGER NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
        body TEXT NOT NULL,
        detail TEXT,
        cost TEXT,
        cost_seq INTEGER,
        key_hash TEXT);

CREATE INDEX events_profile ON events(profile_id);

CREATE INDEX events_import ON events(import_id);

CREATE INDEX events_key ON events(profile_id, key_hash);

CREATE TABLE "series"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        import_id INTEGER NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
        body TEXT NOT NULL,
        key_hash TEXT);

CREATE INDEX series_profile ON series(profile_id);

CREATE INDEX series_import ON series(import_id);

CREATE INDEX series_key ON series(profile_id, key_hash);

CREATE TABLE "labmaps"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        lookup TEXT NOT NULL UNIQUE,
        importer TEXT NOT NULL,
        source TEXT NOT NULL,
        target TEXT,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,
        created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed_name TEXT,
        changed INTEGER,
        import_id INTEGER REFERENCES imports(id) ON DELETE SET NULL,
        used INTEGER,
        checked INTEGER, profile_id INTEGER REFERENCES profiles(id) ON DELETE CASCADE);

CREATE INDEX labmaps_import ON labmaps(import_id);

CREATE TABLE "smart_clients"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        vendor TEXT NOT NULL,
        issuer TEXT NOT NULL UNIQUE,
        client_id TEXT NOT NULL,
        secret TEXT,
        auth TEXT NOT NULL CHECK(auth IN ('public', 'confidential', 'dynamic')),
        scopes TEXT NOT NULL,
        discovery TEXT,
        tested INTEGER,
        created INTEGER NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed INTEGER,
        waiting INTEGER);

CREATE TABLE "connections"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        client_id INTEGER REFERENCES smart_clients(id) ON DELETE SET NULL,
        source TEXT NOT NULL,
        issuer TEXT NOT NULL,
        fhir_base TEXT NOT NULL,
        patient TEXT,
        credential TEXT CHECK(credential IN ('refresh', 'jwt', 'access')),
        secret TEXT,
        scopes TEXT,
        expires INTEGER,
        state TEXT NOT NULL CHECK(state IN ('active', 'needs reconnect', 'disconnected')),
        cursor TEXT,
        pending_cursor TEXT,
        first_job INTEGER REFERENCES jobs(id) ON DELETE SET NULL,
        last_sync INTEGER,
        next_sync INTEGER,
        failures INTEGER NOT NULL DEFAULT 0,
        error_kind TEXT,
        last_error TEXT,
        report TEXT,
        created INTEGER NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        disconnected INTEGER,
        kinds TEXT,
        since TEXT,
        attach TEXT,
        attach_bytes INTEGER NOT NULL DEFAULT 0,
        warned INTEGER);

CREATE INDEX connections_profile ON connections(profile_id);

CREATE INDEX connections_due ON connections(state, next_sync);

CREATE TABLE "same_results"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        pair TEXT NOT NULL,
        a_key TEXT NOT NULL,
        b_key TEXT NOT NULL,
        same INTEGER NOT NULL CHECK(same IN (0, 1)),
        value TEXT,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        at INTEGER NOT NULL,
        UNIQUE(profile_id, pair));

CREATE TABLE "calendar_feeds"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        token_hash TEXT NOT NULL UNIQUE,
        details TEXT NOT NULL DEFAULT 'minimal' CHECK(details IN ('minimal', 'full')),
        labs INTEGER NOT NULL DEFAULT 1,
        tz TEXT,
        created INTEGER NOT NULL,
        rotated INTEGER,
        last_fetched INTEGER,
        meds INTEGER NOT NULL DEFAULT 1, internet INTEGER NOT NULL DEFAULT 0,
        UNIQUE(profile_id, user_id));

CREATE INDEX calendar_feeds_user ON calendar_feeds(user_id);

CREATE TABLE "journal"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        body TEXT NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,
        created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed_name TEXT,
        changed INTEGER);

CREATE INDEX journal_profile ON journal(profile_id);

CREATE TABLE "share_links"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,
        token_hash TEXT NOT NULL UNIQUE,
        label TEXT,
        scope TEXT NOT NULL,
        created INTEGER NOT NULL,
        expires INTEGER NOT NULL,
        revoked INTEGER,
        revoked_name TEXT,
        views INTEGER NOT NULL DEFAULT 0,
        last_viewed INTEGER, internet INTEGER NOT NULL DEFAULT 0);

CREATE INDEX share_links_profile ON share_links(profile_id);

CREATE TABLE "journal_photos"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        entry_id INTEGER REFERENCES journal(id) ON DELETE CASCADE,
        file TEXT NOT NULL,
        type TEXT NOT NULL CHECK(type IN ('jpeg', 'png', 'webp')),
        bytes INTEGER NOT NULL,
        created INTEGER NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, spot_id INTEGER REFERENCES journal_spots(id) ON DELETE SET NULL);

CREATE INDEX journal_photos_profile ON journal_photos(profile_id, entry_id);

CREATE TABLE "med_reminders"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        body TEXT NOT NULL,
        remind INTEGER NOT NULL DEFAULT 1,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,
        created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed_name TEXT,
        changed INTEGER, paused INTEGER NOT NULL DEFAULT 0);

CREATE INDEX med_reminders_profile ON med_reminders(profile_id);

CREATE TABLE "med_doses"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        body TEXT NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,
        created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed_name TEXT,
        changed INTEGER);

CREATE INDEX med_doses_profile ON med_doses(profile_id);

CREATE TABLE "sync_skipped"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        connection_id INTEGER NOT NULL REFERENCES connections(id) ON DELETE CASCADE,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        ref_hash TEXT NOT NULL,
        detail TEXT NOT NULL,
        found INTEGER NOT NULL,
        import_id INTEGER REFERENCES imports(id) ON DELETE SET NULL);

CREATE UNIQUE INDEX sync_skipped_ref ON sync_skipped(connection_id, ref_hash);

CREATE INDEX sync_skipped_profile ON sync_skipped(profile_id);

CREATE INDEX labmaps_profile ON labmaps(profile_id);

CREATE TABLE med_entries(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        body TEXT NOT NULL,                        -- JSON, encrypted: {key, own, name, strength, dose, ..., hidden}
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,                -- the username then
        created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed_name TEXT,
        changed INTEGER);

CREATE INDEX med_entries_profile ON med_entries(profile_id);

CREATE TABLE labmap_changes(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        series INTEGER NOT NULL DEFAULT 0,
        value TEXT NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        at INTEGER NOT NULL);

CREATE INDEX labmap_changes_profile ON labmap_changes(profile_id, series);

CREATE TABLE oidc_identities(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        issuer TEXT NOT NULL,
        subject TEXT NOT NULL,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name TEXT,
        created INTEGER NOT NULL,
        last_used INTEGER,
        linked_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        UNIQUE(issuer, subject));

CREATE INDEX oidc_identities_user ON oidc_identities(user_id);

CREATE TABLE journal_spots(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        created INTEGER NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL);

CREATE INDEX journal_spots_profile ON journal_spots(profile_id);

CREATE TABLE cost_plans(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        body TEXT NOT NULL,                        -- JSON, encrypted: {start, deductible, oop, familyDeductible?, familyOop?}
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,
        created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed_name TEXT,
        changed INTEGER);

CREATE INDEX cost_plans_profile ON cost_plans(profile_id);

CREATE TABLE cost_bills(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        body TEXT NOT NULL,                        -- JSON, encrypted: {service, provider, amount, due?, claim?, file?}
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,
        created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed_name TEXT,
        changed INTEGER);

CREATE INDEX cost_bills_profile ON cost_bills(profile_id);

CREATE TABLE family_entries(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        body TEXT NOT NULL,                        -- JSON, encrypted: {key, own, relation, name, conditions, ...} or {key, hidden}
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,                -- the username then
        created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed_name TEXT,
        changed INTEGER);

CREATE INDEX family_entries_profile ON family_entries(profile_id);

CREATE TABLE notify_topics(
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        topic TEXT NOT NULL,                       -- encrypted
        created INTEGER NOT NULL, renewed INTEGER);

CREATE TABLE notify_optins(
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        created INTEGER NOT NULL,
        PRIMARY KEY(user_id, profile_id, kind));

CREATE INDEX notify_optins_profile ON notify_optins(profile_id, kind);

CREATE TABLE notify_sent(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        key TEXT NOT NULL UNIQUE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        profile_id INTEGER REFERENCES profiles(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'queued',      -- queued | sent | failed | dropped
        tries INTEGER NOT NULL DEFAULT 0,
        next_at INTEGER NOT NULL,
        created INTEGER NOT NULL,
        sent INTEGER);

CREATE INDEX notify_sent_due ON notify_sent(state, next_at);

CREATE TABLE insurance_plans(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        body TEXT NOT NULL,                        -- JSON, encrypted: {name, member, group, phones: [{label, number}]}
        front TEXT, front_type TEXT CHECK(front_type IN ('jpeg', 'png', 'webp')),
        back TEXT, back_type TEXT CHECK(back_type IN ('jpeg', 'png', 'webp')),
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,                -- the username then
        created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed_name TEXT,
        changed INTEGER);

CREATE INDEX insurance_plans_profile ON insurance_plans(profile_id);

CREATE TABLE followups(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        body TEXT NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,
        created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed_name TEXT,
        changed INTEGER);

CREATE INDEX followups_profile ON followups(profile_id);

CREATE TABLE records_requests(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        body TEXT NOT NULL,
        import_id INTEGER REFERENCES imports(id) ON DELETE SET NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,
        created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed_name TEXT,
        changed INTEGER);

CREATE INDEX records_requests_profile ON records_requests(profile_id);

CREATE TABLE document_text(
        doc_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
        state TEXT NOT NULL,
        source TEXT,
        why TEXT,
        pages INTEGER,
        read INTEGER,
        capped TEXT,
        langs TEXT,
        tries INTEGER NOT NULL DEFAULT 0,
        at INTEGER NOT NULL,
        body TEXT);

CREATE INDEX document_text_state ON document_text(state);

CREATE UNIQUE INDEX profiles_uid ON profiles(uid);

CREATE TRIGGER profiles_uid_made AFTER INSERT ON profiles WHEN NEW.uid IS NULL BEGIN
        UPDATE profiles SET uid = lower(hex(randomblob(16))) WHERE id = NEW.id;
    END;

CREATE TABLE latest_seen(
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        import_id INTEGER NOT NULL,                -- no reference: an undone import's id stays the marker
        at INTEGER NOT NULL,                       -- when the account last left Latest
        PRIMARY KEY(user_id, profile_id));

CREATE INDEX latest_seen_profile ON latest_seen(profile_id);

CREATE INDEX documents_sha ON documents(profile_id, sha);

CREATE TABLE doc_catalog(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        key_hash TEXT NOT NULL,          -- records.key_hashes of the event's key (edits.key_of)
        key TEXT NOT NULL,               -- the key itself, encrypted (Export everything carries it)
        body TEXT NOT NULL,              -- encrypted JSON: kind, keyKind, from, tags [tag ids], note, kept, filed, ruled
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL, changed INTEGER,
        UNIQUE(profile_id, key_hash));

CREATE TABLE doc_tags(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        name TEXT NOT NULL,              -- encrypted
        colour INTEGER NOT NULL,         -- an index into the palette's tag set (0-11), plain
        created INTEGER NOT NULL);

CREATE INDEX doc_tags_profile ON doc_tags(profile_id);

CREATE TABLE doc_links(            -- (owner 2026-12-12) links between a document and other records, 5.9
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        doc_hash TEXT NOT NULL,          -- records.key_hashes of the document's event key
        rec_hash TEXT NOT NULL,          -- keyed hash of the record's reference (5.9)
        body TEXT NOT NULL,              -- encrypted JSON: {doc: key, rec: reference}
        state TEXT NOT NULL CHECK(state IN ('linked','unlinked')),   -- 'unlinked' only hides a link the import made
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL,
        UNIQUE(profile_id, doc_hash, rec_hash));

CREATE INDEX doc_links_rec ON doc_links(profile_id, rec_hash);

CREATE TABLE visit_preps(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        body TEXT NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,
        created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed_name TEXT,
        changed INTEGER);

CREATE INDEX visit_preps_profile ON visit_preps(profile_id);

CREATE TABLE visit_prep_items(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        prep_id INTEGER REFERENCES visit_preps(id) ON DELETE CASCADE,   -- NULL: the general prep
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        private_to INTEGER REFERENCES users(id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        body TEXT NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,
        created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed_name TEXT,
        changed INTEGER);

CREATE INDEX visit_prep_items_prep ON visit_prep_items(profile_id, prep_id, position);

CREATE INDEX visit_prep_items_private ON visit_prep_items(profile_id, private_to);

CREATE TRIGGER visit_prep_items_unshared AFTER DELETE ON memberships BEGIN
        DELETE FROM visit_prep_items WHERE profile_id=OLD.profile_id AND private_to=OLD.user_id;
    END;

CREATE TABLE offsite_copies(
        id INTEGER PRIMARY KEY,
        target TEXT NOT NULL,          -- sha256 hex of kind|endpoint|bucket-or-folder|prefix: a change of target starts afresh
        name TEXT NOT NULL,            -- the local backup's name (backup.NAME)
        size INTEGER NOT NULL,         -- bytes of the sealed object
        sha256 TEXT NOT NULL,          -- of the sealed object
        key_id TEXT NOT NULL,          -- hex of the 4-byte id of K_out (which data key it needs; an id, not a secret)
        uploaded INTEGER NOT NULL,
        checked INTEGER, check_ok INTEGER,
        state TEXT NOT NULL CHECK(state IN ('present', 'deleted', 'missing', 'expired')),
        gone INTEGER,                  -- when it was deleted or found missing
        UNIQUE(target, name));

CREATE TABLE offsite_runs(        -- as backup_runs (version 28)
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL CHECK(kind IN ('upload', 'check', 'fetch', 'prune', 'rekey', 'list')),
        origin TEXT NOT NULL CHECK(origin IN ('manual', 'schedule')),
        state TEXT NOT NULL CHECK(state IN ('queued', 'running', 'done', 'failed')),
        file TEXT, stage TEXT, done INTEGER, total INTEGER, ok INTEGER, message TEXT, result TEXT,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created_name TEXT NOT NULL,
        created INTEGER NOT NULL, started INTEGER, finished INTEGER);

CREATE TABLE med_supply(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        body TEXT NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,
        created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed_name TEXT,
        changed INTEGER);

CREATE INDEX med_supply_profile ON med_supply(profile_id);

CREATE TABLE news_seen(
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        import_id INTEGER NOT NULL,                -- no reference: an undone import's id stays the marker
        at INTEGER NOT NULL,                       -- when it was set
        PRIMARY KEY(user_id, profile_id));

CREATE INDEX news_seen_profile ON news_seen(profile_id);

CREATE TABLE look_marks(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        kind TEXT NOT NULL CHECK(kind IN ('date_ok', 'not_same_visit')),
        target TEXT NOT NULL,
        value TEXT NOT NULL,
        created INTEGER NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL);

CREATE UNIQUE INDEX look_marks_target ON look_marks(profile_id, kind, target);

CREATE TABLE csv_maps(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        lookup TEXT NOT NULL,
        mapping TEXT NOT NULL,
        import_id INTEGER,
        used INTEGER NOT NULL DEFAULT 0,
        created INTEGER NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL);

CREATE UNIQUE INDEX csv_maps_lookup ON csv_maps(profile_id, lookup);

CREATE TABLE "edits"(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        target TEXT NOT NULL,
        target_key TEXT NOT NULL,
        action TEXT NOT NULL CHECK(action IN ('hide', 'rename', 'date', 'not_stay', 'merge', 'kind', 'kind_rule', 'result_day')),
        other TEXT,
        other_key TEXT,
        value TEXT,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        at INTEGER NOT NULL);

CREATE INDEX edits_target ON edits(profile_id, target);

CREATE TABLE doc_rules(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        position INTEGER NOT NULL,       -- the order the rules run in, the lowest first
        body TEXT NOT NULL,              -- encrypted JSON: match, field, words, tags [tag ids], kind, from, on
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL, changed INTEGER);

CREATE INDEX doc_rules_profile ON doc_rules(profile_id, position);

CREATE INDEX documents_rules_due ON documents(rules_run) WHERE rules_run < 2;

CREATE TABLE claim_appeals(id INTEGER PRIMARY KEY AUTOINCREMENT, profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
           body TEXT NOT NULL, created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created_name TEXT NOT NULL,
           created INTEGER NOT NULL, changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL, changed_name TEXT, changed INTEGER);

CREATE INDEX claim_appeals_profile ON claim_appeals(profile_id);

CREATE TABLE update_runs(
        id INTEGER PRIMARY KEY,
        run TEXT NOT NULL UNIQUE,                 -- the mailbox request's id (a UUID)
        from_version TEXT NOT NULL, to_version TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('requested', 'preparing', 'backing_up', 'applying', 'rolling_back',
                                            'done', 'rolled_back', 'failed', 'cancelled', 'stuck')),
        stage TEXT,                               -- in words, for the page
        backup TEXT,                              -- the pre-update backup's file name in BACKUP_DIR
        message TEXT,                             -- why it failed or rolled back (cleaned: no control characters, no NAME= lines)
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,
        created INTEGER NOT NULL, finished INTEGER);

CREATE TABLE "backup_runs"(
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL CHECK(kind IN ('backup', 'check')),
        origin TEXT NOT NULL CHECK(origin IN ('manual', 'schedule', 'update')),
        state TEXT NOT NULL CHECK(state IN ('queued', 'running', 'done', 'failed')),
        file TEXT, size INTEGER, stage TEXT, done INTEGER, total INTEGER, ok INTEGER, message TEXT, result TEXT,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_name TEXT NOT NULL,                -- the username then, "scheduled backup" or "updater"
        created INTEGER NOT NULL, started INTEGER, finished INTEGER);

CREATE TABLE unit_choices(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        lookup TEXT NOT NULL,
        value TEXT NOT NULL,
        import_id INTEGER,
        used INTEGER NOT NULL DEFAULT 0,
        created INTEGER NOT NULL,
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        changed INTEGER,
        changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL);

CREATE UNIQUE INDEX unit_choices_lookup ON unit_choices(profile_id, lookup);

INSERT INTO sqlite_sequence(name, seq) VALUES('imports', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('users', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('profiles', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('sessions', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('passkeys', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('uploads', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('jobs', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('events', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('series', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('labmaps', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('smart_clients', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('connections', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('same_results', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('calendar_feeds', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('journal', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('share_links', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('journal_photos', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('med_reminders', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('med_doses', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('sync_skipped', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('visit_prep_items', 0);

INSERT INTO sqlite_sequence(name, seq) VALUES('edits', 0);
