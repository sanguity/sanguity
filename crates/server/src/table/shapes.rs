//! What each route of the table takes: its path's values, its query's and its body, as 0.4.2's models have them
//! (`tests/fixtures/recorded/http/shapes.tsv`). A shape has its model's name

use pycompat::json::Value;

use super::shape::Is::{
    self, Any, AtLeast, AtMostSetting, Checked, Day, Dict, Either, Exact, Inner, Int, List, Long,
    Null, Number, One, Only, Or, Sent, Strict, Text, Whole, Yes,
};
use super::shape::{Default, Field, NO_MOST, Shape, may, need, whole};
use crate::http::req::M;

const fn fields(fields: &'static [Field]) -> Shape {
    Shape {
        fields,
        absent: false,
    }
}

/// A body that may be left out
const fn or_none(fields: &'static [Field]) -> Shape {
    Shape {
        fields,
        absent: true,
    }
}

const fn long(least: usize, most: usize) -> Is {
    Long { least, most }
}

const TO_4: Is = long(0, 4);
const TO_10: Is = long(0, 10);
const TO_20: Is = long(0, 20);
const TO_30: Is = long(0, 30);
const TO_32: Is = long(0, 32);
const TO_40: Is = long(0, 40);
const TO_60: Is = long(0, 60);
const TO_63: Is = long(0, 63);
const TO_64: Is = long(0, 64);
const TO_100: Is = long(0, 100);
const TO_120: Is = long(0, 120);
const TO_160: Is = long(0, 160);
const TO_200: Is = long(0, 200);
const TO_255: Is = long(0, 255);
const TO_300: Is = long(0, 300);
const TO_400: Is = long(0, 400);
const TO_500: Is = long(0, 500);
const TO_600: Is = long(0, 600);
const TO_1000: Is = long(0, 1000);
const TO_2000: Is = long(0, 2000);
const TO_4000: Is = long(0, 4000);
const TO_20000: Is = long(0, 20_000);
const TO_48000: Is = long(0, 48_000);
const TO_4000000: Is = long(0, 4_000_000);
const FROM_1_TO_16: Is = long(1, 16);
const FROM_1_TO_64: Is = long(1, 64);
const FROM_1_TO_1024: Is = long(1, 1024);

// ---------------------------------------------------------------- the path

/// The values of a path's parameters, in their order: each a whole number, but for a few
pub fn path(template: &'static str) -> Vec<Field> {
    let named = template.split('/').filter_map(|part| {
        let name = part.strip_prefix('{')?.strip_suffix('}')?;
        Some(name.strip_suffix(":path").unwrap_or(name))
    });
    let held = |name| match name {
        "code" | "day" | "doc" | "key" | "name" | "part" | "prep_id" | "rec_hash" => Text,
        // this route looks the upload up itself
        "upload_id" if template == "/api/profiles/{pid}/uploads/{upload_id}/import" => Text,
        "side" => One(&["front", "back"]),
        _ => Whole,
    };
    named.map(|name| need(name, held(name))).collect()
}

// ---------------------------------------------------------------- the query

pub const BY_ORIGIN: &[Field] = &[may("origin", Or(&Text, Default::Text("")))];

pub const ACTIVITY: &[Field] = &[
    may("actor", Null(&Whole)),
    may("action", Null(&Text)),
    may("before", Null(&Whole)),
    may("limit", Or(&Whole, Default::Int(100))),
    may("group", Null(&Text)),
];

pub const BY_IDS: &[Field] = &[may("ids", Or(&Text, Default::Text("")))];

pub const EXPORT: &[Field] = &[
    may("cycle", Or(&Yes, Default::Yes(false))),
    may("format", Or(&Text, Default::Text("sanguity"))),
    may("include", Or(&Text, Default::Text(""))),
];

pub const BY_DOWNLOAD: &[Field] = &[may("download", Or(&Whole, Default::Int(0)))];

pub const BY_BEFORE_AND_LIMIT: &[Field] = &[
    may("before", Null(&Whole)),
    may("limit", Or(&Whole, Default::Int(100))),
];

pub const BY_PATH: &[Field] = &[need("path", Text)];

pub const BY_STATE: &[Field] = &[may("state", Null(&Text))];

pub const BY_AT: &[Field] = &[may("at", Null(&Whole))];

pub const BY_EVENT: &[Field] = &[need("event", Whole)];

pub const BY_RECORDS: &[Field] = &[may("records", Or(&Yes, Default::Yes(false)))];

pub const BY_PROFILE: &[Field] = &[may("profile", Null(&Whole))];

pub const BY_THIS_PROFILE: &[Field] = &[need("profile", Whole)];

pub const BY_Q: &[Field] = &[may("q", Or(&TO_200, Default::Text("")))];

pub const BY_ID: &[Field] = &[need("id", TO_200)];

pub const OUTSIDE_LOG: &[Field] = &[
    may("kind", Or(&Text, Default::Text(""))),
    may("host", Or(&Text, Default::Text(""))),
    may("since", Or(&Whole, Default::Int(0))),
    may("until", Or(&Whole, Default::Int(0))),
];

pub const BY_TOKEN: &[Field] = &[may("token", Or(&Text, Default::Text("")))];

pub const BY_WAS: &[Field] = &[may("was", Null(&Text))];

pub const BY_DOCS: &[Field] = &[may("docs", Or(&Text, Default::Text("")))];

pub const BY_YEAR_AND_PREVIEW: &[Field] = &[
    need("year", Whole),
    may("preview", Or(&Yes, Default::Yes(false))),
];

pub const BY_ERRORS: &[Field] = &[may("errors", Or(&Int { from: 0, to: 1 }, Default::Int(0)))];

pub const BY_RESULTS: &[Field] = &[may("results", Or(&Yes, Default::Yes(true)))];

/// The query's fields of a route, which its row names: none where it reads none
pub fn query((method, template): (M, &str)) -> &'static [Field] {
    match (method, template) {
        (M::Get, "/api/me/passkeys") | (M::Get, "/api/settings/host") => BY_ORIGIN,
        (M::Get, "/api/profiles/{pid}/activity") => ACTIVITY,
        (M::Get, "/api/profiles/{pid}/details") => BY_IDS,
        (M::Get, "/api/profiles/{pid}/export") => EXPORT,
        (M::Get, "/api/profiles/{pid}/documents/{doc}") => BY_DOWNLOAD,
        (M::Get, "/api/activity") => BY_BEFORE_AND_LIMIT,
        (M::Put, "/api/profiles/{pid}/uploads/{upload_id}/files") => BY_PATH,
        (M::Get, "/api/profiles/{pid}/jobs") => BY_STATE,
        (M::Post, "/api/profiles/{pid}/imports/{iid}/undo") => BY_AT,
        (M::Get, "/api/profiles/{pid}/edits/similar") => BY_EVENT,
        (M::Post, "/api/profiles/{pid}/labmaps")
        | (M::Patch | M::Delete, "/api/profiles/{pid}/labmaps/{mid}")
        | (M::Post, "/api/profiles/{pid}/labmaps/undo/{cid}") => BY_RECORDS,
        (M::Patch | M::Delete, "/api/labmaps/{mid}") => BY_PROFILE,
        (M::Post, "/api/labmaps/undo/{cid}") => BY_THIS_PROFILE,
        (M::Get, "/api/directory") => BY_Q,
        (M::Get, "/api/directory/entry") => BY_ID,
        (M::Get, "/api/outside/log") => OUTSIDE_LOG,
        (M::Get | M::Head, "/api/profiles/{pid}/calendar.ics") => BY_TOKEN,
        (M::Delete, "/api/profiles/{pid}/journal/{jid}") => BY_WAS,
        (M::Get, "/api/profiles/{pid}/doc-zip") => BY_DOCS,
        (M::Get, "/api/profiles/{pid}/costs/tax-report") => BY_YEAR_AND_PREVIEW,
        (M::Get, "/api/diagnostic") => BY_ERRORS,
        (M::Get, "/api/profiles/{pid}/prep") => BY_RESULTS,
        _ => &[],
    }
}

