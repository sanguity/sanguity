//! Each area's routes: its rows of the table, its shapes and its functions

/// One row of the table, every part of it said: method, path, gate, least role, fresh check; what the demo, an update's
/// freeze and the sharing port make of it; body, shape, function
macro_rules! row {
    ($m:ident $path:literal: $gate:ident, $role:ident, $of:expr, $fresh:expr;
     $demo:ident $updating:ident $sharing:ident; $body:expr, $query:expr, $shape:expr, $run:path, $connected:literal) => {
        crate::table::Route {
            at: (crate::http::req::M::$m, $path),
            gate: crate::table::Gate::$gate,
            role: crate::table::$role,
            of: $of,
            fresh: $fresh,
            demo: crate::table::Verdict::$demo,
            updating: crate::table::Verdict::$updating,
            sharing: crate::table::Verdict::$sharing,
            body: $body,
            query: $query,
            shape: $shape,
            run: $run,
            connected: $connected,
        }
    };
}

pub mod account;
pub mod backups;
pub mod calendar;
pub mod catalogue;
pub mod corrections;
pub mod costs;
pub mod demo;
pub mod documents;
pub mod gone;
pub mod home;
pub mod host;
pub mod install;
pub mod insurance;
pub mod jobs;
pub mod journal;
pub mod labs;
pub mod links;
pub mod look;
pub mod meds;
pub mod members;
pub mod notify;
pub mod ocr;
pub mod offsite;
pub mod outside;
pub mod passkeys;
pub mod person;
pub mod profiles;
pub mod provider;
pub mod records;
pub mod second;
pub mod sessions;
pub mod settings;
pub mod update;
pub mod uploads;
pub mod users;
pub mod visits;
pub mod watch;

use crate::table::Route;
use crate::workers::Worker;

/// Each area's rows
pub(crate) const AREAS: &[&[Route]] = &[
    account::ROUTES,
    backups::ROUTES,
    calendar::ROUTES,
    catalogue::ROUTES,
    corrections::ROUTES,
    costs::ROUTES,
    demo::ROUTES,
    documents::ROUTES,
    gone::ROUTES,
    home::ROUTES,
    host::ROUTES,
    install::ROUTES,
    insurance::ROUTES,
    jobs::ROUTES,
    journal::ROUTES,
    labs::ROUTES,
    links::ROUTES,
    look::ROUTES,
    meds::ROUTES,
    members::ROUTES,
    notify::ROUTES,
    ocr::ROUTES,
    offsite::ROUTES,
    outside::ROUTES,
    passkeys::ROUTES,
    person::ROUTES,
    profiles::ROUTES,
    provider::ROUTES,
    records::ROUTES,
    second::ROUTES,
    sessions::ROUTES,
    settings::ROUTES,
    update::ROUTES,
    uploads::ROUTES,
    users::ROUTES,
    visits::ROUTES,
    watch::ROUTES,
];

/// Each area's timers
pub(crate) const TIMERS: &[&[Worker]] = &[
    account::WORKERS,
    backups::WORKERS,
    calendar::WORKERS,
    catalogue::WORKERS,
    corrections::WORKERS,
    costs::WORKERS,
    demo::WORKERS,
    documents::WORKERS,
    gone::WORKERS,
    home::WORKERS,
    host::WORKERS,
    install::WORKERS,
    insurance::WORKERS,
    jobs::WORKERS,
    journal::WORKERS,
    labs::WORKERS,
    links::WORKERS,
    look::WORKERS,
    meds::WORKERS,
    members::WORKERS,
    notify::WORKERS,
    ocr::WORKERS,
    offsite::WORKERS,
    outside::WORKERS,
    passkeys::WORKERS,
    person::WORKERS,
    profiles::WORKERS,
    provider::WORKERS,
    records::WORKERS,
    second::WORKERS,
    sessions::WORKERS,
    settings::WORKERS,
    update::WORKERS,
    uploads::WORKERS,
    users::WORKERS,
    visits::WORKERS,
    watch::WORKERS,
];

/// Each area's state while the server runs
#[derive(Default)]
pub struct States {
    pub account: account::State,
    pub backups: backups::State,
    pub calendar: calendar::State,
    pub catalogue: catalogue::State,
    pub corrections: corrections::State,
    pub costs: costs::State,
    pub demo: demo::State,
    pub documents: documents::State,
    pub gone: gone::State,
    pub home: home::State,
    pub host: host::State,
    pub install: install::State,
    pub insurance: insurance::State,
    pub jobs: jobs::State,
    pub journal: journal::State,
    pub labs: labs::State,
    pub links: links::State,
    pub look: look::State,
    pub meds: meds::State,
    pub members: members::State,
    pub notify: notify::State,
    pub ocr: ocr::State,
    pub offsite: offsite::State,
    pub outside: outside::State,
    pub passkeys: passkeys::State,
    pub person: person::State,
    pub profiles: profiles::State,
    pub provider: provider::State,
    pub records: records::State,
    pub second: second::State,
    pub sessions: sessions::State,
    pub settings: settings::State,
    pub update: update::State,
    pub uploads: uploads::State,
    pub users: users::State,
    pub visits: visits::State,
    pub watch: watch::State,
}

/// Every area's timers
pub fn workers() -> impl Iterator<Item = &'static Worker> {
    TIMERS.iter().flat_map(|area| area.iter())
}
