//! Every setting there is, in the page's order

use pycompat::json::Object;

use crate::settings::checks::{Check, Plain};

/// What a setting is
pub struct Def {
    pub name: Name,
    pub group: &'static str,
    pub section: Section,
    pub label: &'static str,
    pub unit: &'static str,
    pub help: &'static str,
    pub kind: Kind,
    /// [`Name::ForwardedAllowIps`]'s is another under one of Sanguity's templates: [`crate::settings::Settings`] says
    /// the one that holds
    pub default: Plain,
    pub check: Check,
    pub read: Read,
    /// Whether the receiver is given it too
    pub receiver: bool,
}

/// How the page shows a setting
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Number,
    Text,
    Zone,
    Path,
    Choice,
}

/// What a variable's text is read as, before the setting's check
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Read {
    /// `int(text)`
    Whole,
    /// Days, which may be written with a fraction
    Days,
    /// The text itself
    Given,
}

macro_rules! sections {
    ($($section:ident = $id:literal, $place:literal;)*) => {
        /// The section of Settings → Install that a setting is in
        #[derive(Debug, Clone, Copy, PartialEq, Eq)]
        pub enum Section { $($section),* }

        impl Section {
            /// As the page names it
            pub fn id(self) -> &'static str {
                match self { $(Section::$section => $id),* }
            }

            /// Where it is, in words
            pub fn place(self) -> &'static str {
                match self { $(Section::$section => $place),* }
            }
        }
    };
}

sections! {
    GenHost = "gen-host", "General → Host";
    GenSharing = "gen-sharing", "General → Sharing port";
    GenPhone = "gen-phone", "General → Phone receiver";
    GenNotify = "gen-notify", "General → Notifications";
    GenUploads = "gen-uploads", "General → Uploads and Health Links";
    GenOcr = "gen-ocr", "General → Text recognition";
    SigninRules = "signin-rules", "Accounts and sign-in → Sign-in rules";
    SigninProvider = "signin-provider", "Accounts and sign-in → Sign-in provider";
    Backups = "backups", "Backups";
    Logging = "logging", "Logs and activity → Logging";
    SecSync = "sec-sync", "Connected sources → Sync defaults";
    Directory = "directory", "Connected sources → Provider directory";
    Outside = "outside", "Outside connections";
}

const fn text(text: &'static str) -> Plain {
    Plain::Text(std::borrow::Cow::Borrowed(text))
}

macro_rules! settings {
    ($($name:ident = $word:literal;)*) => {
        /// A setting's name, in the page's order
        #[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
        pub enum Name { $($name),* }

        impl Name {
            /// The variable's name, which the file has it by too
            pub fn as_str(self) -> &'static str {
                match self { $(Name::$name => $word),* }
            }

            /// The setting of this name
            pub fn parse(word: &str) -> Option<Name> {
                match word { $($word => Some(Name::$name),)* _ => None }
            }
        }
    };
}

settings! {
    UploadMaxFileMb = "UPLOAD_MAX_FILE_MB";
    UploadMaxTotalMb = "UPLOAD_MAX_TOTAL_MB";
    UploadMaxFiles = "UPLOAD_MAX_FILES";
    UploadMaxZipRatio = "UPLOAD_MAX_ZIP_RATIO";
    JournalPhotoMaxMb = "JOURNAL_PHOTO_MAX_MB";
    SyncHours = "SYNC_HOURS";
    SyncMaxResources = "SYNC_MAX_RESOURCES";
    SyncMaxAttachmentMb = "SYNC_MAX_ATTACHMENT_MB";
    ShlMaxMb = "SHL_MAX_MB";
    ShlMaxFiles = "SHL_MAX_FILES";
    ConnectTimeout = "CONNECT_TIMEOUT";
    ShlTimeout = "SHL_TIMEOUT";
    OidcTimeout = "OIDC_TIMEOUT";
    NotifyTimeout = "NOTIFY_TIMEOUT";
    DirectoryTimeout = "DIRECTORY_TIMEOUT";
    DownloadTimeout = "DOWNLOAD_TIMEOUT";
    HashParallel = "HASH_PARALLEL";
    ForwardedAllowIps = "FORWARDED_ALLOW_IPS";
    Tz = "TZ";
    SlotGraceDays = "SLOT_GRACE_DAYS";
    ReceiverTrustedProxies = "RECEIVER_TRUSTED_PROXIES";
    RestoreKeepDays = "RESTORE_KEEP_DAYS";
    UrlBase = "URL_BASE";
    HttpsCert = "HTTPS_CERT";
    HttpsKey = "HTTPS_KEY";
    HttpsPort = "HTTPS_PORT";
    HttpsHsts = "HTTPS_HSTS";
    LogLevel = "LOG_LEVEL";
    OutboundProxy = "OUTBOUND_PROXY";
    OutboundProxyUser = "OUTBOUND_PROXY_USER";
    OutboundProxyBypass = "OUTBOUND_PROXY_BYPASS";
    SharingPort = "SHARING_PORT";
    SharingAddress = "SHARING_ADDRESS";
    SharingTls = "SHARING_TLS";
    SharingTrustedProxies = "SHARING_TRUSTED_PROXIES";
}

impl Name {
    pub fn def(self) -> &'static Def {
        static NONE: Def = Def {
            name: Name::UploadMaxFileMb,
            group: "",
            section: Section::GenHost,
            label: "",
            unit: "",
            help: "",
            kind: Kind::Text,
            default: text(""),
            check: Check::Proxies,
            read: Read::Given,
            receiver: false,
        };
        &NONE
    }
}

/// Every setting, in the page's order
pub const DEFS: &[Def] = &[];

/// The trusted proxies' default where `SANGUITY_DEPLOYMENT` is `kind`: `*` under one of Sanguity's templates, else this
/// machine's own
pub fn proxy_default(_kind: &str) -> Plain {
    text("")
}

/// Of each group whose change can cut people off or open a port, the setting that puts it back
pub const RISKY: [(&str, Name); 4] = [
    ("Address", Name::UrlBase),
    ("Built-in HTTPS", Name::HttpsCert),
    ("Outbound proxy", Name::OutboundProxy),
    ("Sharing port", Name::SharingPort),
];

impl Kind {
    pub fn as_str(self) -> &'static str {
        match self {
            Kind::Number => "number",
            Kind::Text => "text",
            Kind::Zone => "zone",
            Kind::Path => "path",
            Kind::Choice => "choice",
        }
    }
}

impl Def {
    /// Where it is changed: "Settings → Install → General → Host"
    pub fn place(&self) -> String {
        String::new()
    }

    /// What the page is told of it. `default` is the one that holds here
    pub fn public(&self, _default: &Plain) -> Object {
        Object::new()
    }
}