// ---------------------------------------------------------------- the body

/// The values one answer to a scanned report may decide, in all its parts together
const MOST_DECIDED: usize = 10_000;

/// 0.4.2's `ScanDecision._in_all`
fn not_too_many_decided(sent: &Value) -> Result<(), String> {
    let Value::Object(parts) = sent else {
        return Ok(());
    };
    let held = parts.values().map(|part| match part {
        Value::Array(items) => items.len(),
        Value::Object(items) => items.len(),
        _ => 0,
    });
    if held.sum::<usize>() > MOST_DECIDED {
        return Err("Too many values decided at once.".to_owned());
    }
    Ok(())
}

pub const SETUP: Shape = fields(&[
    need("code", Text),
    need("username", Text),
    need("password", Text),
    may("profile_name", Null(&Text)),
    may("demo", Or(&Yes, Default::Yes(false))),
]);

pub const LOGIN: Shape = fields(&[need("username", Text), need("password", Text)]);

pub const LOGIN_CODE: Shape = fields(&[need("ticket", Text), need("code", Text)]);

pub const PASSKEY_START: Shape = fields(&[may("ticket", Null(&Text))]);

pub const PASSKEY_FINISH: Shape = fields(&[
    need("state", Text),
    need(
        "credential",
        Dict {
            name: &Any,
            of: &Any,
            most: NO_MOST,
        },
    ),
    may("ticket", Null(&Text)),
]);

pub const PASSWORD_CHANGE: Shape = fields(&[
    may("current", Or(&Text, Default::Text(""))),
    need("new", Text),
]);

pub const FRESH_CHECK: Shape = fields(&[need("secret", Text)]);

pub const TWO_FACTOR_START: Shape = fields(&[need("password", Text)]);

pub const TWO_FACTOR_CONFIRM: Shape = fields(&[need("code", Text), need("password", Text)]);

pub const TWO_FACTOR_CODE: Shape = fields(&[need("code", Text)]);

pub const TWO_FACTOR_OFF: Shape = fields(&[need("password", Text)]);

pub const PASSKEY_ADD: Shape = fields(&[need("password", Text)]);

pub const PASSKEY_REGISTER: Shape = fields(&[
    need("state", Text),
    need(
        "credential",
        Dict {
            name: &Any,
            of: &Any,
            most: NO_MOST,
        },
    ),
    may("name", Null(&Text)),
]);

pub const PASSKEY_RENAME: Shape = fields(&[need("name", Text)]);

pub const PASSKEY_REMOVE: Shape = fields(&[need("password", Text)]);

pub const PROFILE_IN: Shape = fields(&[need("name", Text)]);

pub const PROFILE_DELETE: Shape = fields(&[need("confirm_name", Text)]);

pub const MEMBER_IN: Shape = fields(&[
    need("username", Text),
    need("role", One(&["owner", "editor", "viewer"])),
]);

pub const USER_IN: Shape = fields(&[
    need("username", Text),
    may("is_admin", Or(&Yes, Default::Yes(false))),
]);

pub const USER_REMOVE: Shape = fields(&[
    need("confirm_name", Text),
    may("hand_to", Null(&Text)),
    may("force", Or(&Yes, Default::Yes(false))),
]);

pub const OWNER_IN: Shape = fields(&[need("username", Text)]);

pub const USER_PATCH: Shape = fields(&[
    may("disabled", Null(&Yes)),
    may("is_admin", Null(&Yes)),
    may("reset_password", Or(&Yes, Default::Yes(false))),
    may("force", Or(&Yes, Default::Yes(false))),
    may("disable_2fa", Or(&Yes, Default::Yes(false))),
]);

pub const SERVER_SETTINGS: Shape = fields(&[need("require_2fa", Yes)]);

pub const START_IMPORT_OR_NONE: Shape = or_none(&[may("importer", Null(&Text))]);

pub const UNIT_PICK: Shape = fields(&[
    need("choice", One(&["apart", "alias", "other", "together"])),
    may("target", Null(&TO_120)),
]);

pub const CONFIRM_OR_NONE: Shape = or_none(&[
    may(
        "keep",
        Or(
            &List {
                of: &Text,
                least: 0,
                most: NO_MOST,
            },
            Default::List,
        ),
    ),
    may(
        "labs",
        Or(
            &Dict {
                name: &Text,
                of: &Null(&Text),
                most: NO_MOST,
            },
            Default::Object,
        ),
    ),
    may(
        "units",
        Or(
            &Dict {
                name: &Text,
                of: &Inner(&UNIT_PICK),
                most: NO_MOST,
            },
            Default::Object,
        ),
    ),
    may(
        "same",
        Or(
            &List {
                of: &Text,
                least: 0,
                most: NO_MOST,
            },
            Default::List,
        ),
    ),
]);

pub const REREAD: Shape = fields(&[
    may(
        "money_out",
        Or(
            &Dict {
                name: &Text,
                of: &Text,
                most: NO_MOST,
            },
            Default::Object,
        ),
    ),
    may("choose", Or(&Any, Default::Null)),
    may("columns", Or(&Any, Default::Null)),
    may("match_again", Or(&Yes, Default::Yes(false))),
    may(
        "dates",
        Or(
            &Dict {
                name: &Text,
                of: &Dict {
                    name: &Text,
                    of: &Text,
                    most: NO_MOST,
                },
                most: NO_MOST,
            },
            Default::Object,
        ),
    ),
]);

