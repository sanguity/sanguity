//! Every setting there is, in the page's order

use std::path::Path;

use pycompat::json::{Int, Object, Value};
use pycompat::number::parse_float;
use pycompat::text::strip;

use crate::settings::checks::{self, Check, Choices, Plain};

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

const ON_OFF: Choices = &[("off", "Off"), ("on", "On")];
const LEVELS: Choices = &[("info", "Info"), ("debug", "Debug"), ("trace", "Trace")];
const SHARING_HTTPS: Choices = &[("off", "Off"), ("builtin", "Built-in certificate")];

const fn text(text: &'static str) -> Plain {
    Plain::Text(std::borrow::Cow::Borrowed(text))
}

macro_rules! settings {
    ($($name:ident = $word:literal { $($field:ident: $value:expr,)* })*) => {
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

            pub fn def(self) -> &'static Def {
                match self {
                    $(Name::$name => {
                        static DEF: Def = Def { name: Name::$name, $($field: $value),* };
                        &DEF
                    })*
                }
            }
        }

        /// Every setting, in the page's order
        pub const DEFS: &[Def] = &[$(Def { name: Name::$name, $($field: $value),* }),*];
    };
}

settings! {
    UploadMaxFileMb = "UPLOAD_MAX_FILE_MB" {
        group: "Uploads",
        section: Section::GenUploads,
        label: "One file",
        unit: "MB",
        help: "nginx takes one file sent of up to 4 GB.",
        kind: Kind::Number,
        default: Plain::Number(4096),
        check: Check::Whole {
            lo: 1,
            hi: 4096,
            what: "One file",
        },
        read: Read::Whole,
        receiver: false,
    }
    UploadMaxTotalMb = "UPLOAD_MAX_TOTAL_MB" {
        group: "Uploads",
        section: Section::GenUploads,
        label: "One upload, unpacked",
        unit: "MB",
        help: "",
        kind: Kind::Number,
        default: Plain::Number(16384),
        check: Check::Whole {
            lo: 1,
            hi: 65536,
            what: "One upload",
        },
        read: Read::Whole,
        receiver: false,
    }
    UploadMaxFiles = "UPLOAD_MAX_FILES" {
        group: "Uploads",
        section: Section::GenUploads,
        label: "Files in one upload",
        unit: "files",
        help: "",
        kind: Kind::Number,
        default: Plain::Number(20000),
        check: Check::Whole {
            lo: 1,
            hi: 100000,
            what: "Files in one upload",
        },
        read: Read::Whole,
        receiver: false,
    }
    UploadMaxZipRatio = "UPLOAD_MAX_ZIP_RATIO" {
        group: "Uploads",
        section: Section::GenUploads,
        label: "A file unpacked from a zip, at most",
        unit: "times its packed size",
        help: "A zip bomb is thousands of times its packed size; real exports are far below 200.",
        kind: Kind::Number,
        default: Plain::Number(200),
        check: Check::Whole {
            lo: 20,
            hi: 2000,
            what: "A file unpacked from a zip",
        },
        read: Read::Whole,
        receiver: false,
    }
    JournalPhotoMaxMb = "JOURNAL_PHOTO_MAX_MB" {
        group: "Uploads",
        section: Section::GenUploads,
        label: "A journal photo",
        unit: "MB",
        help: "nginx takes one photo sent of up to 25 MB.",
        kind: Kind::Number,
        default: Plain::Number(20),
        check: Check::Whole {
            lo: 1,
            hi: 25,
            what: "A journal photo",
        },
        read: Read::Whole,
        receiver: false,
    }
    SyncHours = "SYNC_HOURS" {
        group: "Connected sources",
        section: Section::SecSync,
        label: "Time between a connection's pulls",
        unit: "hours",
        help: "",
        kind: Kind::Number,
        default: Plain::Number(12),
        check: Check::Whole {
            lo: 1,
            hi: 168,
            what: "The time between pulls",
        },
        read: Read::Whole,
        receiver: false,
    }
    SyncMaxResources = "SYNC_MAX_RESOURCES" {
        group: "Connected sources",
        section: Section::SecSync,
        label: "Records one pull fetches",
        unit: "records",
        help: "The rest come next time.",
        kind: Kind::Number,
        default: Plain::Number(20000),
        check: Check::Whole {
            lo: 100,
            hi: 100000,
            what: "Records one pull fetches",
        },
        read: Read::Whole,
        receiver: false,
    }
    SyncMaxAttachmentMb = "SYNC_MAX_ATTACHMENT_MB" {
        group: "Connected sources",
        section: Section::SecSync,
        label: "One attachment, at most",
        unit: "MB",
        help: "The Sync defaults' ceiling: a bigger attachment is left out, with a warning.",
        kind: Kind::Number,
        default: Plain::Number(50),
        check: Check::Whole {
            lo: 1,
            hi: 1024,
            what: "One attachment",
        },
        read: Read::Whole,
        receiver: false,
    }
    ShlMaxMb = "SHL_MAX_MB" {
        group: "Health Links",
        section: Section::GenUploads,
        label: "What one link brings",
        unit: "MB",
        help: "",
        kind: Kind::Number,
        default: Plain::Number(64),
        check: Check::Whole {
            lo: 1,
            hi: 256,
            what: "What one link brings",
        },
        read: Read::Whole,
        receiver: false,
    }
    ShlMaxFiles = "SHL_MAX_FILES" {
        group: "Health Links",
        section: Section::GenUploads,
        label: "Files in one link",
        unit: "files",
        help: "",
        kind: Kind::Number,
        default: Plain::Number(50),
        check: Check::Whole {
            lo: 1,
            hi: 500,
            what: "Files in one link",
        },
        read: Read::Whole,
        receiver: false,
    }
    ConnectTimeout = "CONNECT_TIMEOUT" {
        group: "Connected sources",
        section: Section::SecSync,
        label: "Wait for a connected source's vendor",
        unit: "seconds",
        help: "Each request of a sync, a connection or Test connection gives up after this long.",
        kind: Kind::Number,
        default: Plain::Number(30),
        check: Check::Whole {
            lo: 5,
            hi: 120,
            what: "The wait for a vendor",
        },
        read: Read::Whole,
        receiver: false,
    }
    ShlTimeout = "SHL_TIMEOUT" {
        group: "Health Links",
        section: Section::GenUploads,
        label: "Wait for a Health Link's server",
        unit: "seconds",
        help: "Each request of a pasted Health Link (its manifest, each file) gives up when its server sends \
            nothing for this long, or after four times this in all; the whole link after eight times this.",
        kind: Kind::Number,
        default: Plain::Number(20),
        check: Check::Whole {
            lo: 5,
            hi: 120,
            what: "The wait for each request",
        },
        read: Read::Whole,
        receiver: false,
    }
    OidcTimeout = "OIDC_TIMEOUT" {
        group: "Sign-in provider",
        section: Section::SigninProvider,
        label: "Wait for the sign-in provider",
        unit: "seconds",
        help: "Its discovery document, its keys and each sign-in's token: past this, the sign-in says the provider \
            didn't answer.",
        kind: Kind::Number,
        default: Plain::Number(15),
        check: Check::Whole {
            lo: 5,
            hi: 60,
            what: "The wait for the sign-in provider",
        },
        read: Read::Whole,
        receiver: false,
    }
    NotifyTimeout = "NOTIFY_TIMEOUT" {
        group: "Notifications",
        section: Section::GenNotify,
        label: "Wait for the notification server",
        unit: "seconds",
        help: "Each notification and Send a test; one not answered in time is tried again later.",
        kind: Kind::Number,
        default: Plain::Number(10),
        check: Check::Whole {
            lo: 3,
            hi: 60,
            what: "The wait for the notification server",
        },
        read: Read::Whole,
        receiver: false,
    }
    DirectoryTimeout = "DIRECTORY_TIMEOUT" {
        group: "Provider directory",
        section: Section::Directory,
        label: "Wait for a directory list",
        unit: "seconds",
        help: "How long a list's host may go silent while Update now or the weekly update downloads it.",
        kind: Kind::Number,
        default: Plain::Number(60),
        check: Check::Whole {
            lo: 10,
            hi: 300,
            what: "The wait for a directory list",
        },
        read: Read::Whole,
        receiver: false,
    }
    DownloadTimeout = "DOWNLOAD_TIMEOUT" {
        group: "Text recognition",
        section: Section::GenOcr,
        label: "Wait for a language download",
        unit: "seconds",
        help: "How long tessdata's host may go silent while a language file downloads.",
        kind: Kind::Number,
        default: Plain::Number(60),
        check: Check::Whole {
            lo: 10,
            hi: 300,
            what: "The wait for a language download",
        },
        read: Read::Whole,
        receiver: false,
    }
    HashParallel = "HASH_PARALLEL" {
        group: "Sign-in rules",
        section: Section::SigninRules,
        label: "Password checks at once",
        unit: "at a time",
        help: "Each uses 64 MiB of memory while it runs; more wait their turn.",
        kind: Kind::Number,
        default: Plain::Number(2),
        check: Check::Whole {
            lo: 1,
            hi: 8,
            what: "Password checks at once",
        },
        read: Read::Whole,
        receiver: false,
    }
    ForwardedAllowIps = "FORWARDED_ALLOW_IPS" {
        group: "Host",
        section: Section::GenHost,
        label: "Trusted proxies",
        unit: "",
        help: "Whose forwarded headers (the visitor's address, HTTPS or not) the server believes: addresses or \
            networks, comma-separated, or * where only the proxy can reach the app (as in Sanguity's templates).",
        kind: Kind::Text,
        default: text("127.0.0.1"),
        check: Check::Proxies,
        read: Read::Given,
        receiver: false,
    }
    Tz = "TZ" {
        group: "Phone receiver",
        section: Section::GenPhone,
        label: "Time zone",
        unit: "",
        help: "The receiver's days start at midnight here, for uploads that don't say their own.",
        kind: Kind::Zone,
        default: text("UTC"),
        check: Check::Zone,
        read: Read::Given,
        receiver: true,
    }
    SlotGraceDays = "SLOT_GRACE_DAYS" {
        group: "Phone receiver",
        section: Section::GenPhone,
        label: "Unclaimed data, kept",
        unit: "days",
        help: "Phone data no profile or upload secret names is deleted this long after it's first found.",
        kind: Kind::Number,
        default: Plain::Number(7),
        check: Check::Whole {
            lo: 1,
            hi: 365,
            what: "Unclaimed data's days",
        },
        read: Read::Days,
        receiver: true,
    }
    ReceiverTrustedProxies = "RECEIVER_TRUSTED_PROXIES" {
        group: "Phone receiver",
        section: Section::GenPhone,
        label: "Receiver's trusted proxies",
        unit: "",
        help: "Only if the phones upload through your own reverse proxy: its address or network as the receiver \
            sees it, comma-separated. The receiver then counts bad uploads by the address the proxy names, so a \
            stranger's hold up only the stranger. None: by the address each upload comes from.",
        kind: Kind::Text,
        default: text(""),
        check: Check::Published(&checks::RECEIVER),
        read: Read::Given,
        receiver: true,
    }
    RestoreKeepDays = "RESTORE_KEEP_DAYS" {
        group: "Backups",
        section: Section::Backups,
        label: "What a restore replaced, kept",
        unit: "days",
        help: "Deleted this long after the restore, here and by the receiver.",
        kind: Kind::Number,
        default: Plain::Number(30),
        check: Check::Whole {
            lo: 1,
            hi: 3650,
            what: "What a restore replaced",
        },
        read: Read::Days,
        receiver: true,
    }
    UrlBase = "URL_BASE" {
        group: "Address",
        section: Section::GenHost,
        label: "URL base",
        unit: "",
        help: "Serve Sanguity under a path of your domain, such as /sanguity, behind a reverse proxy. The released \
            image's nginx takes that path as it is or with it taken off; a checkout install's (compose.yaml) \
            needs the proxy to take it off, else every page is a 404; built-in HTTPS serves under it itself. \
            Every page, address the app gives out and cookie uses it, and the image's nginx and built-in HTTPS \
            send / there. A host name of its own is still best: pages of other apps on the same host share its \
            origin. Changing it signs everyone out (its cookies are named for it). Empty: at the address's root.",
        kind: Kind::Text,
        default: text(""),
        check: Check::UrlBase,
        read: Read::Given,
        receiver: false,
    }
    HttpsCert = "HTTPS_CERT" {
        group: "Built-in HTTPS",
        section: Section::GenHost,
        label: "Certificate file",
        unit: "",
        help: "A PEM certificate (with its chain) in the data folder, such as tls/cert.pem: with its key, Sanguity \
            also serves HTTPS itself on its own port, so passkeys and installing the app work without a reverse \
            proxy. Checked before it's saved.",
        kind: Kind::Path,
        default: text(""),
        check: Check::DataFile("The certificate"),
        read: Read::Given,
        receiver: false,
    }
    HttpsKey = "HTTPS_KEY" {
        group: "Built-in HTTPS",
        section: Section::GenHost,
        label: "Key file",
        unit: "",
        help: "The certificate's private key (PEM, without a passphrase), in the data folder, such as tls/key.pem.",
        kind: Kind::Path,
        default: text(""),
        check: Check::DataFile("The key"),
        read: Read::Given,
        receiver: false,
    }
    HttpsPort = "HTTPS_PORT" {
        group: "Built-in HTTPS",
        section: Section::GenHost,
        label: "HTTPS port",
        unit: "",
        help: "Where HTTPS is served inside the app's container: publish this port from it to reach it.",
        kind: Kind::Number,
        default: Plain::Number(8443),
        check: Check::Whole {
            lo: 1024,
            hi: 65535,
            what: "The HTTPS port",
        },
        read: Read::Whole,
        receiver: false,
    }
    HttpsHsts = "HTTPS_HSTS" {
        group: "Built-in HTTPS",
        section: Section::GenHost,
        label: "HSTS",
        unit: "",
        help: "Built-in HTTPS sends Strict-Transport-Security: a browser that has visited it then uses only HTTPS \
            for this whole host name for a year, whatever the port, so the plain-http port on that name (and any \
            other app served over plain http on it) stops working in that browser, and turning this off doesn't \
            undo it there. Behind a reverse proxy that serves HTTPS, send HSTS from the proxy instead.",
        kind: Kind::Choice,
        default: text("off"),
        check: Check::OneOf(ON_OFF, "HSTS"),
        read: Read::Given,
        receiver: false,
    }
    LogLevel = "LOG_LEVEL" {
        group: "Logging",
        section: Section::Logging,
        label: "Log level",
        unit: "",
        help: "How much the app writes to its own log. Debug adds each request's method, route and status; Trace \
            also each outside contact's host and the names of a request's query fields. Never a record's \
            contents, a profile's or a person's name, a value typed in, a password or a token, at any level; the \
            security lines (sign-ins, refused access) do name the account's username.",
        kind: Kind::Choice,
        default: text("info"),
        check: Check::OneOf(LEVELS, "The log level"),
        read: Read::Given,
        receiver: false,
    }
    OutboundProxy = "OUTBOUND_PROXY" {
        group: "Outbound proxy",
        section: Section::Outside,
        label: "Proxy",
        unit: "",
        help: "Every outside connection (Health Links, the sign-in provider, notifications, downloads) through this \
            HTTP or SOCKS5 proxy, such as http://proxy.lan:3128 or socks5://10.0.0.2:1080. The hosts allowed and \
            their checks stay as they are; a blocked name still is, but an address block can't apply to a name \
            the proxy looks up. Health Links are the exception: the server looks up a link's host itself, to \
            check it's a public address, then connects to that address through the proxy. Empty: none.",
        kind: Kind::Text,
        default: text(""),
        check: Check::Proxy,
        read: Read::Given,
        receiver: false,
    }
    OutboundProxyUser = "OUTBOUND_PROXY_USER" {
        group: "Outbound proxy",
        section: Section::Outside,
        label: "Proxy username",
        unit: "",
        help: "Only if the proxy asks for one. Its password is set on its own, and never shown.",
        kind: Kind::Text,
        default: text(""),
        check: Check::ProxyUser,
        read: Read::Given,
        receiver: false,
    }
    OutboundProxyBypass = "OUTBOUND_PROXY_BYPASS" {
        group: "Outbound proxy",
        section: Section::Outside,
        label: "Reached without the proxy",
        unit: "",
        help: "Names (.example.org for every name under it), addresses and networks, comma-separated. Local \
            addresses (this network's, localhost, .local, .lan, .internal) always are.",
        kind: Kind::Text,
        default: text(""),
        check: Check::Bypass,
        read: Read::Given,
        receiver: false,
    }
    SharingPort = "SHARING_PORT" {
        group: "Sharing port",
        section: Section::GenSharing,
        label: "Sharing port",
        unit: "",
        help: "Only share links and calendar feeds you mark for the internet answer on this port; the sign-in page, \
            Settings and the rest of the app don't. Publish it from the app's container, then point your tunnel \
            or reverse proxy at it. Use 8444 in a container: it's the port every template can publish. Empty: \
            off.",
        kind: Kind::Number,
        default: text(""),
        check: Check::Port {
            lo: 1024,
            hi: 65535,
            what: "The sharing port",
        },
        read: Read::Given,
        receiver: false,
    }
    SharingAddress = "SHARING_ADDRESS" {
        group: "Sharing port",
        section: Section::GenSharing,
        label: "Sharing address",
        unit: "",
        help: "The address people open those links at, such as https://share.example.org: your tunnel's or reverse \
            proxy's, which passes requests on to the sharing port. https:// only, unless it's on your own \
            network. Needed while the port is set.",
        kind: Kind::Text,
        default: text(""),
        check: Check::SharingAddress,
        read: Read::Given,
        receiver: false,
    }
    SharingTls = "SHARING_TLS" {
        group: "Sharing port",
        section: Section::GenSharing,
        label: "Sharing port's HTTPS",
        unit: "",
        help: "Off: the tunnel or reverse proxy in front serves HTTPS and passes plain HTTP on to the port. \
            Built-in certificate: the port serves HTTPS itself, with built-in HTTPS's certificate (under Host), \
            which has to name the sharing address.",
        kind: Kind::Choice,
        default: text("off"),
        check: Check::OneOf(SHARING_HTTPS, "The sharing port's HTTPS"),
        read: Read::Given,
        receiver: false,
    }
    SharingTrustedProxies = "SHARING_TRUSTED_PROXIES" {
        group: "Sharing port",
        section: Section::GenSharing,
        label: "Sharing port's trusted proxies",
        unit: "",
        help: "Only if a reverse proxy or tunnel passes requests on to the sharing port: its address or network as \
            the app sees it, comma-separated. A visitor is then counted by the address the proxy names, so a \
            stranger's tries hold up only the stranger. Never every address, nor a network wider than /8 for \
            IPv4 or /29 for IPv6 (a private IPv6 one, inside fc00::/7, at any width). None: by the address each \
            request comes from.",
        kind: Kind::Text,
        default: text(""),
        check: Check::Published(&checks::SHARING),
        read: Read::Given,
        receiver: false,
    }
}

