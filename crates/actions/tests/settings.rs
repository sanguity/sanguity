//! A person's, a profile's and the install's settings, and a person's details, against the server's registry and
//! checks and on what 0.4.2 recorded

mod common;

use std::collections::BTreeMap;
use std::path::Path;
use std::sync::Arc;

use actions::person;
use actions::settings::{self, Given, InForce, Was, Whose};
use actions::{ActionError, By, Call, Denied, Desk, Heard, Kind};
use pycompat::date::DateTime;
use pycompat::json::{Int, Object, Options, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use store::error::StoreError;
use store::raw::{self, Cell, Change};
use store::rows::entries::doc_catalog;
use store::rows::install::settings as rows_of;
use store::rows::people::{Role, memberships, profiles, users};
use store::rows::records::{events, imports, results, series};
use store::rows::{ProfileId, UserId};
use store::sealed::Kept;
use store::tx::Read;

use common::Made;
use common::acts::settings::area;
use common::desk::{listening, open, parts, scratch, server};
use common::helper::Listening;
use common::replay::replay;
use common::rows::{lines, member, profile, read, user, write};

const REGISTRY: &str = include_str!("data/settings_registry.tsv");
const CHECKS: &str = include_str!("data/settings_checks.tsv");
const DEFINED: &str = include_str!("../../records/tests/data/records_settings.tsv");
const STORED: &str = include_str!("data/settings_stored.tsv");

fn json(said: &str) -> Made<Value> {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    let read = pycompat::json::read(said, &options).map_err(|e| format!("{said}: {e:?}"))?;
    Ok(read.value)
}

fn written(value: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    pycompat::json::write(value, style)
}

fn object(said: &str) -> Made<Object> {
    match json(said)? {
        Value::Object(map) => Ok(map),
        _ => Err("an object".into()),
    }
}

fn open_session(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

struct When {
    zone: Zone,
    now: DateTime,
}

fn when() -> Made<When> {
    Ok(When {
        zone: Zone::utc(),
        now: DateTime::parse("2026-11-15T12:00:00+00:00").ok_or("a time")?,
    })
}

impl When {
    fn by(&self, user: UserId) -> Call<'_> {
        Call {
            by: By::Person {
                user,
                name: "robin",
                session: None,
                ip: Some("192.0.2.7"),
            },
            still: &open_session,
            now: self.now,
            zone: &self.zone,
        }
    }
}

struct Made4 {
    desk: Desk,
    when: When,
    p: ProfileId,
    owner: UserId,
    editor: UserId,
    viewer: UserId,
    admin: UserId,
    none: UserId,
}

fn made(desk: Desk) -> Made<Made4> {
    let owner = user(&desk, "robin", false)?;
    let editor = user(&desk, "sam", false)?;
    let viewer = user(&desk, "kim", false)?;
    let admin = user(&desk, "alex", true)?;
    let none = user(&desk, "jo", false)?;
    let p = profile(&desk, "Made Up")?;
    member(&desk, p, owner, Role::Owner)?;
    member(&desk, p, editor, Role::Editor)?;
    member(&desk, p, viewer, Role::Viewer)?;
    Ok(Made4 {
        when: when()?,
        desk,
        p,
        owner,
        editor,
        viewer,
        admin,
        none,
    })
}

fn words<T: std::fmt::Debug>(done: Result<T, ActionError>) -> Made<(Kind, String)> {
    match done {
        Err(ActionError::Said(said)) => Ok((said.kind, said.words.into_owned())),
        other => Err(format!("{other:?}").into()),
    }
}

impl Made4 {
    fn set(&self, by: UserId, whose: Whose, key: &str, value: &str) -> Made<()> {
        let value = json(value)?;
        let call = self.when.by(by);
        settings::set(&self.desk, &call, whose, key, &value, Was::default())?;
        Ok(())
    }

    fn of(&self, key: &str, by: UserId) -> Made<Option<Value>> {
        let merged = settings::merged(&self.desk, &self.when.by(by), self.p)?;
        let mut parts = key.split('.');
        let mut at = merged.values.get(parts.next().ok_or("a key")?).cloned();
        for part in parts {
            at = match at {
                Some(Value::Object(map)) => map.get(part).cloned(),
                _ => None,
            };
        }
        Ok(at)
    }

    /// The rows of one owner, by key: what each holds, opened
    fn held(&self, whose: Whose) -> Made<BTreeMap<String, String>> {
        read(&self.desk, |r| {
            let rows = match whose {
                Whose::Install => rows_of::of_install(r)?,
                Whose::Profile(p) => rows_of::of_profile(r, p)?,
                Whose::Person(user) => rows_of::of_user(r, user)?,
            };
            let mut out = BTreeMap::new();
            for row in rows.into_iter().flatten() {
                let value = match &row.sealed {
                    Some(sealed) => format!(
                        "sealed {}",
                        r.open(sealed).map_err(|_| StoreError::Constraint)?
                    ),
                    None => row.value.clone().unwrap_or_default(),
                };
                out.insert(row.key, value);
            }
            Ok(out)
        })
    }

    /// Puts a row as it is given, whatever a check would say of it
    fn put_raw(&self, whose: Whose, key: &str, value: &str, sealed: bool) -> Made<()> {
        let value = match sealed {
            true => rows_of::Value::Sealed(value),
            false => rows_of::Value::Plain(value),
        };
        let set = rows_of::Set {
            key,
            value,
            changed: 0,
            changed_by: None,
        };
        write(&self.desk, |w| match whose {
            Whose::Install => rows_of::set_install(w, &set),
            Whose::Profile(p) => rows_of::set_profile(w, p, &set),
            Whose::Person(user) => rows_of::set_user(w, user, &set),
        })
    }

    fn detail(&self, p: Option<ProfileId>) -> Made<Vec<(String, String)>> {
        let lines = lines(&self.desk, p)?;
        Ok(lines
            .iter()
            .map(|line| {
                let detail = written(&Value::Object(line.detail.clone()));
                (line.action.as_str().to_owned(), detail)
            })
            .collect())
    }
}

// ------------------------------------------------------------ the registry and the checks

#[test]
fn every_setting_is_known() -> Made<()> {
    let keys = |table: &'static str| {
        let lines = table.lines().map(|line| line.split('\t').collect());
        lines.collect::<Vec<Vec<&str>>>()
    };
    let registry: Vec<Vec<&str>> = keys(REGISTRY)
        .into_iter()
        .filter(|l| l.first() == Some(&"setting"))
        .collect();
    let mut ours: Vec<&str> = registry.iter().filter_map(|l| l.get(1).copied()).collect();
    let mut defined: Vec<&str> = keys(DEFINED)
        .iter()
        .filter_map(|l| l.first().copied())
        .collect();
    assert_eq!(ours.len(), 87);
    ours.sort_unstable();
    defined.sort_unstable();
    assert_eq!(ours, defined);

    let m = made(server("settings-known")?)?;
    let defaults: BTreeMap<&str, &str> = keys(DEFINED)
        .iter()
        .filter_map(|l| Some((*l.first()?, *l.get(3)?)))
        .collect();
    for line in &registry {
        let (&key, &scope) = (line.get(1).ok_or("a key")?, line.get(3).ok_or("a scope")?);
        let by_profile = line.get(5) == Some(&"1");
        let own_page = line.get(8) != Some(&"null");
        let value = json(defaults.get(key).ok_or("a default")?)?;
        for (who, may_profile, may_install) in [
            (m.none, false, false),
            (m.viewer, false, false),
            (m.editor, true, false),
            (m.admin, false, true),
        ] {
            let call = m.when.by(who);
            let done = settings::set(
                &m.desk,
                &call,
                Whose::Profile(m.p),
                key,
                &value,
                Was::default(),
            );
            let member = who == m.viewer || who == m.editor;
            let came = match done {
                Ok(_) => "saved".to_owned(),
                Err(ActionError::Denied(Denied::NoProfile)) => "no profile".to_owned(),
                Err(ActionError::Said(said)) => said.words.into_owned(),
                Err(other) => format!("{other:?}"),
            };
            let expected = match () {
                // a profile's role is asked before anything is said of a key
                () if !member => "no profile".to_owned(),
                () if by_profile => "That setting is saved from its own page.".to_owned(),
                () if scope == "profile" && !may_profile => {
                    "Only the profile's owners and editors can change this.".to_owned()
                }
                () if scope == "install" && !may_install => {
                    "Only an admin can change this.".to_owned()
                }
                () if own_page => format!(
                    "“{}” is changed under Settings → Install → Backups → Off-site copies, not here.",
                    json(line.get(7).ok_or("a label")?).map(|v| pycompat::json::py_str(&v))?
                ),
                () => "saved".to_owned(),
            };
            // an admin who is on no profile is none's equal on a profile's route
            let expected = match who == m.admin {
                true => "no profile".to_owned(),
                false => expected,
            };
            assert_eq!(came, expected, "{key} for {who:?}");
        }
    }
    // the install's own are an admin's through the install's door
    let call = m.when.by(m.admin);
    let value = json("9")?;
    let done = settings::set(
        &m.desk,
        &call,
        Whose::Install,
        "sync.staleDays",
        &value,
        Was::default(),
    )?;
    assert!(done.changed);
    for who in [m.owner, m.viewer, m.none] {
        let call = m.when.by(who);
        let done = settings::set(
            &m.desk,
            &call,
            Whose::Install,
            "sync.staleDays",
            &value,
            Was::default(),
        );
        assert!(
            matches!(done, Err(ActionError::Denied(Denied::NotAdmin))),
            "{done:?}"
        );
    }
    let unknown = settings::set(
        &m.desk,
        &m.when.by(m.owner),
        Whose::Profile(m.p),
        "no.such",
        &value,
        Was::default(),
    );
    assert_eq!(
        words(unknown)?,
        (Kind::Gone, "There's no setting called no.such.".to_owned())
    );
    Ok(())
}