pub const SCAN_DECISION: Shape = fields(&[
    may(
        "confirm",
        Or(
            &List {
                of: &TO_40,
                least: 0,
                most: 10_000,
            },
            Default::List,
        ),
    ),
    may(
        "change",
        Or(
            &Dict {
                name: &TO_40,
                of: &Dict {
                    name: &TO_40,
                    of: &Either(&[
                        ("constrained-str", TO_2000),
                        (
                            "dict[constrained-str,constrained-str]",
                            Dict {
                                name: &TO_40,
                                of: &TO_2000,
                                most: 50,
                            },
                        ),
                    ]),
                    most: 10,
                },
                most: 10_000,
            },
            Default::Object,
        ),
    ),
    may(
        "leave",
        Or(
            &List {
                of: &TO_40,
                least: 0,
                most: 10_000,
            },
            Default::List,
        ),
    ),
    may(
        "add",
        Or(
            &Dict {
                name: &TO_40,
                of: &Dict {
                    name: &TO_40,
                    of: &Either(&[
                        ("constrained-str", TO_2000),
                        (
                            "dict[constrained-str,constrained-str]",
                            Dict {
                                name: &TO_40,
                                of: &TO_2000,
                                most: 50,
                            },
                        ),
                    ]),
                    most: 10,
                },
                most: 10_000,
            },
            Default::Object,
        ),
    ),
    may(
        "undo",
        Or(
            &List {
                of: &TO_40,
                least: 0,
                most: 10_000,
            },
            Default::List,
        ),
    ),
]);

pub const ONLY_SCAN_DECISION: Shape =
    fields(&[whole(Checked(&Exact(&SCAN_DECISION), not_too_many_decided))]);

pub const NAME: Shape = fields(&[may("name", Null(&Text))]);

pub const NEW_EDIT: Shape = fields(&[
    need("event", Whole),
    need(
        "action",
        One(&["hide", "rename", "date", "not_stay", "merge", "kind"]),
    ),
    may("title", Null(&Text)),
    may("t", Null(&Text)),
    may("other", Null(&Whole)),
    may("k", Null(&Text)),
    may(
        "also",
        Null(&List {
            of: &Whole,
            least: 0,
            most: NO_MOST,
        }),
    ),
    may("rule", Null(&Yes)),
]);

pub const NEW_RESULT_DAY: Shape = fields(&[
    need("day", Text),
    may("days", Null(&Whole)),
    may("mins", Null(&Whole)),
    may("imp", Null(&Whole)),
    may("test", Null(&Text)),
    may("unit", Null(&Text)),
    may("t", Null(&Text)),
    may("value", Null(&Text)),
    may("edit", Null(&Whole)),
]);

pub const DECISION: Shape = fields(&[
    need("ref", FROM_1_TO_64),
    may("same", Or(&Yes, Default::Yes(true))),
]);

pub const MARK: Shape = fields(&[
    need("ref", FROM_1_TO_64),
    need("kind", One(&["date_ok", "not_same_visit"])),
]);

pub const UNIT_CHOICE: Shape = fields(&[
    need("ref", FROM_1_TO_64),
    need("choice", One(&["apart", "alias", "other"])),
    may("target", Null(&TO_120)),
]);

pub const FIX_DATE: Shape = fields(&[
    need("ref", FROM_1_TO_64),
    need("day", FROM_1_TO_16),
    may("days", Null(&Whole)),
    may("mins", Null(&Whole)),
]);

pub const ROW: Shape = fields(&[
    may("date", Or(&TO_40, Default::Text(""))),
    may("time", Or(&TO_20, Default::Text(""))),
    may("test", Or(&TO_120, Default::Text(""))),
    may("value", Or(&TO_60, Default::Text(""))),
    may("unit", Or(&TO_30, Default::Text(""))),
    may("range", Or(&TO_60, Default::Text(""))),
    may("low", Or(&TO_20, Default::Text(""))),
    may("high", Or(&TO_20, Default::Text(""))),
    may("flag", Or(&TO_60, Default::Text(""))),
    may("lab", Or(&TO_120, Default::Text(""))),
]);

pub const UNIT_PICK_OF_MANUAL: Shape = fields(&[
    need("choice", One(&["apart", "alias", "other", "together"])),
    may("target", Null(&TO_120)),
    may("key", Null(&TO_64)),
]);

pub const ROWS: Shape = fields(&[
    may(
        "rows",
        Or(
            &List {
                of: &Inner(&ROW),
                least: 0,
                most: 200,
            },
            Default::List,
        ),
    ),
    may(
        "items",
        Or(
            &List {
                of: &Dict {
                    name: &Text,
                    of: &Any,
                    most: NO_MOST,
                },
                least: 0,
                most: 100,
            },
            Default::List,
        ),
    ),
    may(
        "units",
        Or(
            &Dict {
                name: &Text,
                of: &Inner(&UNIT_PICK_OF_MANUAL),
                most: 200,
            },
            Default::Object,
        ),
    ),
    may("save", Or(&Yes, Default::Yes(false))),
    may("keep_duplicates", Or(&Yes, Default::Yes(false))),
]);

pub const NEW_MATCH: Shape = fields(&[
    need("name", TO_120),
    may("target", Null(&TO_120)),
    may("move", Or(&Yes, Default::Yes(true))),
]);

pub const OWN_CHANGE: Shape = fields(&[
    may("target", Null(&TO_120)),
    may("move", Or(&Yes, Default::Yes(true))),
    may("keep", Or(&Yes, Default::Yes(false))),
]);

pub const CHANGE: Shape = fields(&[
    may("target", Null(&TO_120)),
    may("keep", Or(&Yes, Default::Yes(false))),
]);

pub const RETURN: Shape = fields(&[
    may("state", Null(&Text)),
    may("code", Null(&Text)),
    may("error", Null(&Text)),
]);

pub const PROOF: Shape = fields(&[may("password", Or(&Text, Default::Text("")))]);

pub const PROVIDER: Shape = fields(&[
    may("issuer", Null(&Text)),
    may("client_id", Null(&Text)),
    may("secret", Null(&Text)),
    may("label", Null(&Text)),
    may("scopes", Null(&Text)),
    may("acr", Null(&Text)),
    may("only", Null(&Yes)),
]);

pub const SUBJECT: Shape = fields(&[need("subject", Text)]);

pub const CODE: Shape = fields(&[need("code", Text)]);

pub const QUERY: Shape = fields(&[
    may("q", Or(&Text, Default::Text(""))),
    may("snippets", Or(&Yes, Default::Yes(false))),
]);

pub const VALUE: Shape = fields(&[
    need("value", Any),
    may("was", Sent(&Any, Default::Null)),
    may("was_before", Sent(&Any, Default::Null)),
    may("confirm", Or(&Any, Default::Null)),
]);

pub const RESET_OR_NONE: Shape = or_none(&[may("confirm", Or(&Any, Default::Null))]);

pub const SECTION: Shape = fields(&[
    need("section", Text),
    may("confirm", Or(&Any, Default::Null)),
]);

pub const USER_VALUE: Shape = fields(&[
    need("value", Any),
    may("was", Sent(&Any, Default::Null)),
    may("was_before", Sent(&Any, Default::Null)),
    may("confirm", Or(&Any, Default::Null)),
    may("if_unset", Or(&Yes, Default::Yes(false))),
]);

pub const UPDATE_SEEN: Shape = fields(&[may("run", Null(&TO_40))]);

pub const ONLY_UPDATE_SEEN: Shape = or_none(&[whole(Exact(&UPDATE_SEEN))]);

pub const UPDATE_TO: Shape = fields(&[need("version", TO_40)]);

