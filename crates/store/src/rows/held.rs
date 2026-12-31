//! The tables whose functions are not all handed on: the module over each says which, and why. Nothing here is reached
//! but through such a module

use super::install::Unopened;
use super::people::{PwHash, SecondStep, Secret, Totp};
use super::table;
use crate::sealed::{Kept, KeptAscii, Sealed};

table! {
    TABLES:

    /// A row goes only together with its folder and every row of its own (`people::profiles`)
    profiles {
        key id: i64;
        install;
        cols {
            Name name: String,
            Created created: i64,
            LinkedBuild linked_build: i64,
            BuildMtime build_mtime: Option<String>,
            WatchFile watch_file: Option<String>,
            RecordsRev records_rev: i64,
            SettingsSeeded settings_seeded: i64,
            Uid uid: Option<String>,
        }
    }

    /// A row goes together with every row of its own, and the step of a code is only ever raised (`people::users`)
    users {
        key id: i64;
        install;
        cols {
            Username username: String,
            PwHash pw_hash: PwHash,
            IsAdmin is_admin: bool,
            Disabled disabled: bool,
            MustChangePw must_change_pw: bool,
            Created created: i64,
            TotpPending totp_pending: Option<Sealed<Totp>>,
            PwShort pw_short: i64,
            WebauthnHandle webauthn_handle: Option<Secret>,
            TempPwExpires temp_pw_expires: Option<i64>,
        }
        fixed {
            TotpSecret totp_secret: SecondStep,
            TotpLastStep totp_last_step: i64,
            TotpFails totp_fails: i64,
        }
    }

    /// A code is used once (`people::recovery_codes`)
    recovery_codes {
        key code_hash: Secret = Secret;
        profile user_id: i64;
        cols {
            UsedAt used_at: Option<i64>,
        }
    }

    /// Sign-ins that failed. Those of no account are `None`'s (`people::own_failures`)
    signin_failures {
        key rowid: i64 = Option<i64>;
        profile user_id: Option<i64>;
        cols {
            At at: i64,
            Ip ip: Option<String>,
            Step step: Option<String>,
        }
    }

    /// Of a link made, only its views are changed, and it is revoked once (`people::share_links`)
    share_links {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            Views views: i64,
            LastViewed last_viewed: Option<i64>,
        }
        fixed {
            CreatedBy created_by: Option<i64>,
            CreatedName created_name: String,
            TokenHash token_hash: Secret,
            Label label: Option<Sealed<String>>,
            Scope scope: Sealed<Kept>,
            Created created: i64,
            Expires expires: i64,
            Internet internet: bool,
            Revoked revoked: Option<i64>,
            RevokedName revoked_name: Option<String>,
        }
    }

    /// One person's feed of one profile (`people::calendar_feeds`, `people::own_feeds`)
    calendar_feeds {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            TokenHash token_hash: Secret,
            Details details: String,
            Labs labs: i64,
            Tz tz: Option<String>,
            Created created: i64,
            Rotated rotated: Option<i64>,
            LastFetched last_fetched: Option<i64>,
            Meds meds: i64,
            Internet internet: bool,
        }
        fixed {
            UserId user_id: i64,
        }
    }

    /// Read and written one owner at a time (`install::settings`)
    settings {
        key id: i64 = Option<i64>;
        profile profile_id: Option<i64>;
        cols {
            UserId user_id: Option<i64>,
            Key key: String,
            Value value: Option<String>,
            Sealed sealed: Option<Sealed<String>>,
            Changed changed: i64,
            ChangedBy changed_by: Option<i64>,
        }
    }

    /// Written and read through the door of the history, which a later part brings: nothing of it is handed on
    activity {
        key id: i64 = Option<i64>;
        profile profile_id: Option<i64>;
        cols {
            At at: i64,
            ActorId actor_id: Option<i64>,
            Actor actor: String,
            Action action: String,
            Detail detail: Option<Sealed<KeptAscii>>,
            Ip ip: Option<String>,
            SessionId session_id: Option<i64>,
            Item item: Option<String>,
        }
    }

    /// A profile's connected source, kept for 0.4.x and never written (`install::connections`)
    connections {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            ClientId client_id: Option<i64>,
            Source source: String,
            Issuer issuer: String,
            FhirBase fhir_base: String,
            Patient patient: Option<Unopened<String>>,
            Credential credential: Option<String>,
            Secret secret: Option<Unopened<KeptAscii>>,
            Scopes scopes: Option<String>,
            Expires expires: Option<i64>,
            State state: String,
            Cursor cursor: Option<String>,
            PendingCursor pending_cursor: Option<String>,
            FirstJob first_job: Option<i64> => jobs,
            LastSync last_sync: Option<i64>,
            NextSync next_sync: Option<i64>,
            Failures failures: i64,
            ErrorKind error_kind: Option<String>,
            LastError last_error: Option<Unopened<String>>,
            Report report: Option<Unopened<KeptAscii>>,
            Created created: i64,
            CreatedBy created_by: Option<i64>,
            Disconnected disconnected: Option<i64>,
            Kinds kinds: Option<String>,
            Since since: Option<String>,
            Attach attach: Option<String>,
            AttachBytes attach_bytes: i64,
            Warned warned: Option<i64>,
        }
    }

    /// Kept like `connections`
    smart_clients {
        key id: i64 = Option<i64>;
        install;
        cols {
            Name name: String,
            Vendor vendor: String,
            Issuer issuer: String,
            ClientId client_id: String,
            Secret secret: Option<Unopened<String>>,
            Auth auth: String,
            Scopes scopes: String,
            Discovery discovery: Option<String>,
            Tested tested: Option<i64>,
            Created created: i64,
            CreatedBy created_by: Option<i64>,
            Changed changed: Option<i64>,
            Waiting waiting: Option<i64>,
        }
    }

    /// Kept like `connections`
    connect_pending {
        key state_hash: Secret = Secret;
        profile profile_id: i64;
        cols {
            SessionId session_id: i64,
            ClientId client_id: i64,
            ConnectionId connection_id: Option<i64> => connections,
            Verifier verifier: Unopened<String>,
            RedirectUri redirect_uri: String,
            Scopes scopes: String,
            TokenUrl token_url: String,
            Expires expires: i64,
            Kinds kinds: Option<String>,
            Since since: Option<String>,
        }
    }

    /// Declared for the checks alone: it is read and written by `crate::meta`
    meta {
        key k: String = String;
        install;
        cols {
            V v: Option<String>,
        }
    }
}