#[test]
fn checks_match_python() -> Made<()> {
    let m = made(server("settings-checks")?)?;
    let call = m.when.by(m.owner);
    let ctx = m.desk.ctx(&call);
    let given = Given::default();
    let mut wrong = Vec::new();
    let mut asked = 0;
    for line in CHECKS.lines() {
        let mut fields = line.split('\t');
        let (Some(key), Some(sent), Some(how), Some(said)) =
            (fields.next(), fields.next(), fields.next(), fields.next())
        else {
            return Err(format!("{line}: four fields").into());
        };
        asked += 1;
        let came = settings::check(key, &json(sent)?, &ctx, &given);
        let same = match (how, came) {
            ("ok", Ok(value)) => written(&value) == written(&json(said)?),
            ("no", Err(refused)) => {
                refused.kind == Kind::Wrong && Value::Str(refused.words.into_owned()) == json(said)?
            }
            ("raises", Err(refused)) => refused.kind == Kind::Wrong,
            _ => false,
        };
        if !same {
            let came = settings::check(key, &json(sent)?, &ctx, &given);
            let came = match came {
                Ok(value) => written(&value),
                Err(refused) => refused.words.into_owned(),
            };
            wrong.push(format!("{key} {sent}: {how} {said}, here {came}"));
        }
    }
    assert!(asked > 2000);
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
    Ok(())
}

// ------------------------------------------------------------ as recorded

#[test]
fn settings_as_recorded() -> Made<()> {
    let folder =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/recorded/acts/settings");
    let ran = replay(&area(), &folder, Edition::Server, "settings-recorded")?;
    assert!(ran.asked > 250, "{ran:?}");
    Ok(())
}

// ------------------------------------------------------------ changes