pub const ONLY_UPDATE_TO: Shape = fields(&[whole(Exact(&UPDATE_TO))]);

pub const RESTART_VALUES: Shape = fields(&[
    need(
        "values",
        Dict {
            name: &Text,
            of: &Any,
            most: NO_MOST,
        },
    ),
    may("confirm", Or(&Any, Default::Null)),
]);

pub const RENAME: Shape = fields(&[need("name", Text), may("to", Or(&Any, Default::Null))]);

pub const PASTED: Shape = fields(&[need("link", TO_20000)]);

pub const FETCH: Shape = fields(&[
    need("link", TO_20000),
    may("passcode", Null(&TO_200)),
    may("confirm", Or(&Yes, Default::Yes(false))),
    may(
        "hosts",
        Or(
            &List {
                of: &Text,
                least: 0,
                most: 40,
            },
            Default::List,
        ),
    ),
]);

pub const START: Shape = fields(&[
    may("source", Null(&Whole)),
    may("issuer", Null(&Text)),
    may("connection", Null(&Whole)),
    may(
        "kinds",
        Null(&List {
            of: &Any,
            least: 0,
            most: NO_MOST,
        }),
    ),
    may("since", Null(&Text)),
]);

pub const RETURN_OF_CONNECT_RETURN: Shape = fields(&[
    may("code", Null(&Text)),
    may("state", Null(&Text)),
    may("error", Null(&Text)),
    may("error_description", Null(&Text)),
]);

/// 0.4.2's routes of connected sources go by whether `kinds` and `since` were sent, of this body and of [`START`], and
/// keep what the connection has where they weren't. Here both are null then, which a route that is turned on would have
/// to tell from a null that was sent: [`Sent`]
pub const CHOICE_OR_NONE: Shape = or_none(&[
    may(
        "kinds",
        Null(&List {
            of: &Any,
            least: 0,
            most: NO_MOST,
        }),
    ),
    may("since", Null(&Text)),
]);

pub const ONLY_CONNECTIONS: Shape = fields(&[whole(Dict {
    name: &Text,
    of: &Any,
    most: NO_MOST,
})]);

pub const REMOVE: Shape = fields(&[need("kind", Text)]);

pub const DISCONNECT_OR_NONE: Shape =
    or_none(&[may("remove_records", Or(&Yes, Default::Yes(false)))]);

pub const SOURCE: Shape = fields(&[
    may("name", Null(&Text)),
    may("vendor", Null(&Text)),
    may("issuer", Null(&Text)),
    may("client_id", Null(&Text)),
    may("secret", Null(&Text)),
    may("auth", Null(&Text)),
    may("scopes", Null(&Text)),
    may("waiting", Null(&Yes)),
]);

pub const HOST: Shape = fields(&[need("host", Text)]);

pub const CONFIRM_OF_OUTSIDE_CLEAR: Shape = fields(&[may("confirm", Or(&Any, Default::Null))]);

pub const SECRET: Shape = fields(&[may("value", Or(&Any, Default::Text("")))]);

pub const FEED_IN: Shape = fields(&[
    may(
        "details",
        Or(&One(&["minimal", "full"]), Default::Text("minimal")),
    ),
    may("labs", Or(&Yes, Default::Yes(true))),
    may("tz", Null(&Text)),
    may("meds", Or(&Yes, Default::Yes(true))),
    may("internet", Or(&Strict(&Yes), Default::Yes(false))),
]);

pub const ROTATE_IN_OR_NONE: Shape = or_none(&[may("internet", Null(&Strict(&Yes)))]);

pub const FEED_PATCH: Shape = fields(&[
    may("details", Null(&One(&["minimal", "full"]))),
    may("labs", Null(&Yes)),
    may("tz", Null(&Text)),
    may("meds", Null(&Yes)),
    may("internet", Null(&Strict(&Yes))),
]);

pub const ENTRY: Shape = fields(&[
    need("kind", One(&["note", "symptom", "side_effect", "mood"])),
    need("t", Text),
    may("title", Null(&Text)),
    may("severity", Null(&Strict(&Whole))),
    may("note", Null(&Text)),
    may("med", Null(&Text)),
    may(
        "where",
        Null(&List {
            of: &Any,
            least: 0,
            most: NO_MOST,
        }),
    ),
    may("group", Null(&Text)),
    may(
        "photos",
        Null(&List {
            of: &Any,
            least: 0,
            most: NO_MOST,
        }),
    ),
    may("mood", Null(&Strict(&Whole))),
    may("energy", Null(&Strict(&Whole))),
    may("was", Null(&Text)),
]);

pub const GROUP: Shape = fields(&[
    need("group", Text),
    need("t", Text),
    may("note", Null(&Text)),
    need(
        "items",
        List {
            of: &Any,
            least: 0,
            most: NO_MOST,
        },
    ),
]);

pub const SPOT_NAME: Shape = fields(&[need("name", Text)]);

pub const SPOT_MERGE: Shape = fields(&[need("into", Strict(&Whole))]);

pub const OPTIONS: Shape = fields(&[
    may("appointment", Null(&Whole)),
    may("since", Null(&TO_10)),
    may(
        "sections",
        Or(
            &List {
                of: &Text,
                least: 0,
                most: 30,
            },
            Default::List,
        ),
    ),
    may(
        "labs",
        Or(
            &List {
                of: &Text,
                least: 0,
                most: 20,
            },
            Default::List,
        ),
    ),
    may("questions", Null(&TO_4000)),
    may(
        "leave_out",
        Or(
            &List {
                of: &TO_300,
                least: 0,
                most: 200,
            },
            Default::List,
        ),
    ),
]);

pub const LAB_DAY: Shape = fields(&[
    need("day", TO_10),
    may(
        "charts",
        Or(
            &List {
                of: &Text,
                least: 0,
                most: 100,
            },
            Default::List,
        ),
    ),
    may(
        "more",
        Or(
            &List {
                of: &Text,
                least: 0,
                most: 20,
            },
            Default::List,
        ),
    ),
    may("span", Or(&TO_4, Default::Text("2y"))),
    may("check", Or(&Yes, Default::Yes(false))),
]);

pub const CARD: Shape = fields(&[need(
    "card",
    Dict {
        name: &Any,
        of: &Any,
        most: NO_MOST,
    },
)]);

pub const SAVE: Shape = fields(&[
    need(
        "card",
        Dict {
            name: &Any,
            of: &Any,
            most: NO_MOST,
        },
    ),
    may("was", Null(&Text)),
]);

pub const PDF: Shape = fields(&[
    may(
        "paper",
        Or(&One(&["letter", "a4"]), Default::Text("letter")),
    ),
    may("form", Or(&One(&["page", "wallet"]), Default::Text("page"))),
    may(
        "qr",
        Null(&List {
            of: &Text,
            least: 0,
            most: NO_MOST,
        }),
    ),
    may("qrText", Null(&Text)),
    may("was", Null(&Text)),
]);

pub const IMAGE: Shape = fields(&[may("wallet", Or(&Yes, Default::Yes(false)))]);

