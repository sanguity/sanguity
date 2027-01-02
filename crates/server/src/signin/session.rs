//! How long a session lasts, as `server/main.py`'s `_over` judges it

/// The lengths the settings give
#[derive(Debug, Clone, Copy)]
pub struct Lengths {
    /// `SESSION_DAYS`
    pub days: i64,
    /// `SESSION_HOURS_WITHOUT_2FA`; 0 is no shorter limit
    pub hours_without_2fa: i64,
    /// `SESSION_IDLE_MINUTES`; 0 is none
    pub idle_minutes: i64,
}

/// What a session's row says of its length; times in seconds since 1970
#[derive(Debug, Clone, Copy)]
pub struct SessionRow {
    pub created: i64,
    pub last_seen: i64,
    /// The stored end
    pub expires: i64,
    /// The sign-in's provider said more than one factor was used
    pub idp_mfa: bool,
    /// The account has an authenticator or a passkey
    pub second_factor: bool,
}

/// How long, from sign-in, a session lasts: `days` with a second factor, the shorter limit without one
pub fn lifetime(second_factor: bool, lengths: &Lengths) -> i64 {
    let days = lengths.days.saturating_mul(86_400);
    let hours = lengths.hours_without_2fa.saturating_mul(3600);
    if !second_factor && hours != 0 && hours < days {
        hours
    } else {
        days
    }
}

/// Whether the session has ended: by its stored end, by its length from sign-in as the settings give it now, or
/// unused for longer than the idle limit
pub fn over(session: &SessionRow, lengths: &Lengths, now: i64) -> bool {
    let life = lifetime(session.idp_mfa || session.second_factor, lengths);
    let idle = lengths.idle_minutes.saturating_mul(60);
    session.expires <= now
        || now.saturating_sub(session.created) >= life
        || (idle != 0 && now.saturating_sub(session.last_seen) > idle)
}

/// Whether this request is noted as the session's last use: at most once a minute, or more often where the idle limit
/// is short enough for that to matter, and never for what a page asks on its own (`background`)
pub fn notes_use(session: &SessionRow, lengths: &Lengths, now: i64, background: bool) -> bool {
    let idle = lengths.idle_minutes.saturating_mul(60);
    let every = if idle == 0 { 60 } else { (idle / 4).min(60) };
    !background && now.saturating_sub(session.last_seen) >= every
}
