//! Signing in

pub mod cookie;
pub mod passkey;
pub mod password;
pub mod provider;
pub mod session;
pub mod setup_code;
pub mod throttle;
pub mod ticket;
pub mod token;

/// What signing in holds in memory
#[derive(Default)]
pub struct SignIn {
    pub throttle: throttle::Throttle,
    pub passwords: password::PasswordRoom,
    pub tickets: ticket::Tickets,
    pub challenges: passkey::Challenges,
    pub states: provider::States,
    pub documents: provider::Documents,
}