pub const MARK_OF_KEYDOCS: Shape = fields(&[
    need("event", Whole),
    need(
        "kind",
        One(&["advance_directive", "poa", "polst", "dnr", "organ", "other"]),
    ),
    may("kept", Or(&Null(&TO_400), Default::Text(""))),
]);

pub const REC_REF: Shape = fields(&[need("type", TO_20), need("id", Strict(&Whole))]);

pub const ADD_BODY: Shape = fields(&[
    need("upload", Whole),
    need(
        "files",
        AtMostSetting(
            &List {
                of: &FROM_1_TO_1024,
                least: 1,
                most: NO_MOST,
            },
            "UPLOAD_MAX_FILES",
        ),
    ),
    may("one", Or(&Yes, Default::Yes(false))),
    may("title", Null(&TO_200)),
    may("skip_known", Or(&Yes, Default::Yes(false))),
    may("at", Null(&TO_32)),
    may("link", Null(&Inner(&REC_REF))),
]);

pub const WAS: Shape = fields(&[
    may("title", Sent(&Null(&Text), Default::Null)),
    may("date", Sent(&Null(&TO_40), Default::Null)),
    may("kind", Sent(&Null(&TO_40), Default::Null)),
    may("keyKind", Sent(&Null(&TO_40), Default::Null)),
    may("from", Sent(&Null(&TO_400), Default::Null)),
    may("note", Sent(&Null(&TO_4000), Default::Null)),
    may("kept", Sent(&Null(&TO_400), Default::Null)),
]);

pub const DETAILS: Shape = fields(&[
    may("kind", Sent(&Null(&TO_40), Default::Null)),
    may("keyKind", Sent(&Null(&TO_40), Default::Null)),
    may("from", Sent(&Null(&TO_400), Default::Null)),
    may(
        "tags",
        Sent(
            &Null(&List {
                of: &Whole,
                least: 0,
                most: 1000,
            }),
            Default::Null,
        ),
    ),
    may(
        "add_tags",
        Sent(
            &Null(&List {
                of: &Strict(&Whole),
                least: 0,
                most: 100,
            }),
            Default::Null,
        ),
    ),
    may(
        "remove_tags",
        Sent(
            &Null(&List {
                of: &Strict(&Whole),
                least: 0,
                most: 100,
            }),
            Default::Null,
        ),
    ),
    may("note", Sent(&Null(&TO_4000), Default::Null)),
    may("kept", Sent(&Null(&TO_400), Default::Null)),
    may("filed", Sent(&Null(&Only(true)), Default::Null)),
    may("title", Sent(&Null(&TO_300), Default::Null)),
    may("date", Sent(&Null(&Day), Default::Null)),
    may("suggest", Sent(&Null(&Only(false)), Default::Null)),
    may("was", Sent(&Null(&Inner(&WAS)), Default::Null)),
]);

pub const BULK: Shape = fields(&[
    may(
        "docs",
        Sent(
            &List {
                of: &TO_64,
                least: 0,
                most: 1000,
            },
            Default::List,
        ),
    ),
    may(
        "add_tags",
        Sent(
            &Null(&List {
                of: &Strict(&Whole),
                least: 0,
                most: 100,
            }),
            Default::Null,
        ),
    ),
    may(
        "remove_tags",
        Sent(
            &Null(&List {
                of: &Strict(&Whole),
                least: 0,
                most: 100,
            }),
            Default::Null,
        ),
    ),
    may("kind", Sent(&Null(&TO_40), Default::Null)),
    may("from", Sent(&Null(&TO_400), Default::Null)),
    may("filed", Sent(&Null(&Only(true)), Default::Null)),
    may("undo", Sent(&Null(&TO_48000), Default::Null)),
]);

pub const NEW_TAG: Shape = fields(&[need("name", TO_600), need("colour", Strict(&Whole))]);

pub const TAG_CHANGE: Shape = fields(&[
    may("name", Null(&TO_600)),
    may("colour", Null(&Strict(&Whole))),
]);

pub const TAG_UNDO: Shape = fields(&[
    need("id", Strict(&Whole)),
    need("name", TO_600),
    need("colour", Strict(&Whole)),
    need(
        "docs",
        List {
            of: &Strict(&Whole),
            least: 0,
            most: 200_000,
        },
    ),
    may("sig", Null(&TO_4000000)),
]);

pub const TAG_RESTORE: Shape = fields(&[need("undo", Inner(&TAG_UNDO))]);

pub const DOC_VIEWS: Shape = fields(&[need("value", Any), may("was", Sent(&Any, Default::Null))]);

pub const LINK_BODY: Shape = fields(&[need("rec", Inner(&REC_REF))]);

pub const RULE_IN: Shape = fields(&[
    may("match", Sent(&Null(&TO_10), Default::Null)),
    may("field", Sent(&Null(&TO_10), Default::Null)),
    may("words", Sent(&Null(&TO_400), Default::Null)),
    may(
        "tags",
        Sent(
            &Null(&List {
                of: &Strict(&Whole),
                least: 0,
                most: 40,
            }),
            Default::Null,
        ),
    ),
    may("kind", Sent(&Null(&TO_40), Default::Null)),
    may("from", Sent(&Null(&TO_400), Default::Null)),
    may("on", Sent(&Null(&Strict(&Yes)), Default::Null)),
]);

pub const RULE_CHANGE: Shape = fields(&[
    may("match", Sent(&Null(&TO_10), Default::Null)),
    may("field", Sent(&Null(&TO_10), Default::Null)),
    may("words", Sent(&Null(&TO_400), Default::Null)),
    may(
        "tags",
        Sent(
            &Null(&List {
                of: &Strict(&Whole),
                least: 0,
                most: 40,
            }),
            Default::Null,
        ),
    ),
    may("kind", Sent(&Null(&TO_40), Default::Null)),
    may("from", Sent(&Null(&TO_400), Default::Null)),
    may("on", Sent(&Null(&Strict(&Yes)), Default::Null)),
    may("move", Sent(&Null(&One(&["up", "down"])), Default::Null)),
]);

pub const APPLY: Shape = fields(&[
    may("dry", Or(&Strict(&Yes), Default::Yes(false))),
    may("titles", Or(&Strict(&Yes), Default::Yes(false))),
]);

pub const UNDO: Shape = fields(&[need(
    "undo",
    Dict {
        name: &TO_10,
        of: &Either(&[("int", Strict(&Whole)), ("constrained-str", TO_64)]),
        most: 10,
    },
)]);

pub const LINK_IN: Shape = fields(&[
    may("label", Or(&TO_160, Default::Text(""))),
    may(
        "sections",
        Or(
            &List {
                of: &Text,
                least: 0,
                most: 21,
            },
            Default::List,
        ),
    ),
    may(
        "labs",
        Or(
            &List {
                of: &Text,
                least: 0,
                most: 100,
            },
            Default::List,
        ),
    ),
    may("from", Null(&TO_10)),
    may("to", Null(&TO_10)),
    may("hours", Or(&Whole, Default::Int(168))),
    may("seen_as", Null(&TO_160)),
    may("internet", Or(&Strict(&Yes), Default::Yes(false))),
]);