/// The templates of Sanguity's own, under which nothing but the app's own nginx reaches it
const TEMPLATES: [&str; 6] = [
    "compose", "release", "truenas", "casaos", "unraid", "allinone",
];

/// The trusted proxies' default where `SANGUITY_DEPLOYMENT` is `kind`: `*` under one of Sanguity's templates, else this
/// machine's own
pub fn proxy_default(kind: &str) -> Plain {
    let kind = pycompat::text::lower(strip(kind));
    text(if TEMPLATES.contains(&kind.as_str()) {
        "*"
    } else {
        "127.0.0.1"
    })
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
        format!("Settings → Install → {}", self.section.place())
    }

    /// What the page is told of it. `default` is the one that holds here
    pub fn public(&self, default: &Plain) -> Object {
        let word = |word: &str| Value::Str(word.to_owned());
        let number = |n| Value::Int(Int::Small(n));
        let mut told = Object::from([
            ("name", word(self.name.as_str())),
            ("group", word(self.group)),
            ("section", word(self.section.id())),
            ("label", word(self.label)),
            ("unit", word(self.unit)),
            ("help", word(self.help)),
            ("kind", word(self.kind.as_str())),
            ("default", default.to_json()),
        ]);
        if let Some((lo, hi)) = self.check.bounds() {
            told.insert("min", number(lo));
            told.insert("max", number(hi));
        }
        if let Some(choices) = self.check.choices() {
            let choices = choices.iter().map(|(value, label)| (*value, word(label)));
            told.insert("choices", Value::Object(choices.collect()));
        }
        told
    }

    /// The value a variable's text stands for; None where it is none the setting takes
    pub(crate) fn taken_from(&self, text: &str, data: &Path) -> Option<Plain> {
        let value = match self.read {
            Read::Whole => Value::Float(whole_number(text)?),
            Read::Days => Value::Float(parse_float(text).filter(|n| (0.0..1e6).contains(n))?),
            // 0.4.2 reads these by the check itself
            Read::Given => {
                let value = Value::Str(text.to_owned());
                self.check.check(&value, data).ok()?.to_json()
            }
        };
        self.check.check(&value, data).ok()
    }
}

/// `int(text)`, as the nearest float: exact for any number a setting or a port can be
pub(crate) fn whole_number(text: &str) -> Option<f64> {
    let text = strip(text);
    let digits = text.strip_prefix(['+', '-']).unwrap_or(text);
    // Python reads no whole number of more digits
    let is_whole = digits.chars().filter(|c| *c != '_').count() <= 4300
        && digits
            .split('_')
            .all(|part| !part.is_empty() && part.chars().all(pycompat::text::is_word));
    // of word characters alone, what a float is written with besides digits is an exponent, "inf" and "nan"
    (is_whole && !digits.contains(|c: char| c.is_ascii_alphabetic()))
        .then(|| parse_float(text))
        .flatten()
}