#[test]
fn null_clears() -> Made<()> {
    let m = made(server("settings-null")?)?;
    let call = m.when.by(m.editor);
    let sent =
        object(r#"{"meds":{"refillLead":14},"overview":{"keyLabs":["ALT"]},"theme":"dark"}"#)?;
    let done = settings::change(&m.desk, &call, Whose::Profile(m.p), &sent)?;
    assert_eq!(
        written(&Value::Object(done.value)),
        r#"{"overview.keyLabs":["ALT"],"theme":"dark","meds.refillLead":14}"#
    );
    assert_eq!(
        m.held(Whose::Profile(m.p))?.get("overview.keyLabs"),
        Some(&r#"sealed ["ALT"]"#.to_owned())
    );
    let sent = object(r#"{"meds":{"refillLead":null},"theme":null,"tone":null}"#)?;
    let done = settings::change(&m.desk, &call, Whose::Profile(m.p), &sent)?;
    assert_eq!(
        written(&Value::Object(done.value)),
        r#"{"theme":null,"meds.refillLead":null}"#
    );
    assert!(!m.held(Whose::Profile(m.p))?.contains_key("meds.refillLead"));
    assert!(m.held(Whose::Person(m.editor))?.is_empty());
    assert_eq!(m.of("meds.refillLead", m.editor)?, Some(json("7")?));
    Ok(())
}

#[test]
fn nothing_of_a_refused_change_is_kept() -> Made<()> {
    let m = made(server("settings-refused")?)?;
    let call = m.when.by(m.editor);
    let sent = object(r#"{"meds":{"refillLead":14},"theme":"dark","tabs":{"order":["x"]}}"#)?;
    let done = settings::change(&m.desk, &call, Whose::Profile(m.p), &sent);
    assert_eq!(
        words(done)?,
        (Kind::Wrong, "There's no tab called “x”.".to_owned())
    );
    assert!(m.held(Whose::Profile(m.p))?.is_empty());
    assert!(m.held(Whose::Person(m.editor))?.is_empty());
    assert!(m.detail(Some(m.p))?.is_empty() && m.detail(None)?.is_empty());
    // one the person may not change refuses the rest too
    let sent = object(r#"{"theme":"dark","sync":{"staleDays":4}}"#)?;
    let done = settings::change(&m.desk, &call, Whose::Profile(m.p), &sent);
    assert_eq!(words(done)?.0, Kind::Forbidden);
    assert!(m.held(Whose::Person(m.editor))?.is_empty());
    Ok(())
}

#[test]
fn a_change_is_made_only_over_the_value_the_page_read() -> Made<()> {
    let m = made(server("settings-was")?)?;
    m.set(m.editor, Whose::Profile(m.p), "meds.refillLead", "14")?;
    let call = m.when.by(m.editor);
    let (seven, nine, ten) = (json("7")?, json("9")?, json("10")?);
    let was = Was {
        was: Some(&seven),
        was_before: None,
    };
    let whose = Whose::Profile(m.p);
    let done = settings::set(&m.desk, &call, whose, "meds.refillLead", &nine, was);
    assert_eq!(words(done)?.0, Kind::Conflict);
    let fourteen = json("14.0")?;
    let was = Was {
        was: Some(&seven),
        was_before: Some(&fourteen),
    };
    settings::set(&m.desk, &call, whose, "meds.refillLead", &ten, was)?;
    assert_eq!(m.of("meds.refillLead", m.editor)?, Some(ten));
    Ok(())
}

#[test]
fn a_sealed_setting_stays_sealed() -> Made<()> {
    let m = made(server("settings-sealed")?)?;
    m.put_raw(
        Whose::Profile(m.p),
        "labNicknames",
        r#"{"ALT":"Liver"}"#,
        true,
    )?;
    let call = m.when.by(m.editor);
    let to = json(r#""Iron""#)?;
    settings::rename(&m.desk, &call, m.p, "labNicknames", "Ferritin", &to)?;
    assert_eq!(
        m.held(Whose::Profile(m.p))?.get("labNicknames"),
        Some(&r#"sealed {"ALT":"Liver","Ferritin":"Iron"}"#.to_owned())
    );
    // every private one is sealed, and no other
    let sent =
        object(r#"{"summary":{"ticked":["bmi"]},"tabs":{"order":[]},"dates":{"format":"dmy"}}"#)?;
    settings::change(&m.desk, &call, Whose::Profile(m.p), &sent)?;
    let held = m.held(Whose::Profile(m.p))?;
    assert!(
        held.get("summary.ticked")
            .is_some_and(|v| v.starts_with("sealed "))
    );
    assert!(held.get("tabs").is_some_and(|v| v.starts_with('{')));
    assert_eq!(
        m.held(Whose::Person(m.editor))?.get("dates.format"),
        Some(&r#""dmy""#.to_owned())
    );
    let logged = m.detail(Some(m.p))?;
    assert!(
        logged
            .iter()
            .all(|(_, detail)| !detail.contains("Ferritin"))
    );
    Ok(())
}

#[test]
fn another_person_s_setting_is_never_named() -> Made<()> {
    let m = made(server("settings-another")?)?;
    m.set(m.owner, Whose::Person(m.owner), "theme", r#""dark""#)?;
    let call = m.when.by(m.editor);
    let light = json(r#""light""#)?;
    let theirs = Whose::Person(m.owner);
    let done = settings::set(&m.desk, &call, theirs, "theme", &light, Was::default());
    assert!(
        matches!(done, Err(ActionError::Denied(Denied::NoProfile))),
        "{done:?}"
    );
    let done = settings::reset(&m.desk, &call, theirs, &["theme"]);
    assert!(done.is_err());
    let done = settings::reset_section(&m.desk, &call, theirs, "appearance");
    assert!(done.is_err());
    assert_eq!(
        settings::own(&m.desk, &call)?.values.get("theme"),
        Some(&json(r#""system""#)?)
    );
    assert_eq!(m.of("theme", m.editor)?, Some(json(r#""system""#)?));
    // the person's own reset leaves the other's, and logs their own alone
    m.set(m.editor, Whose::Person(m.editor), "tone", r#""cool""#)?;
    let done = settings::reset_section(&m.desk, &call, Whose::Person(m.editor), "appearance")?;
    assert_eq!(done.value.reset, ["tone"]);
    assert_eq!(m.held(theirs)?.len(), 1);
    let logged = m.detail(None)?;
    assert_eq!(
        logged.first(),
        Some(&(
            "settings.user".to_owned(),
            r#"{"section":"appearance","label":"Appearance","settings":["tone"],"reset":true}"#
                .to_owned()
        ))
    );
    Ok(())
}

#[test]
fn a_person_s_first_value_is_saved_once_and_not_logged() -> Made<()> {
    let m = made(server("settings-unset")?)?;
    let call = m.when.by(m.none);
    let zone = json(r#""Europe/Paris""#)?;
    assert!(settings::set_if_unset(&m.desk, &call, "dates.timeZone", &zone)?.value);
    let other = json(r#""America/Chicago""#)?;
    assert!(!settings::set_if_unset(&m.desk, &call, "dates.timeZone", &other)?.value);
    let own = settings::own(&m.desk, &call)?;
    assert_eq!(own.values.get("dates.timeZone"), Some(&zone));
    assert!(m.detail(None)?.is_empty());
    let bad = json(r#""nowhere at all""#)?;
    assert!(settings::set_if_unset(&m.desk, &call, "dates.timeZone", &bad).is_err());
    let done = settings::set_if_unset(&m.desk, &call, "meds.refillLead", &json("5")?);
    assert_eq!(
        words(done)?,
        (Kind::Gone, "That setting belongs to a profile.".to_owned())
    );
    Ok(())
}

#[test]
fn an_install_setting_is_saved_logged_and_reset() -> Made<()> {
    let m = made(server("settings-install")?)?;
    let call = m.when.by(m.admin);
    let sent = object(r#"{"sync":{"staleDays":9}}"#)?;
    assert!(settings::change(&m.desk, &call, Whose::Install, &sent)?.changed);
    assert!(!settings::change(&m.desk, &call, Whose::Install, &sent)?.changed);
    assert_eq!(
        m.held(Whose::Install)?.get("sync.staleDays"),
        Some(&"9".to_owned())
    );
    let done = settings::reset_section(&m.desk, &call, Whose::Install, "sync")?;
    assert_eq!(done.value.reset, ["sync.staleDays"]);
    let logged: Vec<String> = m.detail(None)?.into_iter().map(|(_, d)| d).collect();
    assert_eq!(
        logged,
        [
            r#"{"section":"sync","label":"Sync defaults","settings":["sync.staleDays"],"reset":true,"changes":[{"setting":"sync.staleDays","label":"Warn when a connection hasn't synced for (days)","from":9,"to":3}]}"#,
            r#"{"setting":"sync.staleDays","label":"Warn when a connection hasn't synced for (days)","from":3,"to":9}"#,
        ]
    );
    let sent = object(r#"{"offsite":{"kind":"s3"}}"#)?;
    let done = settings::change(&m.desk, &call, Whose::Install, &sent);
    assert_eq!(words(done)?.0, Kind::Forbidden);
    // a member reads the sync defaults of the install's, and nothing else of them
    assert!(m.of("sync.staleDays", m.viewer)?.is_some());
    assert_eq!(m.of("host.publicOrigins", m.viewer)?, None);
    // an admin on no profile has no profile's page to read them from
    assert!(m.of("host.publicOrigins", m.admin).is_err());
    member(&m.desk, m.p, m.admin, Role::Viewer)?;
    assert_eq!(m.of("host.publicOrigins", m.admin)?, Some(json("[]")?));
    // what only the editors read
    assert_eq!(m.of("costs.paymentChoices", m.viewer)?, None);
    assert_eq!(m.of("costs.paymentChoices", m.editor)?, Some(json("{}")?));
    Ok(())
}

#[test]
fn what_cannot_be_read_is_neither_written_over_nor_given_as_the_default() -> Made<()> {
    let m = made(server("settings-unread")?)?;
    let whose = Whose::Profile(m.p);
    m.put_raw(whose, "labNicknames", "{broken", true)?;
    let call = m.when.by(m.editor);
    let merged = settings::merged(&m.desk, &call, m.p)?;
    assert_eq!(merged.unread, ["labNicknames"]);
    assert_eq!(merged.values.get("labNicknames"), None);
    let empty = json("{}")?;
    let done = settings::set(
        &m.desk,
        &call,
        whose,
        "labNicknames",
        &empty,
        Was::default(),
    );
    assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
    let done = settings::change(&m.desk, &call, whose, &object(r#"{"labNicknames":{}}"#)?);
    assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
    let done = settings::rename(&m.desk, &call, m.p, "labNicknames", "ALT", &json(r#""A""#)?);
    assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
    let done = m.desk.store().write(
        |_| Ok::<_, ActionError>(()),
        |w| settings::put_in(&m.desk, w, whose, "labNicknames", &empty, &call),
    );
    assert!(
        matches!(done, Err(ActionError::Unreadable)),
        "{:?}",
        done.err()
    );
    assert_eq!(
        m.held(whose)?.get("labNicknames"),
        Some(&"sealed {broken".to_owned())
    );
    // another of the same profile's is changed all the same, and a reset is the way out
    m.set(m.editor, whose, "meds.refillLead", "9")?;
    let done = settings::reset(&m.desk, &call, whose, &["labNicknames"])?;
    assert_eq!(done.value, ["labNicknames"]);
    assert!(settings::merged(&m.desk, &call, m.p)?.unread.is_empty());
    // a person's details are refused too, and so is the page that shows them
    m.put_raw(whose, "person.birthDate", "{broken", true)?;
    let done = person::change(&m.desk, &call, m.p, &object(r#"{"sex":"female"}"#)?);
    assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
    let done = person::view(&m.desk, &call, m.p, Value::Null);
    assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
    Ok(())
}

#[test]
fn a_stored_layout_and_stored_rules_are_checked_again_when_read() -> Made<()> {
    let m = made(server("settings-reread")?)?;
    let whose = Whose::Profile(m.p);
    m.put_raw(whose, "tabs", r#"{"order":["heatmap"],"hidden":[]}"#, false)?;
    m.put_raw(
        whose,
        "visitWorkouts",
        r#"[{"match":"(a+)+","regex":true},{"match":"walk","minutes":20}]"#,
        true,
    )?;
    let tabs = m.of("tabs.order", m.viewer)?.map(|v| written(&v));
    assert_eq!(
        tabs.as_deref(),
        Some(r#"["labs","overview","health","medications","timeline","documents","costs"]"#)
    );
    let rules = m.of("visitWorkouts", m.viewer)?.map(|v| written(&v));
    assert_eq!(
        rules.as_deref(),
        Some(r#"[{"match":"walk","regex":false,"name":"walk","minutes":20}]"#)
    );
    Ok(())
}

#[test]
fn the_environment_s_values_are_what_it_is_given() -> Made<()> {
    let m = made(server("settings-given")?)?;
    member(&m.desk, m.p, m.admin, Role::Viewer)?;
    let address = r#"["https://health.example.com"]"#;
    m.put_raw(Whose::Install, "host.publicOrigins", address, false)?;
    assert_eq!(m.of("host.publicOrigins", m.admin)?, Some(json(address)?));
    assert_eq!(m.of("activity.days", m.admin)?, Some(json("365")?));
    assert_eq!(m.of("sync.attachMaxMB", m.admin)?, Some(json("20")?));
    m.desk.set_given(Given {
        attach_ceiling_mb: 10,
        saved_ignored: true,
        activity_days: Some(90),
    });
    assert_eq!(m.of("host.publicOrigins", m.admin)?, Some(json("[]")?));
    assert_eq!(m.of("activity.days", m.admin)?, Some(json("90")?));
    assert_eq!(m.of("sync.attachMaxMB", m.admin)?, Some(json("10")?));
    let call = m.when.by(m.admin);
    let sent = object(r#"{"sync":{"attachMaxMB":11}}"#)?;
    let done = settings::change(&m.desk, &call, Whose::Install, &sent);
    assert_eq!(
        words(done)?,
        (
            Kind::Wrong,
            "The largest attachment must be a whole number from 1 to 10.".to_owned()
        )
    );
    // the lines older than the days in force go as the next is written
    write(&m.desk, |w| {
        store::activity::log(
            w,
            &store::activity::Entry {
                at: 1_794_744_000 - 100 * 86_400,
                profile: None,
                action: &store::activity::Action::SettingsUser,
                actor: store::activity::Actor::System(store::activity::System::StartUp),
                detail: None,
                ip: None,
                session: None,
                item: None,
                keep_days: None,
                demo: false,
            },
        )?;
        Ok::<_, StoreError>(())
    })?;
    assert_eq!(m.detail(None)?.len(), 1);
    m.set(m.admin, Whose::Person(m.admin), "tone", r#""cool""#)?;
    assert_eq!(m.detail(None)?.len(), 1);
    Ok(())
}

#[test]
fn a_phone_s_one_person_changes_and_reads_everything() -> Made<()> {
    let m = made(open("settings-phone", Edition::Phone, false)?)?;
    m.set(m.none, Whose::Profile(m.p), "meds.refillLead", "9")?;
    m.put_raw(Whose::Person(m.none), "units", r#""lb""#, false)?;
    let merged = settings::merged(&m.desk, &m.when.by(m.none), m.p)?;
    assert_eq!(merged.unread, ["units"]);
    assert_eq!(m.of("meds.refillLead", m.none)?, Some(json("9")?));
    Ok(())
}

// ------------------------------------------------------------ a person's details

#[test]
fn a_person_s_details_ranges_and_targets_are_kept_as_0_4_2_keeps_them() -> Made<()> {
    let m = made(server("settings-person")?)?;
    let call = m.when.by(m.editor);
    let sent = object(
        r#"{"birthDate":"1980-04-30","sex":"female","maxHr":180.0,"bloodType":null,
            "targets":{"glucose":{"high":7,"unit":"mmol/L"}}}"#,
    )?;
    person::change(&m.desk, &call, m.p, &sent)?;
    let held = m.held(Whose::Profile(m.p))?;
    assert_eq!(
        held.get("person.targets"),
        Some(
            &r#"sealed {"glucose":{"low":null,"high":126.11,"unit":"mmol/L","by":"","on":""}}"#
                .to_owned()
        )
    );
    assert_eq!(held.get("person.maxHr"), Some(&"sealed 180".to_owned()));
    assert_eq!(held.len(), 4);
    let logged = m.detail(Some(m.p))?;
    assert_eq!(logged.len(), 4);
    assert!(
        logged
            .iter()
            .all(|(_, d)| !d.contains("1980") && !d.contains("126"))
    );
    let ranges =
        object(r#"{"ranges":{"overrides":[{"lab":"ALT","unit":"U/L","low":5,"high":40}]}}"#)?;
    settings::change(&m.desk, &call, Whose::Profile(m.p), &ranges)?;
    // one measure at a time, the others kept; null clears it
    let sent = object(r#"{"targets":{"steps":{"low":8000}}}"#)?;
    person::change(&m.desk, &call, m.p, &sent)?;
    let sent = object(r#"{"targets":{"glucose":null}}"#)?;
    person::change(&m.desk, &call, m.p, &sent)?;
    assert_eq!(
        m.held(Whose::Profile(m.p))?.get("person.targets"),
        Some(&r#"sealed {"steps":{"low":8000,"high":null,"by":"","on":""}}"#.to_owned())
    );
    let page = person::view(&m.desk, &call, m.p, Value::Null)?;
    let keys: Vec<&str> = page.keys().map(|k| k.as_str()).collect();
    assert_eq!(
        keys,
        [
            "birthDate",
            "sex",
            "heights",
            "maxHr",
            "dueDate",
            "targets",
            "bloodType",
            "contacts",
            "recorded",
            "sexes",
            "can_change",
            "measures",
            "bloodTypes",
            "bloodLab",
            "mostContacts"
        ]
    );
    assert_eq!(page.get("can_change"), Some(&Value::Bool(true)));
    assert_eq!(page.get("maxHr"), Some(&Value::Int(Int::Small(180))));
    // a height before the birth date refuses, and nothing is kept
    let height = object(r#"{"date":"1970-01-01","cm":100}"#)?;
    let done = person::add_height(&m.desk, &call, m.p, &height);
    assert_eq!(words(done)?.0, Kind::Wrong);
    assert!(!m.held(Whose::Profile(m.p))?.contains_key("person.heights"));
    // who only reads may not change, and is told so
    let done = person::change(&m.desk, &m.when.by(m.viewer), m.p, &sent);
    assert!(
        matches!(
            done,
            Err(ActionError::Denied(Denied::NeedsRole(Role::Editor)))
        ),
        "{done:?}"
    );
    let page = person::view(&m.desk, &m.when.by(m.viewer), m.p, Value::Null)?;
    assert_eq!(page.get("can_change"), Some(&Value::Bool(false)));
    let done = person::view(&m.desk, &m.when.by(m.none), m.p, Value::Null);
    assert!(
        matches!(done, Err(ActionError::Denied(Denied::NoProfile))),
        "{done:?}"
    );
    Ok(())
}

#[test]
fn a_demo_logs_nothing() -> Made<()> {
    let mut parts = parts("settings-demo", Edition::Server)?;
    parts.demo = true;
    let m = made(Desk::new(parts))?;
    m.set(m.editor, Whose::Profile(m.p), "theme", r#""dark""#)?;
    assert!(m.detail(Some(m.p))?.is_empty() && m.detail(None)?.is_empty());
    Ok(())
}

// ------------------------------------------------------------ what follows a saved change

#[test]
fn what_is_saved_is_told_once_and_what_is_refused_is_not() -> Made<()> {
    let ears = Arc::new(Listening::default());
    let m = made(listening(
        "settings-told",
        Edition::Server,
        false,
        ears.clone(),
    )?)?;
    let heard = || {
        let heard = ears.0.lock().map(|mut h| std::mem::take(&mut *h));
        heard.map_err(|_| "what was heard")
    };
    m.set(m.editor, Whose::Profile(m.p), "meds.refillLead", "9")?;
    assert_eq!(heard()?, [Heard::SettingsChanged(Whose::Profile(m.p))]);
    m.set(m.editor, Whose::Profile(m.p), "tone", r#""cool""#)?;
    assert_eq!(heard()?, [Heard::SettingsChanged(Whose::Person(m.editor))]);
    let call = m.when.by(m.editor);
    let whose = Whose::Profile(m.p);
    settings::reset(&m.desk, &call, whose, &["meds.refillLead"])?;
    assert_eq!(heard()?, [Heard::SettingsChanged(whose)]);
    settings::reset(&m.desk, &call, whose, &["meds.refillLead"])?;
    let sent = object(r#"{"meds":{"refillLead":14},"tabs":{"order":["x"]}}"#)?;
    assert!(settings::change(&m.desk, &call, whose, &sent).is_err());
    assert!(heard()?.is_empty());
    Ok(())
}

/// A series of one lab, with one result on `day`, and the revision raised as an import raises it
fn measured(d: &Desk, p: ProfileId, name: &str, unit: &str, day: &str, value: &str) -> Made<()> {
    let body = format!(r#"{{"name":"{name}","unit":"{unit}","key":"made:{name}","txt":[]}}"#);
    let body = Kept(json(&body)?);
    let point = format!(r#"["{day}",{value},null,null,null,"{value}",null]"#);
    let point = Kept(json(&point)?);
    write(d, |w| {
        let new = imports::New {
            id: None,
            at: 5,
            origin: "upload",
            format: "sanguity-data",
            meta: None,
            synced: None,
            connection_id: None,
            note: None,
            name: None,
            created_by: None,
        };
        let import = imports::insert(w, p, &new)?;
        let new = series::New {
            id: None,
            import_id: import,
            body: &body,
            key_hash: None,
        };
        let of_series = series::insert(w, p, &new)?;
        let new = results::New {
            id: None,
            import_id: import,
            series_id: of_series,
            body: &point,
        };
        results::insert(w, p, &new)?;
        w.bump(p)?;
        Ok(())
    })
}

#[test]
fn what_is_kept_of_the_records_is_dropped_with_the_settings_they_are_made_of() -> Made<()> {
    let m = made(server("settings-kept")?)?;
    let other = profile(&m.desk, "Other Made Up")?;
    member(&m.desk, other, m.editor, Role::Owner)?;
    for p in [m.p, other] {
        measured(&m.desk, p, "ALT", "U/L", "2026-01-02", "30")?;
    }
    let call = m.when.by(m.editor);
    let kept = |p: ProfileId| -> Made<_> { Ok(m.desk.records(&call, p)?.ok_or("records")?) };
    let (mine, theirs) = (kept(m.p)?, kept(other)?);
    // one saved through the person's own page is no profile's
    m.set(m.editor, Whose::Person(m.editor), "tone", r#""cool""#)?;
    assert!(Arc::ptr_eq(&mine, &kept(m.p)?));
    m.set(m.editor, Whose::Profile(m.p), "meds.refillLead", "9")?;
    let again = kept(m.p)?;
    assert!(!Arc::ptr_eq(&mine, &again));
    assert!(Arc::ptr_eq(&theirs, &kept(other)?));
    let zone = r#""Europe/Paris""#;
    m.set(m.editor, Whose::Profile(m.p), "dates.timeZone", zone)?;
    assert!(!Arc::ptr_eq(&again, &kept(m.p)?));
    assert!(!Arc::ptr_eq(&theirs, &kept(other)?));
    Ok(())
}

#[test]
fn a_document_s_marks_move_the_records_revision() -> Made<()> {
    let m = made(server("settings-marks")?)?;
    let rev = || -> Made<Option<i64>> { read(&m.desk, |r| profiles::records_rev(r, m.p)) };
    assert_eq!(rev()?, Some(3));
    m.set(m.editor, Whose::Profile(m.p), "meds.refillLead", "9")?;
    assert_eq!(rev()?, Some(3));
    m.set(m.editor, Whose::Profile(m.p), "keyDocs", "{}")?;
    assert_eq!(rev()?, Some(4));
    // a mark itself is the catalogue's, where it moves as it is saved: its row and the setting emptied move it too
    let call = m.when.by(m.editor);
    let marks = json(r#"{"k1":{"kind":"poa","kept":"at home"}}"#)?;
    let whose = Whose::Profile(m.p);
    let done = settings::set(&m.desk, &call, whose, "keyDocs", &marks, Was::default())?;
    assert_eq!(written(&Value::Object(done.value)), r#"{"keyDocs":{}}"#);
    assert_eq!(m.held(whose)?.get("keyDocs"), Some(&"sealed {}".to_owned()));
    assert_eq!(rev()?, Some(7));
    Ok(())
}

/// What the documents' catalogue holds: each row's key and body, in the order they were made
fn catalogue(m: &Made4) -> Made<Vec<(String, String)>> {
    read(&m.desk, |r| {
        let mut out = Vec::new();
        for row in doc_catalog::of_profile(r, m.p)? {
            let row = row?;
            let key = r.open(&row.key).map_err(|_| StoreError::Constraint)?;
            let Kept(body) = r.open(&row.body).map_err(|_| StoreError::Constraint)?;
            out.push((row.id, key, written(&body)));
        }
        out.sort();
        Ok(out.into_iter().map(|(_, key, body)| (key, body)).collect())
    })
}

#[test]
fn marks_are_the_catalogue_s_by_every_way_a_setting_is_saved() -> Made<()> {
    let m = made(server("settings-marks-ways")?)?;
    let (call, whose) = (m.when.by(m.editor), Whose::Profile(m.p));
    let row = |key: &str, more: &str| {
        let body = format!(r#"{{"kind":"key",{more},"filed":true}}"#);
        (key.to_owned(), body)
    };
    m.set(
        m.editor,
        whose,
        "keyDocs",
        r#"{"made:1":{"kind":"poa","kept":"  In  the drawer "}}"#,
    )?;
    let sent = object(r#"{"keyDocs":{"made:2":{"kind":"dnr"}},"meds":{"refillLead":14}}"#)?;
    let done = settings::change(&m.desk, &call, whose, &sent)?;
    assert_eq!(
        written(&Value::Object(done.value)),
        r#"{"meds.refillLead":14,"keyDocs":{}}"#
    );
    // as an export's settings are; one that is there stays as it is
    let marks = json(r#"{"made:3":{"kind":"organ"},"made:1":{"kind":"other"}}"#)?;
    m.desk.store().write(
        |_| Ok::<_, ActionError>(()),
        |w| settings::put_in(&m.desk, w, whose, "keyDocs", &marks, &call),
    )?;
    let rows = vec![
        row("made:1", r#""keyKind":"poa","kept":"In the drawer""#),
        row("made:2", r#""keyKind":"dnr""#),
        row("made:3", r#""keyKind":"organ""#),
    ];
    assert_eq!(catalogue(&m)?, rows);
    assert_eq!(m.held(whose)?.get("keyDocs"), Some(&"sealed {}".to_owned()));
    assert_eq!(m.of("keyDocs", m.viewer)?, Some(json("{}")?));
    // one more than a profile keeps, and nothing of it is saved
    let many: Vec<String> = (0..98)
        .map(|n| format!(r#""more:{n}":{{"kind":"other"}}"#))
        .collect();
    let many = json(&format!("{{{}}}", many.join(",")))?;
    let before = raw::read(m.desk.store())?;
    let done = settings::set(&m.desk, &call, whose, "keyDocs", &many, Was::default());
    let most = "At most 100 key documents.".to_owned();
    assert_eq!(words(done)?, (Kind::Wrong, most));
    assert_eq!(raw::read(m.desk.store())?, before);
    // none moves nothing, and a reset leaves the rows
    m.set(m.editor, whose, "keyDocs", "{}")?;
    settings::reset(&m.desk, &call, whose, &["keyDocs"])?;
    assert_eq!(catalogue(&m)?, rows);
    Ok(())
}

#[test]
fn no_mark_is_saved_beside_what_can_t_be_read() -> Made<()> {
    let damaged = || Cell::Text("enc:1:AAAA".to_owned());
    let marks = json(r#"{"made:1":{"kind":"poa"}}"#)?;
    for (table, column) in [
        ("events", "body"),
        ("events", "detail"),
        ("settings", "sealed"),
    ] {
        let m = made(server(&format!("settings-marks-beside-{table}-{column}"))?)?;
        let (call, whose) = (m.when.by(m.editor), Whose::Profile(m.p));
        m.set(m.editor, whose, "keyDocs", "{}")?;
        let body = Kept(json(
            r#"{"k":"letter","t":"2026-10-01","title":"Made letter","key":"made:1"}"#,
        )?);
        let detail = Kept(json(r#"{"type":"text","text":"Made up"}"#)?);
        write(&m.desk, |w| {
            let import = imports::New {
                id: None,
                at: 1,
                origin: "upload",
                format: "fhir",
                meta: None,
                synced: None,
                connection_id: None,
                note: None,
                name: None,
                created_by: None,
            };
            let import_id = imports::insert(w, m.p, &import)?;
            let new = events::New {
                id: None,
                import_id,
                body: &body,
                detail: Some(&detail),
                cost: None,
                cost_seq: None,
                key_hash: None,
            };
            events::insert(w, m.p, &new)?;
            w.bump(m.p).map(|_| ())
        })?;
        let damage = Change::Update {
            table: table.to_owned(),
            key: vec![("id".to_owned(), Cell::Int(1))],
            cells: vec![(column.to_owned(), damaged())],
        };
        raw::change(m.desk.store(), &[damage])?;
        let before = raw::read(m.desk.store())?;
        let done = settings::set(&m.desk, &call, whose, "keyDocs", &marks, Was::default());
        assert!(
            matches!(done, Err(ActionError::Unreadable)),
            "{table} {column}"
        );
        let brought = m.desk.store().write(
            |_| Ok::<_, ActionError>(()),
            |w| settings::put_in(&m.desk, w, whose, "keyDocs", &marks, &call),
        );
        assert!(
            matches!(brought, Err(ActionError::Unreadable)),
            "{table} {column}"
        );
        assert_eq!(raw::read(m.desk.store())?, before, "{table} {column}");
    }
    Ok(())
}

#[test]
fn the_heights_the_records_and_the_watch_hold_are_listed() -> Made<()> {
    let receiver = scratch("settings-heights-receiver")?;
    let mut parts = parts("settings-heights", Edition::Server)?;
    parts.receiver = Some(receiver.clone());
    let m = made(Desk::new(parts))?;
    measured(&m.desk, m.p, "Body height", "cm", "2026-01-02", "170")?;
    let folder = receiver.join(format!("profiles/{}", m.p.0));
    std::fs::create_dir_all(&folder)?;
    let summary = folder.join("daily.json");
    std::fs::write(&summary, r#"{"heights":[["2026-02-03",171,"Made Watch"]]}"#)?;
    let summary = summary.to_str().ok_or("a path")?;
    write(&m.desk, |w| {
        profiles::update(w, m.p, &[profiles::Change::WatchFile(Some(summary))])?;
        Ok(())
    })?;
    let page = person::view(&m.desk, &m.when.by(m.viewer), m.p, Value::Null)?;
    let Some(Value::Array(heights)) = page.get("recorded") else {
        return Err("the recorded heights".into());
    };
    let heights: Vec<String> = heights.iter().map(written).collect();
    let [watch, records] = heights.as_slice() else {
        return Err(format!("{heights:?}").into());
    };
    assert!(
        watch.starts_with(r#"{"date":"2026-02-03","cm":171,"#),
        "{watch}"
    );
    assert!(
        records.starts_with(r#"{"date":"2026-01-02","cm":170.0,"#),
        "{records}"
    );
    Ok(())
}

// ------------------------------------------------------------ a saved value that doesn't read back

/// What is in force of `key` where nothing is saved
fn unsaved(key: &str) -> Made<Value> {
    if key == "sync.attachMaxMB" {
        return json("20");
    }
    let mut lines = DEFINED.lines().map(|line| line.split('\t'));
    let mut defined = lines
        .find_map(|mut l| (l.next()? == key).then_some(l))
        .ok_or("a setting")?;
    json(defined.nth(2).ok_or("a default")?)
}

impl Made4 {
    /// [`made`] with the admin on the profile, whose page then shows the install's settings
    fn watching(desk: Desk) -> Made<Made4> {
        let m = made(desk)?;
        member(&m.desk, m.p, m.admin, Role::Viewer)?;
        Ok(m)
    }

    fn clear_raw(&self, key: &str) -> Made<()> {
        write(&self.desk, |w| {
            rows_of::clear_install(w, key)?;
            Ok(())
        })
    }

    /// One column of a setting's row made what no read takes
    fn damage(&self, key: &str, column: &str) -> Made<()> {
        let change = Change::Update {
            table: "settings".to_owned(),
            key: vec![("key".to_owned(), Cell::Text(key.to_owned()))],
            cells: vec![(column.to_owned(), Cell::Blob(vec![0]))],
        };
        raw::change(self.desk.store(), &[change])?;
        Ok(())
    }

    fn unread(&self, by: UserId) -> Made<Vec<String>> {
        Ok(settings::merged(&self.desk, &self.when.by(by), self.p)?.unread)
    }

    /// Who saved each of an owner's rows
    fn saved_by(&self, whose: Whose) -> Made<Vec<(String, Option<i64>)>> {
        read(&self.desk, |r| {
            let rows = match whose {
                Whose::Install => rows_of::of_install(r)?,
                Whose::Profile(p) => rows_of::of_profile(r, p)?,
                Whose::Person(user) => rows_of::of_user(r, user)?,
            };
            let rows = rows.into_iter().flatten();
            Ok(rows.map(|row| (row.key, row.changed_by)).collect())
        })
    }
}

#[test]
fn the_install_s_own_rows_are_read_back_as_the_server_reads_them() -> Made<()> {
    let m = Made4::watching(server("settings-stored")?)?;
    let mut wrong = Vec::new();
    let mut asked = 0;
    let strictest = settings::strictest();
    let mut named = 0;
    for line in STORED.lines() {
        let fields: Vec<&str> = line.split('\t').collect();
        match fields.as_slice() {
            ["strictest", key, value] => {
                named += 1;
                assert_eq!(strictest.get(key), Some(&json(value)?), "{key}");
            }
            ["row", key, text, value, said] => {
                asked += 1;
                let Value::Str(text) = json(text)? else {
                    return Err("a row's text".into());
                };
                m.put_raw(Whose::Install, key, &text, false)?;
                let (value, none) = match value.strip_suffix(" none") {
                    Some(value) => (value, true),
                    None => (*value, false),
                };
                let value = match value {
                    "-" => unsaved(key)?,
                    value => json(value)?,
                };
                let said = match json(said)? {
                    Value::Str(said) => Some(said),
                    _ => None,
                };
                let in_force = settings::install_in_force(&m.desk);
                let merged = settings::merged(&m.desk, &m.when.by(m.admin), m.p)?;
                let came = (
                    in_force.values.get(key).map(written),
                    in_force.unread.get(key).cloned(),
                    m.of(key, m.admin)?.map(|v| written(&v)),
                    merged.unread.iter().any(|k| k == key),
                );
                let want = Some(written(&value));
                if came != (want.clone(), said.clone(), want, said.is_some()) {
                    wrong.push(format!("{key} {text:?}: {came:?}"));
                }
                if none && in_force.values.get("outside.none") != Some(&Value::Bool(true)) {
                    wrong.push(format!("{key} {text:?}: outside.none"));
                }
                m.clear_raw(key)?;
            }
            _ => return Err(format!("{line}: fields").into()),
        }
    }
    assert!(asked > 400 && named == strictest.len() && named > 10);
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
    Ok(())
}

#[test]
fn the_public_addresses_last_read_stay_and_none_read_is_said() -> Made<()> {
    let m = Made4::watching(server("settings-origins")?)?;
    let address = r#"["https://health.example.com"]"#;
    m.put_raw(Whose::Install, "host.publicOrigins", "broken", false)?;
    let first = settings::install_in_force(&m.desk);
    assert!(first.origins_unread && !first.unreadable);
    m.put_raw(Whose::Install, "host.publicOrigins", address, false)?;
    assert!(!settings::install_in_force(&m.desk).origins_unread);
    m.put_raw(Whose::Install, "host.publicOrigins", "broken", false)?;
    let later = settings::install_in_force(&m.desk);
    assert!(!later.origins_unread);
    assert_eq!(
        later.values.get("host.publicOrigins"),
        Some(&json(address)?)
    );
    assert_eq!(
        later.unread.get("host.publicOrigins").map(String::as_str),
        Some("the public addresses last read stay in force meanwhile")
    );
    assert_eq!(m.of("host.publicOrigins", m.admin)?, Some(json(address)?));
    Ok(())
}

#[test]
fn saved_values_left_out_are_not_enforced() -> Made<()> {
    let m = made(server("settings-left-out")?)?;
    m.put_raw(Whose::Install, "security.passwordMin", "broken", false)?;
    m.put_raw(Whose::Install, "outside.none", "true", false)?;
    m.desk.set_given(Given {
        saved_ignored: true,
        ..Given::default()
    });
    let in_force = settings::install_in_force(&m.desk);
    assert_eq!(
        in_force.values.get("outside.none"),
        Some(&Value::Bool(false))
    );
    assert_eq!(
        in_force.values.get("security.passwordMin"),
        Some(&json("12")?)
    );
    // the rows are read all the same: what doesn't read back is said, and refused by who needs it
    let unread: Vec<_> = in_force.unread.keys().copied().collect();
    assert_eq!(unread, ["security.passwordMin"]);
    assert!(!in_force.origins_unread && !in_force.unreadable);
    Ok(())
}

#[test]
fn addresses_that_don_t_read_back_are_said_with_saved_values_left_out() -> Made<()> {
    let m = made(server("settings-left-out-origins")?)?;
    m.desk.set_given(Given {
        saved_ignored: true,
        ..Given::default()
    });
    let words = |in_force: &InForce| in_force.unread.get("host.publicOrigins").cloned();
    let none = Some(json("[]")?);
    let origins = |in_force: &InForce| in_force.values.get("host.publicOrigins").cloned();
    m.put_raw(Whose::Install, "host.publicOrigins", "broken", false)?;
    let first = settings::install_in_force(&m.desk);
    assert!(first.origins_unread);
    assert_eq!(
        words(&first).as_deref(),
        Some(
            "no public addresses were read before it, so until it's saved again only localhost, an IP address and \
             this network's own names are answered"
        )
    );
    assert_eq!(origins(&first), none);
    let address = r#"["https://health.example.com"]"#;
    m.put_raw(Whose::Install, "host.publicOrigins", address, false)?;
    assert_eq!(origins(&settings::install_in_force(&m.desk)), none);
    m.put_raw(Whose::Install, "host.publicOrigins", "broken", false)?;
    let later = settings::install_in_force(&m.desk);
    assert!(!later.origins_unread);
    assert_eq!(
        words(&later).as_deref(),
        Some("the public addresses last read stay in force meanwhile")
    );
    assert_eq!(origins(&later), none);
    Ok(())
}

#[test]
fn addresses_of_a_change_that_was_refused_are_not_the_last_read() -> Made<()> {
    let m = made(server("settings-origins-refused")?)?;
    let sent = object(
        r#"{"host":{"publicOrigins":["https://never-saved.example.com"]},
            "security":{"passwordMin":20,"passwordMin2fa":"x"}}"#,
    )?;
    let done = settings::change(&m.desk, &m.when.by(m.admin), Whose::Install, &sent);
    assert!(done.is_err(), "{done:?}");
    m.put_raw(Whose::Install, "host.publicOrigins", "broken", false)?;
    let in_force = settings::install_in_force(&m.desk);
    assert!(in_force.origins_unread);
    assert_eq!(
        in_force.values.get("host.publicOrigins"),
        Some(&json("[]")?)
    );
    Ok(())
}

#[test]
fn an_install_row_whose_setting_can_t_be_told_is_counted() -> Made<()> {
    let m = made(server("settings-unnamed")?)?;
    assert_eq!(settings::install_in_force(&m.desk).unnamed, 0);
    m.put_raw(Whose::Install, "sync.staleDays", "9", false)?;
    m.damage("sync.staleDays", "key")?;
    assert_eq!(settings::install_in_force(&m.desk).unnamed, 1);
    m.desk.set_given(Given {
        saved_ignored: true,
        ..Given::default()
    });
    assert_eq!(settings::install_in_force(&m.desk).unnamed, 1);
    Ok(())
}

/// 0.4.2 logs what it read of the row: nothing, where nothing stands in for it
#[test]
fn a_reset_of_a_row_that_doesn_t_read_back_doesn_t_log_the_default_as_saved() -> Made<()> {
    let m = Made4::watching(server("settings-reset-unread")?)?;
    let call = m.when.by(m.admin);
    let mut wrong = Vec::new();
    for (key, section, from) in [
        ("sync.attachAuto", "sync", "null"),
        ("sync.attachMaxMB", "sync", "null"),
        ("sync.attachTypes", "sync", "null"),
        ("sync.attachBudgetMB", "sync", "null"),
        ("sync.staleDays", "sync", "null"),
        ("host.publicOrigins", "host", "null"),
        ("phone.uploadUrl", "phone", "null"),
        ("notify.url", "notify", "null"),
        ("security.sessionDays", "security", "null"),
        ("security.idleMinutes", "security", "null"),
        ("security.cookieSecure", "security", "null"),
        ("experimental.connectedSources", "experimental", "null"),
        ("directory.weekly", "directory", "null"),
        ("ocr.languages", "ocr", "null"),
        ("ocr.downloads", "ocr", "null"),
        ("activity.days", "logging", "null"),
        ("instance.name", "instance", "null"),
        ("updates.check", "instance", "null"),
        // its strictest value stands in for it
        ("security.passwordMin", "security", "64"),
    ] {
        let said = format!(r#""from":{from},"to":"#);
        m.put_raw(Whose::Install, key, "broken", false)?;
        settings::reset(&m.desk, &call, Whose::Install, &[key])?;
        let line = m.detail(None)?.into_iter().next().ok_or("a line")?.1;
        if !line.contains(key) || !line.contains(&said) {
            wrong.push(format!("{key} alone: {line}"));
        }
        m.put_raw(Whose::Install, key, "broken", false)?;
        settings::reset_section(&m.desk, &call, Whose::Install, section)?;
        let line = m.detail(None)?.into_iter().next().ok_or("a line")?.1;
        if !line.contains(key) || !line.contains(&said) || !line.contains("\"changes\"") {
            wrong.push(format!("{key} with its section: {line}"));
        }
    }
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
    Ok(())
}

#[test]
fn a_save_over_an_install_row_that_doesn_t_read_back_writes_it() -> Made<()> {
    let m = Made4::watching(server("settings-over")?)?;
    let call = m.when.by(m.admin);
    for (key, text, save, from) in [
        ("security.passwordMin", "5", "64", "64"),
        ("sync.staleDays", "broken", "3", "3"),
        ("activity.days", "5", "365", "365"),
    ] {
        m.put_raw(Whose::Install, key, text, false)?;
        let value = json(save)?;
        let done = settings::set(&m.desk, &call, Whose::Install, key, &value, Was::default())?;
        assert!(done.changed, "{key}");
        assert_eq!(m.held(Whose::Install)?.get(key), Some(&save.to_owned()));
        let line = m.detail(None)?.into_iter().next().ok_or("a line")?.1;
        let ends = format!(r#""from":{from},"to":{save}}}"#);
        assert!(line.ends_with(&ends), "{line}");
        // it reads back now, so the same again is nothing to do
        let done = settings::set(&m.desk, &call, Whose::Install, key, &value, Was::default())?;
        assert!(!done.changed, "{key}");
    }
    // a row of the wrong column, and one that can't be read at all
    m.put_raw(Whose::Install, "sync.attachAuto", "true", true)?;
    m.damage("sync.staleDays", "value")?;
    let sent = object(r#"{"sync":{"attachAuto":false,"staleDays":9}}"#)?;
    settings::change(&m.desk, &call, Whose::Install, &sent)?;
    assert_eq!(
        m.held(Whose::Install)?.get("sync.attachAuto"),
        Some(&"false".to_owned())
    );
    assert!(m.unread(m.admin)?.is_empty());
    // a reset says what was in force
    m.put_raw(Whose::Install, "security.sessionHours", "99", false)?;
    settings::reset(&m.desk, &call, Whose::Install, &["security.sessionHours"])?;
    let line = m.detail(None)?.into_iter().next().ok_or("a line")?.1;
    assert!(line.contains(r#""from":0,"to":12"#), "{line}");
    Ok(())
}

#[test]
fn a_narrower_value_is_read_past_a_broader_row_that_can_t_be() -> Made<()> {
    let m = made(server("settings-narrower")?)?;
    let call = m.when.by(m.editor);
    m.put_raw(Whose::Install, "units", "broken", false)?;
    assert_eq!(m.unread(m.editor)?, ["units"]);
    m.put_raw(Whose::Person(m.editor), "units", r#"{"lab":"si"}"#, false)?;
    assert!(m.unread(m.editor)?.is_empty());
    assert_eq!(m.of("units.lab", m.editor)?, Some(json(r#""si""#)?));
    let own = settings::own(&m.desk, &call)?;
    assert!(own.unread.is_empty() && own.values.contains_key("units"));
    // and the other way round it is hidden
    m.put_raw(Whose::Install, "dates.format", r#""dmy""#, false)?;
    m.put_raw(Whose::Person(m.editor), "dates.format", "broken", false)?;
    assert_eq!(m.unread(m.editor)?, ["dates.format"]);
    Ok(())
}

#[test]
fn a_layout_today_s_check_refuses_is_named_and_not_written_over() -> Made<()> {
    let m = made(server("settings-layout")?)?;
    let whose = Whose::Profile(m.p);
    m.put_raw(whose, "tabs", r#"{"order":[1]}"#, false)?;
    assert_eq!(m.unread(m.viewer)?, ["tabs"]);
    let call = m.when.by(m.editor);
    let value = json(r#"{"order":[]}"#)?;
    let done = settings::set(&m.desk, &call, whose, "tabs", &value, Was::default());
    assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
    Ok(())
}

#[test]
fn an_admin_sets_and_removes_the_defaults_for_new_people() -> Made<()> {
    let m = Made4::watching(server("settings-new-people")?)?;
    let call = m.when.by(m.admin);
    let dmy = json(r#""dmy""#)?;
    for who in [m.owner, m.viewer, m.none] {
        let call = m.when.by(who);
        let done = settings::new_people_default(&m.desk, &call, "nothing", Some(&dmy));
        assert!(
            matches!(done, Err(ActionError::Denied(Denied::NotAdmin))),
            "{done:?}"
        );
    }
    let done = settings::new_people_default(&m.desk, &call, "theme", Some(&dmy));
    assert_eq!(
        words(done)?,
        (
            Kind::Gone,
            "That isn't one of the defaults for new people.".to_owned()
        )
    );
    // a row that can't be read is written over
    m.damage_or_put("dates.format", "broken")?;
    let done = settings::new_people_default(&m.desk, &call, "dates.format", Some(&dmy))?;
    assert!(done.changed);
    assert_eq!(
        m.saved_by(Whose::Install)?,
        [("dates.format".to_owned(), Some(m.admin.0))]
    );
    let line = |m: &Made4| -> Made<(String, String)> {
        Ok(m.detail(None)?.into_iter().next().ok_or("a line")?)
    };
    assert_eq!(
        line(&m)?,
        (
            "settings.install".to_owned(),
            r#"{"setting":"dates.format","label":"Date format, for new people","from":null,"to":"dmy"}"#
                .to_owned()
        )
    );
    let again = settings::new_people_default(&m.desk, &call, "dates.format", Some(&dmy))?;
    assert!(!again.changed);
    let empty = json(r#""""#)?;
    let done = settings::new_people_default(&m.desk, &call, "dates.format", Some(&empty))?;
    assert!(done.changed && m.held(Whose::Install)?.is_empty());
    assert!(line(&m)?.1.ends_with(r#""from":"dmy","to":null}"#));
    let again = settings::new_people_default(&m.desk, &call, "dates.format", None)?;
    assert!(!again.changed);
    // null takes away one that can't be read
    m.put_raw(Whose::Install, "units", "broken", false)?;
    assert!(settings::new_people_default(&m.desk, &call, "units", None)?.changed);
    assert!(m.held(Whose::Install)?.is_empty());
    let bad = json(r#""nowhere""#)?;
    let done = settings::new_people_default(&m.desk, &call, "dates.timeZone", Some(&bad));
    assert_eq!(words(done)?.0, Kind::Wrong);
    Ok(())
}

impl Made4 {
    fn damage_or_put(&self, key: &str, text: &str) -> Made<()> {
        self.put_raw(Whose::Install, key, text, false)
    }
}

#[test]
fn a_person_s_own_views_that_can_t_be_read_are_reset() -> Made<()> {
    let m = made(server("settings-views")?)?;
    let call = m.when.by(m.editor);
    let whose = Whose::Person(m.editor);
    m.put_raw(whose, "documents.views", r#"{}"#, true)?;
    let done = settings::reset(&m.desk, &call, whose, &["documents.views"]);
    assert_eq!(
        words(done)?,
        (
            Kind::Gone,
            "That setting is saved from its own page.".to_owned()
        )
    );
    m.put_raw(whose, "documents.views", "broken", true)?;
    assert_eq!(m.unread(m.editor)?, ["documents.views"]);
    assert!(m.unread(m.viewer)?.is_empty());
    // not another's to reset
    let done = settings::reset(&m.desk, &m.when.by(m.viewer), whose, &["documents.views"]);
    assert!(done.is_err());
    let through = Whose::Profile(m.p);
    let done = settings::reset(&m.desk, &call, through, &["documents.views"])?;
    assert_eq!(done.value, ["documents.views"]);
    assert!(m.held(whose)?.is_empty() && m.unread(m.editor)?.is_empty());
    Ok(())
}

#[test]
fn a_damaged_value_names_its_key_and_a_damaged_key_only_what_its_owner_keeps() -> Made<()> {
    let m = made(server("settings-damaged")?)?;
    let whose = Whose::Profile(m.p);
    m.set(m.editor, whose, "tabs", r#"{"order":[]}"#)?;
    m.set(m.editor, whose, "sources", "{}")?;
    m.damage("tabs", "value")?;
    assert_eq!(m.unread(m.editor)?, ["tabs"]);
    m.set(m.editor, whose, "sources", r#"{"a":"b"}"#)?;
    // its key damaged too: which of the profile's it is can't be told, and nothing of anyone else's is named
    m.damage("tabs", "key")?;
    let unread = m.unread(m.editor)?;
    assert!(unread.iter().any(|k| k == "meds.refillLead"), "{unread:?}");
    for key in [
        "sources",
        "theme",
        "units",
        "sync.staleDays",
        "documents.views",
    ] {
        assert!(!unread.iter().any(|k| k == key), "{key}");
    }
    let call = m.when.by(m.editor);
    let nine = json("9")?;
    let done = settings::set(
        &m.desk,
        &call,
        whose,
        "meds.refillLead",
        &nine,
        Was::default(),
    );
    assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
    // a section's reset takes the row away, and says so
    let done = settings::reset_section(&m.desk, &call, whose, "meds")?;
    assert!(done.changed);
    assert_eq!((done.value.unnamed, done.value.reset.len()), (1, 0));
    let line = m.detail(Some(m.p))?.into_iter().next().ok_or("a line")?.1;
    let ends = r#""settings":[],"unnamed":1,"reset":true}"#;
    assert!(line.ends_with(ends), "{line}");
    assert!(m.unread(m.editor)?.is_empty());
    let done = settings::reset_section(&m.desk, &call, whose, "meds")?;
    assert_eq!((done.changed, done.value.unnamed), (false, 0));
    // and one of the install's, by an admin
    m.put_raw(Whose::Install, "sync.staleDays", "9", false)?;
    m.damage("sync.staleDays", "key")?;
    let admin = m.when.by(m.admin);
    let done = settings::reset_section(&m.desk, &admin, Whose::Install, "sync")?;
    assert_eq!((done.value.unnamed, done.value.reset.len()), (1, 0));
    let line = m.detail(None)?.into_iter().next().ok_or("a line")?.1;
    let ends = r#""settings":[],"unnamed":1,"reset":true,"changes":[]}"#;
    assert!(line.ends_with(ends), "{line}");
    Ok(())
}

#[test]
fn a_first_value_is_not_saved_over_a_row_that_can_t_be_told() -> Made<()> {
    let m = made(server("settings-first-damaged")?)?;
    let whose = Whose::Person(m.none);
    m.put_raw(whose, "theme", r#""dark""#, false)?;
    m.damage("theme", "key")?;
    let call = m.when.by(m.none);
    let zone = json(r#""Europe/Paris""#)?;
    let done = settings::set_if_unset(&m.desk, &call, "dates.timeZone", &zone);
    assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
    assert!(m.held(whose)?.is_empty());
    let done = settings::reset_section(&m.desk, &call, whose, "dates")?;
    assert_eq!(done.value.unnamed, 1);
    assert!(settings::set_if_unset(&m.desk, &call, "dates.timeZone", &zone)?.value);
    Ok(())
}

#[test]
fn a_value_put_in_a_write_is_the_setting_s_own_owner_s_and_says_who() -> Made<()> {
    let m = made(server("settings-put-in")?)?;
    let call = m.when.by(m.admin);
    let put = |whose: Whose, key: &str, value: &str| -> Made<Result<(), ActionError>> {
        let value = json(value)?;
        let done = m.desk.store().write(
            |_| Ok::<_, ActionError>(()),
            |w| settings::put_in(&m.desk, w, whose, key, &value, &call),
        );
        Ok(done.map(|_| ()))
    };
    let profile = Whose::Profile(m.p);
    let person = Whose::Person(m.admin);
    for (whose, key, value) in [
        (person, "security.passwordMin", "14"),
        (profile, "security.profiles", r#""admins""#),
        (profile, "theme", r#""dark""#),
        (Whose::Install, "person.birthDate", r#""1980-01-01""#),
        (Whose::Install, "theme", r#""dark""#),
        (person, "meds.refillLead", "9"),
    ] {
        assert!(put(whose, key, value)?.is_err(), "{key}");
    }
    assert!(m.held(Whose::Install)?.is_empty() && m.held(profile)?.is_empty());
    assert!(m.held(person)?.is_empty());
    put(Whose::Install, "units", r#"{"lab":"si"}"#)??;
    put(profile, "meds.refillLead", "9")??;
    put(person, "theme", r#""dark""#)??;
    for whose in [Whose::Install, profile, person] {
        let by: Vec<_> = m.saved_by(whose)?.into_iter().map(|(_, by)| by).collect();
        assert_eq!(by, [Some(m.admin.0)]);
    }
    Ok(())
}

#[test]
fn who_asks_is_settled_before_anything_is_said_of_a_key() -> Made<()> {
    let m = made(server("settings-order")?)?;
    let value = json(r#""x""#)?;
    let set = |by: UserId, whose: Whose, key: &str| {
        let call = m.when.by(by);
        settings::set(&m.desk, &call, whose, key, &value, Was::default())
    };
    for key in ["no.such", "offsite.kind", "documents.views", "theme"] {
        let done = set(m.owner, Whose::Install, key);
        assert!(
            matches!(done, Err(ActionError::Denied(Denied::NotAdmin))),
            "{key}: {done:?}"
        );
        let done = set(m.editor, Whose::Person(m.owner), key);
        assert!(
            matches!(done, Err(ActionError::Denied(Denied::NoProfile))),
            "{key}: {done:?}"
        );
        let call = m.when.by(m.owner);
        let done = settings::reset(&m.desk, &call, Whose::Install, &[key]);
        assert!(
            matches!(done, Err(ActionError::Denied(Denied::NotAdmin))),
            "{key}: {done:?}"
        );
        let done = settings::reset_section(&m.desk, &call, Whose::Install, key);
        assert!(
            matches!(done, Err(ActionError::Denied(Denied::NotAdmin))),
            "{key}: {done:?}"
        );
    }
    let said = |done| words(done).map(|(_, words)| words);
    assert_eq!(
        said(set(m.owner, Whose::Person(m.owner), "offsite.kind"))?,
        "That setting belongs to a profile."
    );
    assert_eq!(
        said(set(m.owner, Whose::Person(m.owner), "sync.staleDays"))?,
        "That setting belongs to a profile."
    );
    assert_eq!(
        said(set(m.admin, Whose::Install, "documents.views"))?,
        "That setting isn't one of the server's."
    );
    assert_eq!(
        said(set(m.admin, Whose::Install, "theme"))?,
        "That setting isn't one of the server's."
    );
    Ok(())
}

/// [`Made4::set`] asked by a session whose first look is followed by `change`, before the write
fn meanwhile<T>(
    m: &Made4,
    by: UserId,
    change: &dyn Fn(&Desk) -> Made<()>,
    ask: impl FnOnce(&Call<'_>) -> Result<T, ActionError>,
) -> Made<Result<T, ActionError>> {
    let done = std::cell::Cell::new(false);
    let still = |r: &Read<'_>| {
        if !done.replace(true) {
            // the look that asks has its rows fixed as they are, before they change
            r.meta("meanwhile")?;
            change(&m.desk).map_err(|_| ActionError::Unreadable)?;
        }
        Ok(())
    };
    let mut call = m.when.by(by);
    call.still = &still;
    Ok(ask(&call))
}

#[test]
fn who_may_is_asked_again_where_it_is_written() -> Made<()> {
    let m = Made4::watching(server("settings-again")?)?;
    let demoted = |d: &Desk| {
        write(d, |w| {
            users::update(w, m.admin, &[users::Change::IsAdmin(false)])?;
            Ok(())
        })
    };
    let restored = || {
        write(&m.desk, |w| {
            users::update(w, m.admin, &[users::Change::IsAdmin(true)])?;
            Ok(())
        })
    };
    let whose = Whose::Profile(m.p);
    let nine = json("9")?;
    let done = meanwhile(&m, m.admin, &demoted, |call| {
        settings::set(
            &m.desk,
            call,
            whose,
            "sync.staleDays",
            &nine,
            Was::default(),
        )
    })?;
    assert!(
        matches!(done, Err(ActionError::Denied(Denied::NotAdmin))),
        "{done:?}"
    );
    restored()?;
    m.set(m.admin, Whose::Install, "sync.staleDays", "9")?;
    let done = meanwhile(&m, m.admin, &demoted, |call| {
        settings::reset_section(&m.desk, call, whose, "sync")
    })?;
    assert!(
        matches!(done, Err(ActionError::Denied(Denied::NotAdmin))),
        "{done:?}"
    );
    assert_eq!(m.held(Whose::Install)?.len(), 1);
    // a section of the profile's asks an editor where it writes, not only a reader
    m.set(m.editor, whose, "meds.refillLead", "9")?;
    let lowered = |d: &Desk| {
        write(d, |w| {
            let role = [memberships::Change::Role(Role::Viewer)];
            memberships::update(w, m.p, m.editor.0, &role)?;
            Ok(())
        })
    };
    let done = meanwhile(&m, m.editor, &lowered, |call| {
        settings::reset_section(&m.desk, call, whose, "meds")
    })?;
    assert!(
        matches!(
            done,
            Err(ActionError::Denied(Denied::NeedsRole(Role::Editor)))
        ),
        "{done:?}"
    );
    assert_eq!(m.held(whose)?.len(), 1);
    Ok(())
}

#[test]
fn views_put_right_before_the_reset_writes_are_kept() -> Made<()> {
    let m = made(server("settings-views-put-right")?)?;
    let whose = Whose::Person(m.editor);
    m.put_raw(whose, "documents.views", "broken", true)?;
    let put_right = |_: &Desk| m.put_raw(whose, "documents.views", "{}", true);
    let done = meanwhile(&m, m.editor, &put_right, |call| {
        settings::reset(&m.desk, call, whose, &["documents.views"])
    })?;
    assert_eq!(
        words(done)?,
        (
            Kind::Gone,
            "That setting is saved from its own page.".to_owned()
        )
    );
    assert!(m.held(whose)?.contains_key("documents.views"));
    Ok(())
}

#[test]
fn a_phone_s_person_may_change_the_details_it_shows() -> Made<()> {
    let m = made(open("settings-phone-person", Edition::Phone, false)?)?;
    let page = person::view(&m.desk, &m.when.by(m.none), m.p, Value::Null)?;
    assert_eq!(page.get("can_change"), Some(&Value::Bool(true)));
    Ok(())
}

// ------------------------------------------------------------ values

#[test]
fn a_value_read_is_compared_exactly() -> Made<()> {
    let m = made(server("settings-exact")?)?;
    let call = m.when.by(m.editor);
    let whose = Whose::Person(m.editor);
    m.put_raw(whose, "household.left", "[9007199254740992.0]", false)?;
    let value = json("[1]")?;
    for (was, kept) in [("[9007199254740993]", true), ("[9007199254740992]", false)] {
        let was = json(was)?;
        let was = Was {
            was: Some(&was),
            was_before: None,
        };
        let done = settings::set(&m.desk, &call, whose, "household.left", &value, was);
        assert_eq!(done.is_err(), kept, "{done:?}");
    }
    // one saved that is left out is compared with what is in force
    let address = r#"["https://health.example.com"]"#;
    m.put_raw(Whose::Install, "host.publicOrigins", address, false)?;
    m.desk.set_given(Given {
        saved_ignored: true,
        ..Given::default()
    });
    let (none, other) = (json("[]")?, json(r#"["https://other.example.com"]"#)?);
    let was = Was {
        was: Some(&none),
        was_before: None,
    };
    let call = m.when.by(m.admin);
    let key = "host.publicOrigins";
    let done = settings::set(&m.desk, &call, Whose::Install, key, &other, was)?;
    assert!(done.changed);
    Ok(())
}

#[test]
fn a_list_too_long_is_refused_by_its_count() -> Made<()> {
    let m = made(server("settings-count")?)?;
    let call = m.when.by(m.editor);
    let ctx = m.desk.ctx(&call);
    let long = |n| Value::Array(vec![Value::Bool(true); n]);
    let words = |key: &str, n| {
        let refused = settings::check(key, &long(n), &ctx, &Given::default());
        refused.err().map(|said| said.words.into_owned())
    };
    assert_eq!(
        words("trends.views", 31).as_deref(),
        Some("At most 30 views.")
    );
    assert_eq!(
        words("visitWorkouts", 51).as_deref(),
        Some("At most 50 rules.")
    );
    Ok(())
}

#[test]
fn a_pattern_is_refused_with_a_reason_only_where_it_is_certain() -> Made<()> {
    let m = made(server("settings-pattern")?)?;
    let call = m.when.by(m.editor);
    let ctx = m.desk.ctx(&call);
    let words = |pattern: &str| -> Made<String> {
        let rule = [
            ("match", Value::Str(pattern.to_owned())),
            ("regex", Value::Bool(true)),
        ];
        let rule: Object = rule.into_iter().collect();
        let value = Value::Array(vec![Value::Object(rule)]);
        let refused = settings::check("visitWorkouts", &value, &ctx, &Given::default());
        Ok(refused.err().ok_or("refused")?.words.into_owned())
    };
    for pattern in [
        "(?",
        "\\q\\.*??",
        "(?(1)a|b)",
        "[z-a](",
        "a{2}**",
        "+\\",
        "*a\\",
        ")\\",
        "[\\",
    ] {
        assert_eq!(
            words(pattern)?,
            format!("“{pattern}” isn't a valid regular expression."),
        );
    }
    for pattern in ["(?<=a*)", "(?<!a+)b"] {
        assert!(words(pattern)?.contains("lookarounds"), "{pattern}");
    }
    Ok(())
}

#[test]
fn stored_rules_past_fifty_are_not_read() -> Made<()> {
    let m = made(server("settings-fifty")?)?;
    let rules: Vec<String> = (0..51).map(|n| format!(r#"{{"match":"r{n}"}}"#)).collect();
    let rules = format!("[{}]", rules.join(","));
    m.put_raw(Whose::Profile(m.p), "visitWorkouts", &rules, true)?;
    let Some(Value::Array(read)) = m.of("visitWorkouts", m.viewer)? else {
        return Err("the rules".into());
    };
    assert_eq!(read.len(), 50);
    Ok(())
}

#[test]
fn a_height_in_feet_is_rounded_and_marked_where_the_history_has_its_day() -> Made<()> {
    let m = made(server("settings-feet")?)?;
    let call = m.when.by(m.editor);
    measured(&m.desk, m.p, "Body height", "cm", "2026-01-02", "170")?;
    measured(&m.desk, m.p, "Body height", "cm", "2026-01-03", "171")?;
    let sent = object(r#"{"date":"2026-01-02","unit":"ftin","ft":5,"inches":7.3}"#)?;
    person::add_height(&m.desk, &call, m.p, &sent)?;
    assert_eq!(
        m.held(Whose::Profile(m.p))?.get("person.heights"),
        Some(&r#"sealed [{"date":"2026-01-02","cm":170.94,"unit":"ftin"}]"#.to_owned())
    );
    let page = person::view(&m.desk, &call, m.p, Value::Null)?;
    let Some(Value::Array(heights)) = page.get("recorded") else {
        return Err("the recorded heights".into());
    };
    let marked: Vec<bool> = heights
        .iter()
        .map(|h| written(h).ends_with(r#""inHistory":true}"#))
        .collect();
    assert_eq!(marked, [false, true]);
    Ok(())
}

#[test]
fn a_lab_s_old_spelling_goes_from_the_views_and_ranges_saved_again() -> Made<()> {
    let m = made(server("settings-carried")?)?;
    measured(&m.desk, m.p, "ALT", "U/L", "2026-01-01", "31")?;
    measured(&m.desk, m.p, "ALT (SGPT)", "U/L", "2026-01-02", "30")?;
    let call = m.when.by(m.editor);
    let whose = Whose::Profile(m.p);
    let old = r#""ALT (SGPT)""#;
    let views = format!(r#"[{{"name":"v","labs":[{old},"AST"],"default":false}}]"#);
    m.put_raw(whose, "trends.views", &views, true)?;
    let row = format!(r#"{{"lab":{old},"unit":"U/L","low":5,"high":40}}"#);
    m.put_raw(whose, "ranges.overrides", &format!("[{row}]"), true)?;
    let value = json(&views)?;
    settings::set(
        &m.desk,
        &call,
        whose,
        "trends.views",
        &value,
        Was::default(),
    )?;
    let value = json(&format!("[{row}]"))?;
    settings::set(
        &m.desk,
        &call,
        whose,
        "ranges.overrides",
        &value,
        Was::default(),
    )?;
    let held = m.held(whose)?;
    for key in ["trends.views", "ranges.overrides"] {
        let saved = held.get(key).ok_or(key)?;
        assert!(!saved.contains("SGPT") && saved.contains("ALT"), "{saved}");
    }
    // sent with the value the page read: the old name added since isn't carried back
    m.put_raw(whose, "trends.views", &views, true)?;
    let shown = views.replace(" (SGPT)", "");
    let was = json(&shown)?;
    let sent = json(&views)?;
    let was = Was {
        was: Some(&was),
        was_before: None,
    };
    settings::set(&m.desk, &call, whose, "trends.views", &sent, was)?;
    let saved = m.held(whose)?.remove("trends.views").ok_or("the views")?;
    assert!(!saved.contains("SGPT") && !saved.contains("ALT"), "{saved}");
    Ok(())
}

// ------------------------------------------------------------ what follows

#[test]
fn a_time_zone_and_a_person_s_details_drop_what_is_kept() -> Made<()> {
    let m = made(server("settings-dropped")?)?;
    measured(&m.desk, m.p, "ALT", "U/L", "2026-01-02", "30")?;
    let call = m.when.by(m.editor);
    let kept = || -> Made<_> { Ok(m.desk.records(&call, m.p)?.ok_or("records")?) };
    let zone = json(r#""Europe/Paris""#)?;
    let mut before = kept()?;
    let mut dropped = |what: &str| -> Made<()> {
        let now = kept()?;
        assert!(!Arc::ptr_eq(&before, &now), "{what}");
        before = now;
        Ok(())
    };
    settings::set_if_unset(&m.desk, &call, "dates.timeZone", &zone)?;
    dropped("a first time zone")?;
    let whose = Whose::Person(m.editor);
    settings::reset_section(&m.desk, &call, whose, "dates")?;
    dropped("a time zone reset")?;
    m.set(m.editor, Whose::Profile(m.p), "meds.refillLead", "9")?;
    dropped("a profile's setting")?;
    settings::reset_section(&m.desk, &call, Whose::Profile(m.p), "meds")?;
    dropped("a section reset")?;
    m.set(m.editor, Whose::Profile(m.p), "meds.refillLead", "9")?;
    dropped("a profile's setting again")?;
    m.damage("meds.refillLead", "key")?;
    settings::reset_section(&m.desk, &call, Whose::Profile(m.p), "meds")?;
    dropped("a section reset of a row whose setting can't be told")?;
    let to = json(r#""Liver""#)?;
    settings::rename(&m.desk, &call, m.p, "labNicknames", "ALT", &to)?;
    dropped("a name")?;
    person::change(&m.desk, &call, m.p, &object(r#"{"sex":"female"}"#)?)?;
    dropped("a person's details")?;
    let admin = m.when.by(m.admin);
    let paris = Some(&zone);
    settings::new_people_default(&m.desk, &admin, "dates.timeZone", paris)?;
    dropped("the time zone for new people")?;
    Ok(())
}

#[test]
fn the_days_saved_are_told_from_their_own_row() -> Made<()> {
    let m = made(server("settings-days")?)?;
    let old = |desk: &Desk| {
        write(desk, |w| {
            // the clean-up runs once a day: let it run again
            w.meta_set("activity_pruned", None)?;
            store::activity::log(
                w,
                &store::activity::Entry {
                    at: 1_794_744_000 - 400 * 86_400,
                    profile: None,
                    action: &store::activity::Action::SettingsUser,
                    actor: store::activity::Actor::System(store::activity::System::StartUp),
                    detail: None,
                    ip: None,
                    session: None,
                    item: None,
                    keep_days: None,
                    demo: false,
                },
            )?;
            Ok::<_, StoreError>(())
        })
    };
    let lines_after = || -> Made<usize> {
        old(&m.desk)?;
        m.set(m.editor, Whose::Profile(m.p), "tone", r#""cool""#)?;
        Ok(m.detail(None)?.len())
    };
    // another row that can't be read says nothing of the days: the old line goes
    m.put_raw(Whose::Install, "sync.staleDays", "9", false)?;
    m.damage("sync.staleDays", "value")?;
    assert_eq!(lines_after()?, 1);
    // days written as a number with a point
    m.put_raw(Whose::Install, "activity.days", "500.0", false)?;
    assert_eq!(lines_after()?, 3);
    // its own, and one whose setting can't be told: nothing goes
    m.put_raw(Whose::Install, "activity.days", "30", false)?;
    m.damage("activity.days", "value")?;
    assert_eq!(lines_after()?, 5);
    m.clear_raw("activity.days")?;
    m.damage("sync.staleDays", "key")?;
    assert_eq!(lines_after()?, 7);
    m.desk.set_given(Given {
        activity_days: Some(5),
        ..Given::default()
    });
    m.put_raw(Whose::Install, "host.publicOrigins", "[]", false)?;
    assert_eq!(
        settings::install_in_force(&m.desk)
            .values
            .get("activity.days"),
        Some(&json("30")?)
    );
    Ok(())
}