pub const MARK_OF_COSTS_MARK: Shape = fields(&[
    may("payment", Null(&Text)),
    may("event", Null(&Whole)),
    may("hsa", Null(&One(&["HSA", "FSA", "none", "auto"]))),
    may("claim", Null(&Whole)),
    may(
        "same",
        Null(&Either(&[
            ("literal['auto']", One(&["auto"])),
            ("bool", Yes),
        ])),
    ),
]);

pub const PLAN: Shape = fields(&[
    need("start", Text),
    may(
        "deductible",
        Null(&Either(&[("float", Number), ("str", Text)])),
    ),
    may("oop", Null(&Either(&[("float", Number), ("str", Text)]))),
    may(
        "familyDeductible",
        Null(&Either(&[("float", Number), ("str", Text)])),
    ),
    may(
        "familyOop",
        Null(&Either(&[("float", Number), ("str", Text)])),
    ),
    may("was", Null(&Text)),
]);

pub const BILL: Shape = fields(&[
    need("service", Text),
    may("provider", Or(&Text, Default::Text(""))),
    may("amount", Null(&Either(&[("float", Number), ("str", Text)]))),
    may("due", Null(&Text)),
    may("claim", Null(&Whole)),
    may("file_import", Null(&Whole)),
    may("drop_file", Or(&Yes, Default::Yes(false))),
    may("was", Null(&Text)),
]);

pub const CHECK_IN: Shape = fields(&[need("name", Text)]);

pub const SCHEDULE_IN: Shape = fields(&[
    need("schedule", One(&["off", "daily", "weekly"])),
    need("keep", Whole),
]);

pub const TEST_IN: Shape = fields(&[
    may(
        "kind",
        Or(&One(&["s3", "sftp", "webdav"]), Default::Text("s3")),
    ),
    may("endpoint", Or(&TO_300, Default::Text(""))),
    may("region", Or(&TO_63, Default::Text(""))),
    may("bucket", Or(&TO_255, Default::Text(""))),
    may("prefix", Or(&TO_200, Default::Text("sanguity"))),
    may(
        "addressing",
        Or(&One(&["path", "virtual"]), Default::Text("path")),
    ),
    may("user", Or(&TO_200, Default::Text(""))),
    may("access_key_id", Or(&Any, Default::Null)),
    may("secret", Or(&Any, Default::Null)),
    may("password", Or(&Any, Default::Null)),
    may(
        "deletes",
        Or(&One(&["sanguity", "storage"]), Default::Text("sanguity")),
    ),
    may("lock_days", Or(&Whole, Default::Int(0))),
]);

pub const ONLY_TEST_IN: Shape = fields(&[whole(Exact(&TEST_IN))]);

pub const CONFIGURE_IN: Shape = fields(&[
    may(
        "kind",
        Or(&One(&["s3", "sftp", "webdav"]), Default::Text("s3")),
    ),
    may("endpoint", Or(&TO_300, Default::Text(""))),
    may("region", Or(&TO_63, Default::Text(""))),
    may("bucket", Or(&TO_255, Default::Text(""))),
    may("prefix", Or(&TO_200, Default::Text("sanguity"))),
    may(
        "addressing",
        Or(&One(&["path", "virtual"]), Default::Text("path")),
    ),
    may("user", Or(&TO_200, Default::Text(""))),
    may("access_key_id", Or(&Any, Default::Null)),
    may("secret", Or(&Any, Default::Null)),
    may("password", Or(&Any, Default::Null)),
    may("escrow", Or(&Yes, Default::Yes(true))),
    may("key_file_kept", Or(&Yes, Default::Yes(false))),
    may("send", Null(&TO_20)),
    may("keep_daily", Null(&Whole)),
    may("keep_weekly", Null(&Whole)),
    may("keep_monthly", Null(&Whole)),
    may("deletes", Null(&TO_20)),
    may("lock_days", Null(&Whole)),
    may("check", Null(&TO_20)),
    may("limit_kbps", Null(&Whole)),
]);

pub const ONLY_CONFIGURE_IN: Shape = fields(&[whole(Exact(&CONFIGURE_IN))]);

pub const POLICY_IN: Shape = fields(&[
    may("send", Null(&TO_20)),
    may("keep_daily", Null(&Whole)),
    may("keep_weekly", Null(&Whole)),
    may("keep_monthly", Null(&Whole)),
    may("deletes", Null(&TO_20)),
    may("lock_days", Null(&Whole)),
    may("check", Null(&TO_20)),
    may("limit_kbps", Null(&Whole)),
]);

pub const ONLY_POLICY_IN: Shape = fields(&[whole(Exact(&POLICY_IN))]);

pub const CONFIRM_IN: Shape = fields(&[
    may("w1", Or(&Any, Default::Null)),
    may("w2", Or(&Any, Default::Null)),
    may("saved", Or(&Yes, Default::Yes(false))),
]);

pub const ONLY_CONFIRM_IN: Shape = fields(&[whole(Exact(&CONFIRM_IN))]);

pub const NAME_IN: Shape = fields(&[need("name", TO_100)]);

pub const ONLY_NAME_IN: Shape = fields(&[whole(Exact(&NAME_IN))]);

pub const OFF_IN: Shape = fields(&[may("delete_copies", Or(&Yes, Default::Yes(false)))]);

pub const ONLY_OFF_IN: Shape = fields(&[whole(Exact(&OFF_IN))]);

pub const DETAILS_OF_PERSON: Shape = fields(&[
    may("birthDate", Null(&Text)),
    may("sex", Null(&Text)),
    may("maxHr", Null(&Number)),
    may("dueDate", Null(&Text)),
    may(
        "targets",
        Null(&Dict {
            name: &Any,
            of: &Any,
            most: NO_MOST,
        }),
    ),
    may("bloodType", Null(&Text)),
    may(
        "contacts",
        Null(&List {
            of: &Any,
            least: 0,
            most: NO_MOST,
        }),
    ),
    may(
        "contactsWas",
        Null(&List {
            of: &Any,
            least: 0,
            most: NO_MOST,
        }),
    ),
]);

pub const HEIGHT: Shape = fields(&[
    need("date", Text),
    may("unit", Or(&One(&["cm", "ftin"]), Default::Text("cm"))),
    may("cm", Null(&Number)),
    may("ft", Null(&Number)),
    may("inches", Null(&Number)),
]);

pub const TURN: Shape = fields(&[need("on", Yes)]);

pub const CONDITION: Shape = fields(&[may("name", Null(&Text)), may("onset", Null(&Text))]);

pub const FAMILY_FIELDS: Shape = fields(&[
    may("relation", Null(&Text)),
    may("name", Null(&Text)),
    may(
        "conditions",
        Or(
            &List {
                of: &Inner(&CONDITION),
                least: 0,
                most: NO_MOST,
            },
            Default::List,
        ),
    ),
    may("status", Null(&Text)),
    may("deathAge", Null(&Text)),
    may("note", Null(&Text)),
    may("key", Null(&Text)),
    may("was", Null(&Text)),
]);

