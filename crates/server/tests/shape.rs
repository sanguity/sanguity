//! What a request's JSON body, query and path are read as, and the words of each refusal, against 0.4.2's

use std::str;

use actions::done::{Kind, Said};
use actions::{ActionError, Denied};
use pycompat::json::{Object, Value};
use records::{LogicError, Refusal};
use server::fail::Fail;
use server::http::reply::Sent;
use store::error::StoreError;
use store::rows::people::Role;
use vault::error::VaultError;
use vault::password::PasswordError;

/// An answer's body as text
fn text_of(out: &Sent) -> &str {
    match out {
        Sent::Bytes(body) => str::from_utf8(body).unwrap_or("not text"),
        _ => "not bytes",
    }
}

/// A refusal's whole answer, and after how long to ask again
fn answer(fail: Fail) -> (String, Option<String>) {
    let asked = fail.retry.map(|seconds| seconds.to_string());
    let kind = match fail.told() {
        Some(_) => "text/plain; charset=utf-8",
        None => "application/json",
    };
    let reply = fail.reply();
    let header = |name: &str| {
        let value = reply.headers.get(name)?;
        Some(String::from_utf8_lossy(value.as_bytes()).into_owned())
    };
    assert_eq!(header("content-type").as_deref(), Some(kind));
    let retry = header("retry-after");
    assert_eq!(retry, asked);
    (format!("{} {}", reply.status, text_of(&reply.out)), retry)
}

#[test]
fn what_0_4_2_has_words_for_is_said_in_them() {
    let busy = "503 {\"detail\":\"Something else is being saved. Try again in a moment.\"}";
    let five = Some("5".to_owned());
    assert_eq!(
        answer(StoreError::Busy.into()),
        (busy.to_owned(), five.clone())
    );
    let within = ActionError::Store(StoreError::Busy);
    assert_eq!(answer(within.into()), (busy.to_owned(), five));
    let hashing =
        "503 {\"detail\":\"The server is busy checking other sign-ins. Try again in a moment.\"}";
    let two = Some("2".to_owned());
    assert_eq!(
        answer(PasswordError::Busy.into()),
        (hashing.to_owned(), two)
    );
    let full = "507 {\"detail\":\"The server's disk is full, so nothing can be saved. Free some space on it, then \
                try again.\"}";
    assert_eq!(answer(StoreError::Full.into()).0, full);
    let fails = "507 {\"detail\":\"The server couldn't read or write its disk: it may be full, or failing. Nothing was \
                 saved. Free some space on it or check it, then try again.\"}";
    // SQLITE_IOERR, and SQLITE_IOERR_WRITE
    for code in [10, 778] {
        assert_eq!(answer(StoreError::Sql { code }.into()).0, fails);
    }
    for (denied, said) in [
        (
            Denied::SignedOut,
            "401 {\"detail\":\"Not signed in.\",\"code\":\"not_signed_in\"}",
        ),
        (Denied::NoProfile, "404 {\"detail\":\"No such profile.\"}"),
        (
            Denied::NeedsRole(Role::Viewer),
            "403 {\"detail\":\"This needs the viewer role on this profile.\"}",
        ),
        (
            Denied::NeedsRole(Role::Editor),
            "403 {\"detail\":\"This needs the editor role on this profile.\"}",
        ),
        (
            Denied::NeedsRole(Role::Owner),
            "403 {\"detail\":\"This needs the owner role on this profile.\"}",
        ),
        (
            Denied::NotAdmin,
            "403 {\"detail\":\"Only an admin can do that.\"}",
        ),
    ] {
        assert_eq!(answer(ActionError::Denied(denied).into()).0, said);
    }
    let refused = LogicError::Refused(Refusal("Pick one of the tests offered."));
    let said = "400 {\"detail\":\"Pick one of the tests offered.\"}";
    assert_eq!(answer(ActionError::Logic(refused).into()).0, said);
}

#[test]
fn an_error_of_ours_says_nothing_and_tells_the_log_its_type_and_place() {
    let bare = |fail: Fail, kind: &str| {
        let Some(Value::Object(told)) = fail.told() else {
            panic!("{kind}: nothing for the log");
        };
        assert_eq!(told.len(), 2);
        assert_eq!(told.get("type"), Some(&Value::Str(kind.to_owned())));
        let Some(Value::Str(place)) = told.get("place") else {
            panic!("{kind}: no place");
        };
        assert!(place.starts_with("server/tests/shape.rs:"), "{place}");
        assert_eq!(answer(fail).0, "500 Internal Server Error");
    };
    let body = StoreError::Body {
        table: "edits",
        column: "value",
    };
    bare(body.into(), "StoreError::Body");
    bare(StoreError::Damaged.into(), "StoreError::Damaged");
    bare(StoreError::ReadOnly.into(), "StoreError::ReadOnly");
    // SQLITE_ERROR, and one that ends with no 10
    for code in [1, 266 + 1] {
        bare(StoreError::Sql { code }.into(), "StoreError::Sql");
    }
    bare(ActionError::Unreadable.into(), "ActionError::Unreadable");
    bare(
        ActionError::Logic(LogicError::Taken).into(),
        "LogicError::Taken",
    );
    let hash = PasswordError::Failed(VaultError::NoRandom);
    bare(hash.into(), "PasswordError::Failed");
    // by `?` the place is the line that asked
    let asked = || -> Result<(), Fail> { Err(StoreError::Constraint)? };
    bare(asked().unwrap_err(), "StoreError::Constraint");
}

#[test]
fn what_stands_beside_the_words_is_answered_in_0_4_2_s_order() {
    let beside = Object::from([
        ("field".to_owned(), Value::Str("region".to_owned())),
        ("known".to_owned(), Value::Null),
    ]);
    let mut said = Said::new(Kind::Conflict, "Words.");
    said.more = Some(Box::new(Value::Object(beside)));
    let mut fail = Fail::from(ActionError::Said(said));
    fail.code = Some("offsite_field");
    let expected =
        r#"409 {"known":null,"detail":"Words.","code":"offsite_field","field":"region"}"#;
    assert_eq!(answer(fail), (expected.to_owned(), None));
    let plain = Fail::said(404, "No such import.");
    assert!(plain.told().is_none());
    assert_eq!(answer(plain).0, r#"404 {"detail":"No such import."}"#);
}