pub const HIDDEN: Shape = fields(&[need("key", Text), need("hidden", Yes)]);

pub const AMOUNT: Shape = fields(&[may("amount", Null(&Number)), may("unit", Null(&Text))]);

pub const REMINDER: Shape = fields(&[
    need("med", Text),
    may(
        "times",
        Or(
            &List {
                of: &Text,
                least: 0,
                most: NO_MOST,
            },
            Default::List,
        ),
    ),
    may(
        "amounts",
        Null(&List {
            of: &Null(&Inner(&AMOUNT)),
            least: 0,
            most: NO_MOST,
        }),
    ),
    need(
        "days",
        List {
            of: &Text,
            least: 0,
            most: NO_MOST,
        },
    ),
    need("start", Text),
    may("until", Null(&Text)),
    may("tz", Null(&Text)),
    may("asneeded", Or(&Yes, Default::Yes(false))),
    may("dose", Null(&Inner(&AMOUNT))),
    may("on", Or(&Yes, Default::Yes(true))),
    may("was", Null(&Text)),
]);

pub const SWITCH: Shape = fields(&[may("on", Null(&Yes)), may("paused", Null(&Yes))]);

pub const DOSE: Shape = fields(&[
    need("med", Text),
    need("t", Text),
    need("status", Text),
    may("note", Null(&Text)),
    may("slot", Null(&Text)),
    may("amount", Null(&Number)),
    may("unit", Null(&Text)),
    may("asneeded", Or(&Yes, Default::Yes(false))),
    may("day", Null(&Text)),
    may(
        "seen",
        Null(&List {
            of: &Strict(&Whole),
            least: 0,
            most: 1000,
        }),
    ),
    may(
        "seen_phone",
        Null(&List {
            of: &Strict(&Whole),
            least: 0,
            most: 1000,
        }),
    ),
    may("was", Null(&Text)),
]);

pub const DOC_BACK: Shape = fields(&[need("doc", TO_64)]);

pub const MED_FIELDS: Shape = fields(&[
    may("name", Null(&Text)),
    may("strength", Null(&Text)),
    may("dose", Null(&Text)),
    may("route", Null(&Text)),
    may("start", Null(&Text)),
    may("stop", Null(&Text)),
    may("status", Null(&Text)),
    may("prescriber", Null(&Text)),
    may("note", Null(&Text)),
    may("reason", Null(&Text)),
    may("key", Null(&Text)),
    may(
        "again",
        Null(&List {
            of: &Any,
            least: 0,
            most: NO_MOST,
        }),
    ),
    may("was", Null(&Text)),
    may(
        "links",
        Null(&List {
            of: &Inner(&DOC_BACK),
            least: 0,
            most: 500,
        }),
    ),
]);

pub const TAKING: Shape = fields(&[
    need("key", Text),
    need("day", Text),
    may("reason", Null(&Text)),
    may("ahead", Null(&Strict(&Yes))),
]);

pub const TAKING_BACK: Shape = fields(&[
    need("key", Text),
    need(
        "was",
        Dict {
            name: &Any,
            of: &Any,
            most: NO_MOST,
        },
    ),
]);

pub const SUPPLY_QTY: Shape = fields(&[
    may(
        "amount",
        Null(&Either(&[
            ("int", Strict(&Whole)),
            ("float", Strict(&Number)),
        ])),
    ),
    may("unit", Null(&Text)),
]);

pub const SUPPLY_SET: Shape = fields(&[
    need("med", Text),
    may(
        "usual_days",
        Null(&Either(&[
            ("int", Strict(&Whole)),
            ("float", Strict(&Number)),
        ])),
    ),
    may("usual_qty", Null(&Inner(&SUPPLY_QTY))),
    may(
        "lead",
        Null(&Either(&[
            ("int", Strict(&Whole)),
            ("float", Strict(&Number)),
        ])),
    ),
    may("remind", Or(&Strict(&Yes), Default::Yes(false))),
    may("off", Or(&Strict(&Yes), Default::Yes(false))),
    may("was", Null(&Text)),
]);

pub const SUPPLY_COUNT: Shape = fields(&[
    need("med", Text),
    need("day", Text),
    may(
        "amount",
        Null(&Either(&[
            ("int", Strict(&Whole)),
            ("float", Strict(&Number)),
        ])),
    ),
    may("unit", Null(&Text)),
]);

pub const SUPPLY_WAS: Shape = fields(&[need("med", Text), may("was", Null(&Text))]);

pub const TOKEN: Shape = fields(&[need("token", Text)]);

pub const CHOICE_OF_ME_NOTIFY: Shape =
    fields(&[need("profile", Whole), need("kind", Text), need("on", Yes)]);

pub const PHONE: Shape = fields(&[may("label", Null(&TO_200)), may("number", Null(&TO_200))]);

pub const PLAN_OF_INSURANCE: Shape = fields(&[
    may("name", Or(&TO_500, Default::Text(""))),
    may("member", Null(&TO_500)),
    may("group", Null(&TO_500)),
    may(
        "phones",
        Or(
            &List {
                of: &Inner(&PHONE),
                least: 0,
                most: 20,
            },
            Default::List,
        ),
    ),
    may("kind", Null(&TO_20)),
    may("order", Null(&TO_20)),
    may("holder", Null(&TO_500)),
    may("relation", Null(&TO_20)),
    may("start", Null(&TO_20)),
    may("end", Null(&TO_20)),
    may("rxbin", Null(&TO_500)),
    may("rxpcn", Null(&TO_500)),
    may("rxgroup", Null(&TO_500)),
    may("payer", Null(&TO_500)),
    may("website", Null(&TO_1000)),
    may(
        "years",
        Or(
            &List {
                of: &Text,
                least: 0,
                most: 40,
            },
            Default::List,
        ),
    ),
    may(
        "payers",
        Or(
            &List {
                of: &Text,
                least: 0,
                most: 40,
            },
            Default::List,
        ),
    ),
    may(
        "card",
        Or(
            &List {
                of: &Text,
                least: 0,
                most: 20,
            },
            Default::List,
        ),
    ),
    may("appeals", Sent(&Null(&TO_20), Default::Null)),
    may("was", Null(&Text)),
]);

pub const NEW_FOLLOW_UP: Shape = fields(&[
    need("text", Text),
    may("due", Null(&Text)),
    may("in_n", Null(&Whole)),
    may("in_unit", Null(&One(&["days", "weeks", "months"]))),
    may("from", Null(&Text)),
    may("said", Null(&Text)),
    may(
        "about",
        Null(&Dict {
            name: &Any,
            of: &Any,
            most: NO_MOST,
        }),
    ),
    may("show", Null(&Yes)),
    may("show_others", Null(&Yes)),
    may("done", Or(&Yes, Default::Yes(false))),
    may("was", Null(&Text)),
    may(
        "links",
        Null(&List {
            of: &Inner(&DOC_BACK),
            least: 0,
            most: 500,
        }),
    ),
]);

pub const FOLLOW_UP: Shape = fields(&[
    need("text", Text),
    may("due", Null(&Text)),
    may("in_n", Null(&Whole)),
    may("in_unit", Null(&One(&["days", "weeks", "months"]))),
    may("from", Null(&Text)),
    may("said", Null(&Text)),
    may(
        "about",
        Null(&Dict {
            name: &Any,
            of: &Any,
            most: NO_MOST,
        }),
    ),
    may("show", Null(&Yes)),
    may("show_others", Null(&Yes)),
    may("done", Or(&Yes, Default::Yes(false))),
    may("was", Null(&Text)),
]);

pub const DONE: Shape = fields(&[need("done", Yes)]);

pub const NEW_REQUEST: Shape = fields(&[
    need("to", Text),
    may("how", Null(&Text)),
    may("sent", Null(&Text)),
    may("rule", Or(&Text, Default::Text("hipaa"))),
    may("days", Null(&Whole)),
    may("ext_days", Null(&Whole)),
    may("extended", Or(&Yes, Default::Yes(false))),
    may("status", Or(&Text, Default::Text("waiting"))),
    may("received", Null(&Text)),
    may("from", Null(&Text)),
    may("until", Null(&Text)),
    may("kinds", Null(&Text)),
    may("format", Or(&Text, Default::Text("any"))),
    may("name", Null(&Text)),
    may("note", Null(&Text)),
    may("show", Null(&Yes)),
    may("show_others", Null(&Yes)),
    may("was", Null(&Text)),
    may(
        "links",
        Null(&List {
            of: &Inner(&DOC_BACK),
            least: 0,
            most: 500,
        }),
    ),
]);

pub const RECORDS_REQUEST: Shape = fields(&[
    need("to", Text),
    may("how", Null(&Text)),
    may("sent", Null(&Text)),
    may("rule", Or(&Text, Default::Text("hipaa"))),
    may("days", Null(&Whole)),
    may("ext_days", Null(&Whole)),
    may("extended", Or(&Yes, Default::Yes(false))),
    may("status", Or(&Text, Default::Text("waiting"))),
    may("received", Null(&Text)),
    may("from", Null(&Text)),
    may("until", Null(&Text)),
    may("kinds", Null(&Text)),
    may("format", Or(&Text, Default::Text("any"))),
    may("name", Null(&Text)),
    may("note", Null(&Text)),
    may("show", Null(&Yes)),
    may("show_others", Null(&Yes)),
    may("was", Null(&Text)),
]);

pub const LINK: Shape = fields(&[may("import_id", Null(&Whole))]);

pub const DAYS: Shape = fields(&[
    may("file", Null(&Strict(&Whole))),
    may("decide", Null(&Strict(&Whole))),
]);

pub const NEW_APPEAL: Shape = fields(&[
    may("of", Or(&TO_10, Default::Text("claim"))),
    may("rule", Null(&TO_20)),
    may("level", Null(&TO_30)),
    may("status", Or(&TO_20, Default::Text("drafting"))),
    may("care", Null(&TO_20)),
    may("days", Null(&Exact(&DAYS))),
    may("outcome", Null(&TO_20)),
    may("denied", Null(&TO_20)),
    may("filed", Null(&TO_20)),
    may("decided", Null(&TO_20)),
    may("prev", Null(&Strict(&Whole))),
    may("amount", Null(&Either(&[("float", Number), ("str", Text)]))),
    may("ref", Null(&TO_200)),
    may("note", Null(&TO_4000)),
    may("was", Null(&Text)),
    may("claim", Null(&Strict(&Whole))),
    may("bill", Null(&Strict(&Whole))),
    may(
        "links",
        Null(&List {
            of: &Inner(&DOC_BACK),
            least: 0,
            most: 500,
        }),
    ),
    may("again", Null(&Strict(&Whole))),
    may("show", Null(&Strict(&Yes))),
]);

pub const ONLY_NEW_APPEAL: Shape = fields(&[whole(Exact(&NEW_APPEAL))]);

pub const APPEAL: Shape = fields(&[
    may("of", Or(&TO_10, Default::Text("claim"))),
    may("rule", Null(&TO_20)),
    may("level", Null(&TO_30)),
    may("status", Or(&TO_20, Default::Text("drafting"))),
    may("care", Null(&TO_20)),
    may("days", Null(&Exact(&DAYS))),
    may("outcome", Null(&TO_20)),
    may("denied", Null(&TO_20)),
    may("filed", Null(&TO_20)),
    may("decided", Null(&TO_20)),
    may("prev", Null(&Strict(&Whole))),
    may("amount", Null(&Either(&[("float", Number), ("str", Text)]))),
    may("ref", Null(&TO_200)),
    may("note", Null(&TO_4000)),
    may("was", Null(&Text)),
]);

pub const ONLY_APPEAL: Shape = fields(&[whole(Exact(&APPEAL))]);

pub const SHOW: Shape = fields(&[
    need("show", Strict(&Yes)),
    may("show_others", Null(&Strict(&Yes))),
]);

pub const ONLY_SHOW: Shape = fields(&[whole(Exact(&SHOW))]);

pub const LEFT: Shape = fields(&[need("import", AtLeast(0))]);

pub const SEEN: Shape = fields(&[need("import", AtLeast(0))]);

pub const APPT: Shape = fields(&[need("appt_ident", TO_20000)]);

pub const PREP_CHANGE: Shape = fields(&[
    may("appt_ident", Null(&TO_20000)),
    may("done", Null(&Yes)),
    may(
        "visit",
        Sent(
            &Null(&Dict {
                name: &Any,
                of: &Any,
                most: NO_MOST,
            }),
            Default::Null,
        ),
    ),
]);

pub const CARRY: Shape = fields(&[
    need(
        "items",
        List {
            of: &Whole,
            least: 1,
            most: 60,
        },
    ),
    need("to", TO_32),
]);

pub const NEW_ITEM: Shape = fields(&[
    need("kind", TO_20),
    may("text", Or(&TO_20000, Default::Text(""))),
    may(
        "ref",
        Null(&Dict {
            name: &Any,
            of: &Any,
            most: NO_MOST,
        }),
    ),
    may("private", Null(&Yes)),
    may("state", Or(&TO_20, Default::Text("open"))),
    may("answer", Or(&TO_20000, Default::Text(""))),
    may(
        "position",
        Null(&Int {
            from: 0,
            to: 10_000,
        }),
    ),
    may(
        "followup",
        Null(&Int {
            from: 1,
            to: i64::MAX,
        }),
    ),
    may(
        "carried_from",
        Null(&Int {
            from: 1,
            to: i64::MAX,
        }),
    ),
]);

pub const ITEM_CHANGE: Shape = fields(&[
    may("text", Null(&TO_20000)),
    may("state", Null(&TO_20)),
    may("answer", Null(&TO_20000)),
    may("private", Null(&Yes)),
    may(
        "position",
        Null(&Int {
            from: 0,
            to: 10_000,
        }),
    ),
    may("was", Null(&TO_64)),
]);
