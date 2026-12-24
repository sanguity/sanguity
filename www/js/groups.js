/* Sanguity · the groups of the pages with a sidebar (#266), in one list (#273): each page's sidebar (sidebar.js) is
   drawn from its own (Sources, the Profile page, Settings), and the command palette (palette.js) searches all of them from every
   page. Loaded on every page with the top bar, before nav.js (#399) and the page's own script.

   SG_PAGES[name] is {page: its file, title, icon, profile: true for a page about the profile chosen (its addresses
   carry ?profile=), words (as a group's, below), groups}. Each group is what sideNav() takes, {id, title, icon, part,
   has: [the ids of its parts], …}, with what the page's own script reads (needs: the role on the profile shown it's
   for, on Sources and the Profile page, and the Profile page's and Settings' why; who: "profile" for a group of the
   profile's settings, its scope said over it (#1166: the Profile page's, Settings' This person before); a hint, what the group is, said under the title after
   whose settings these are, "Just for you: …"; admin: true for admins only, Settings' Install, #991),
   and for the palette:
   - words: what else someone might type for it ("password" for Sign-in and security), in lower case;
   - place: words for where it is, shown nowhere, that a search takes as its place's name (#991: "account" for You's
     Sign-in and security, the Account page's before, so "account password" still finds Password first);
   - finds: its parts that are worth going to by name, [title as the part's heading says it, its id, words, and the
     role it needs, if its group doesn't: Tabs, #423]. The palette goes to page#id, which opens the group and scrolls
     to the part.
   A group with demo: false is left out in demo mode (its routes aren't served there), as cs: true is while connected
   sources are off.
   A group with rest: true (Settings' More: the sections no other group names) isn't searched; one with cs: true is
   connected sources' (#1096), listed and searched only while they're on (sgConnected), as are the parts in a group's
   csHas (#1153); Install's Connected sources is one too (#1442), whose switch then stays for the visit it's turned
   off in.

   The icons (#399): one per place, the same wherever it's shown (the top bar and its menus, a phone's tab bar, the
   sidebars, the palette), and none for two places. A page's and a group's are theirs below; the records tabs' and the
   top bar's own are SG_ICON's, with a part's that's worth an icon of its own. sgIcon(key) gives any of them: "labs" (a
   tab), "add" (the bar's), "sources" (a page), "sources/upload" (a group, or a part: its own, else its group's).
   Loaded before nav.js, which draws the bar with them. Plain script; all files share one scope. */
"use strict";
/* connected sources (#1096): experimental, off unless an admin turns them on (Settings → Install → Connected sources,
   #1153). The one rule every page asks, from /api/me (its connected_sources, a plain true or false): off,
   nothing of theirs is offered (the cs groups, Add's Connect, the guide's way, the Overview's and Sources' notes) */
const sgConnected = me => !!(me && me.connected_sources);
/* (household 4, #1669) the profiles left off Household, from its stored household.left: a list as it is; null (not chosen) the demo profile, which Household leaves off till it's ticked, and none in demo mode (household.build's rule) */
const sgHouseholdLeft = (value, me) => Array.isArray(value) ? value : me && me.demo ? [] : ((me && me.profiles) || []).filter(p => p.demo).map(p => p.id);
const SG_ICON = {
  overview: "layout-grid", health: "activity", medications: "pill-bottle", timeline: "chart-gantt", documents: "files", words: "book-open-text", labs: "test-tube-diagonal", costs: "banknote",
  more: "ellipsis",
  search: "search", add: "plus", you: "circle-user", guide: "compass", theme: "sun-moon", logout: "log-out",
  dose: "pill", medadd: "clipboard", journal: "notebook", reading: "gauge", fuadd: "list-todo", rqadd: "mail", docadd: "file-plus",   // Add's Today (#1092: Add a medication its own; #1138: a follow-up its own, check is a menu's tick); Records' Document (documents 2, #1400)
  family: "users",   // the palette's Family history and Add a relative (#1134)
  "settings/directory": "book-user",   // Install's Provider directory, in Connected sources since #1153
  "sharing/sec-tabs": "pencil",   // Edit tabs… (the profile menu, More) and the palette's Tabs
  "sharing/newProfile": "user-plus",   // New profile
  household: "house",   // Household's page (household 3, #1669)
  help: "circle-question-mark",   // Help's page (#1689)
};
function sgIcon(key) {
  if (SG_ICON[key]) return SG_ICON[key];
  const [name, id] = key.split("/"), P = SG_PAGES[name];
  if (!P) return "file-text";
  const g = id && (P.groups.find(x => x.id === id) || P.groups.find(x => x.has.includes(id) || (x.finds || []).some(f => f[1] === id)));
  return (g || P).icon;
}
const SG_PAGES = {
  sources: {page: "sources.html", title: "Sources", demo: false, icon: "database", profile: true, words: "import add records bring in", groups: [
    {id: "overview", title: "All sources", icon: "layout-list", has: ["srcOverview", "srcLatest"],   // #283; not "Overview", the records tab's name (#1273: its id kept, so sources.html#overview opens it)
     words: "sources connections where records come from fix sign in again"},   // (#528: a connection's)
    // (needs-a-look 1) a group of its own, second: the first is the page's default, and on a phone All sources is the
    // hub that leads to every group; no part, as All sources has none
    {id: "waiting", title: "Waiting for you", icon: "inbox", has: ["waiting"], needs: "editor",
     words: "waiting for you review cancel import fix sign in again needs a look possibly the same duplicate duplicates result payment two payments counted once dates can't be right the date is right your answers ask again visit visits twice appointment merge unit units convert keep apart same unit another test chart yes part of it not this claim it paid no claim"},
    {id: "portals", title: "Portals and health plans", icon: "plug", part: "Connected", has: ["mine"], needs: "editor", cs: true,   // the ways in: owners' and editors' (#401)
     words: "connect portal patient health plan insurance fhir sync epic mychart oracle cerner find hospital clinic " +
       "sync now pull again sign in again reconnect disconnect what it pulls use server defaults fetch anyway name city state"},   // (#515: the vendors' and portals' names; #528: a connection's)
    {id: "phone", title: "Phone and watch", icon: "watch", part: "Connected", has: ["watch", "cycle"], needs: "editor",   // cycle tracking (#183)
     words: "health connect android watch phone steps sleep iphone apple health auto export upload address header key make new secret qr code",
     finds: [["Cycle tracking", "cycle", "period menstrual turn off stop delete data"]]},   // (#495: an iPhone's words; #499: its danger zone's)
    {id: "upload", title: "Upload files", icon: "upload", part: "One-off", has: ["importer"], needs: "editor", words: "import zip folder files export takeout pdf lab report quest labcorp payments bank card hsa ofx qfx qif firefly budget"},
    {id: "documents", title: "Add documents", icon: "file-up", part: "One-off", has: ["srcDocs"], needs: "editor",   // Add documents and Scan pages, as the Documents tab's (doc-add.js, #1862)
     words: "add documents document pdf photo photos picture jpeg png scan pages camera paper letter report one pdf"},
    {id: "manual", title: "Type records in", icon: "keyboard", part: "One-off", has: ["typeIn"], needs: "editor",
     words: "manual enter lab result home reading blood pressure weight payment cost"},
    {id: "link", title: "Paste a Health Link", icon: "link", part: "One-off", has: ["healthLink"], needs: "editor", words: "smart health link shl qr code experimental"},
    {id: "history", title: "Import history", icon: "history", part: "History", has: ["history"], words: "imports undo remove what it brought upload uploads"},
  ]},
  /* (#1166, the owner's decision) the profile's own page, "<name>'s profile" in the profile menu: About (the person;
     Settings' This person's before, who: "profile", their settings this profile's, said so over them as Settings
     did), Dashboard and labs (Settings' too), then Sharing (who has access, and every way its records go out). Each
     group is found by its old place's name too (place: "settings", "sharing") */
  sharing: {page: "sharing.html", title: "Profile", icon: "square-user", profile: true, words: "profile person this person share sharing who sees", groups: [
    {id: "about", title: "About this person", icon: "user", part: "About", who: "profile", place: "settings", has: ["about", "targets"],   // #194, #234; on Sharing before #267
     finds: [["Birth date, sex and height", "about", "age birthday date of birth dob born child baby due date growth tall cm inches maximum heart rate measured bpm early add blood type group abo rh emergency contacts ice phone number relationship optional"], ["Targets of your own", "targets", "goals add a target"]]},   // (an emergency contact's fields, #524)
    {id: "insurance", title: "Insurance cards", icon: "wallet-cards", part: "About", who: "profile", place: "settings", has: ["insurance"],   // #1137
     words: "health plan insurer member id group number card photo front back phone add change take off show at the desk read",   // (#1168)
     finds: [["Remove a plan", "insurance", "delete"]]},   // (its own: in the group's words, "remove member" found it before Who has access, #510)
    {id: "emergency", title: "Emergency card", icon: "id-card", part: "About", place: "sharing", has: ["emergency"],   // #1126 (emergency.js)
     words: "emergency ice in case of emergency wallet card lock screen image phone allergies blood type contacts medications print printable pdf png download ambulance paramedic " +
       // (#1162) the editor's: a suggestion's Use, Save the card, its fields, a line of your own for each section, the print's;
       // (#1697) Add a section, a section's Rename
       "use suggestion save full legal name preferred language hospital organ donor weight line own critical alerts current conditions care team devices implants insurance key documents format paper size letter a4 qr code fold add section heading rename",
     // the card's own date of birth, a copy of About this person's: that comes first (palette.js later); (#1697) Add a
     // section, for editors and owners
     finds: [["Date of birth", "emergency", "born dob age", null, "about"], ["Add a section", "emergency", "section of your own heading rename remove", "editor"]]},
    {id: "milestones", title: "Milestones", icon: "flag", part: "About", who: "profile", place: "settings", has: ["sec-milestones"], words: "diagnosis surgery treatment named dates"},
    {id: "profile", title: "Rename or delete", icon: "user-pen", part: "About", who: "profile", place: "settings", has: ["profileCard"], needs: "owner",   // on Sharing before #402
     why: "Only a profile's owners can rename or delete it.", words: "profile name rename change delete remove", finds: [["Delete this profile", "profileCard", "remove erase"]]},
    // sec-summary (#186) is set on Sharing → Visit summary (#402): kept out of sight, for Start from a condition.
    // (#1165) a section per tab it changes, named by it (refill 5: Medications): Workouts (#43, its own group from #409) is Body and activity's
    {id: "dashboard", title: "Dashboard", icon: "layout-dashboard", part: "Dashboard and labs", who: "profile", place: "settings", has: ["sec-overview", "sec-trends", "sec-health", "sec-costs", "sec-meds", "sec-tabs", "sec-summary"],
     finds: [["Overview tiles", "sec-overview", "key labs home readings start from a condition choose conditions preset use most measured add"], ["Tabs", "sec-tabs", "edit order hide show", "editor"],
       ["Labs", "sec-trends", "lab charts labs selected at first saved views add view no default"],
       ["Body and activity", "sec-health", "workouts visits exercise title contains count"], ["Costs", "sec-costs", "tax year starts month report payments files care categories words forget"],
       ["Medications", "sec-meds", "supply running low days before ends say refill count"]]},
    {id: "labs", title: "Labs and ranges", icon: "ruler", part: "Dashboard and labs", who: "profile", place: "settings", has: ["sec-names", "labmatches", "sec-ranges"], words: "reference ranges normal high low add",
     finds: [["Names", "sec-names", "name nicknames rename lab names result sources records shown"],   // ("name": a field "Name" here finds it before General's "Name of this server", #524)
       ["Lab name matches", "labmatches", "same test match matched charted with keep separate own test move results add change remove forget aliases import results " +
        "mapping server install admin"]]},   // Names on Dashboard before #402; matches #1097, with Install's for every profile (#1114)
    // (#1401, documents 3) the profile's tags for its documents (doc-tags.js)
    {id: "doctags", title: "Document tags", icon: "tags", part: "Dashboard and labs", who: "profile", has: ["doctags"], words: "documents tag tags label colour color rename delete insurance dental"},
    // (#1402, documents 4) the profile's rules for filing its documents (doc-rules.js)
    {id: "docrules", title: "Document rules", icon: "list-filter", part: "Dashboard and labs", who: "profile", has: ["docrules"],
     words: "documents rule rules filing file automatic when text file name words phrase any all add tags set kind from look in has apply existing move up down edit new delete on off"},
     // ("set": its form's Set Kind finds it first; its Set From is "set" to the palette, which passes over "from", so the
     // Settings page comes first, then this. No part of its own titled with "from" or "kind": Install's Outside
     // connections has fields From and Kind, which then found it first, #524)
    {id: "people", title: "People", icon: "users", part: "Sharing", place: "sharing", has: ["people"],
     words: "share who has access invite account owner editor viewer role leave profile family caregiver carer",
     finds: [["Who has access", "people", "members remove person someone make change role editor viewer owner ownership transfer add give share with stop sharing"],
       ["Sharing", "people", "who sees access"]]},   // (#1166: the Sharing page before, its part now, from its first group: #423, at once)   // (#510: what's done to one, on its own: in the group's, "remove account" and "make owner" found it before Admin's Accounts)
    {id: "links", title: "Share links", icon: "send", part: "Sharing", place: "sharing", has: ["links"], needs: "owner", why: "Share links are made by a profile's owners.",
     words: "share link doctor clinician provider send revoke expire remove delete new create make qr code name they'll see whose person"},   // (#510: revoking one)
    {id: "calendar", title: "Calendar feed", icon: "calendar", part: "Sharing", place: "sharing", has: ["calendar"], words: "ics subscribe appointments calendar create make turn off stop get new address what each event says minimal full"},
    {id: "summary", title: "Visit summary", icon: "file-text", part: "Sharing", place: "sharing", has: ["summaryIntro", "build", "preview", "sumTicked"],   // sumTicked: from Settings → Dashboard (#402)
     words: "doctor appointment print pdf download questions notes prepare changes since another lab trend", finds: [["Measures ticked at first", "sumTicked", "home readings watch"],
       ["Questions and notes for this visit", "sumPrep", "prepare ask add question note only me shared since last pull journal result follow-up"]]},   // (#1668, visit-prep 5: its Add a question and Add a note found here, #524; visit-prep 6: its Add from since the last visit)
    {id: "export", title: "Export everything", icon: "download", part: "Sharing", place: "sharing", has: ["export"], needs: "editor", why: "A profile's owners and editors can export it.",
     words: "download backup zip copy my records"},
    {id: "activity", title: "Activity", icon: "scroll-text", part: "Sharing", place: "sharing", has: ["activity"], needs: "owner", why: "A profile's activity is for its owners.",
     words: "log who opened viewed changes audit"},
  ]},
  /* Settings (#991): You (the Account page's two groups, and Display) and Install (the Admin page's groups, for admins
     only), General first (#998); This person, the profile shown, is its Profile page's (#1166) */
  settings: {page: "settings.html", title: "Settings", icon: "sliders-horizontal", profile: true, words: "preferences options", groups: [
    // You: the Account page's groups (#169: account.js, and pwa.js's two cards), then Display
    {id: "security", title: "Sign-in and security", demo: false, icon: "lock", part: "You", hint: "how you sign in, and where you're signed in now.", place: "account",
     has: ["password", "twofa", "passkeys", "oidc", "sessions"],
     finds: [["Password", "password", "change new reset forgot passphrase current repeat"], ["Two-factor sign-in", "twofa", "2fa authenticator app code totp turn on off recovery make new disable enable reset lost phone qr scan"],
       ["Passkeys", "passkeys", "security key fingerprint face add rename remove delete"],
       ["Sign-in provider", "oidc", "oidc single sign-on sso link unlink identity authentik keycloak authelia google"], ["Where you're signed in", "sessions", "sessions devices sign out log out logout everywhere other"]]},   // (#502: what's done there; #519: logout)
    {id: "device", title: "This device", icon: "smartphone", part: "You", hint: "Sanguity on the device you're using now, as an app and offline.", place: "account",
     has: ["installApp", "offlineRecords"],
     finds: [["Install on this device", "installApp", "app home screen"], ["Offline records on this device", "offlineRecords", "offline without a connection"]]},
    // (#1130) shown once the server has a notification server: this person's, per profile they can see
    {id: "notifications", title: "Notifications", demo: false, icon: "bell", part: "You", hint: "new records and dose reminders, sent to this server's own notification server.",
     has: ["notify"], words: "notify push ntfy alert new records results dose reminders medication turn on off topic subscribe make a new test"},
    {id: "display", title: "Display", icon: "monitor", part: "You", has: ["sec-appearance", "sec-dates", "sec-household", "sec-units"],
      finds: [["Appearance", "sec-appearance", "default use browser tone warm cool neutrals in range results blue wash band grey gray green"],   // (not "theme": the theme is your menu's Dark or Light mode, #410; In-range results, #1108; the tone, #1316)
        ["Text size", "sec-appearance", "bigger larger zoom font text size small read"],   // (#1688) found by its own name in the palette too
        ["Dates and times", "sec-dates", "time zone date format"],
        ["Start on Household", "sec-household", "household family everyone today profiles left off choose shown listed sign in open first page"],
        ["Units", "sec-units", "metric imperial mmol mg kg lb pounds kilograms weight temperature celsius fahrenheit height cm inches lab tests"],
        // (#1166) its rows' own, found here before what the profile's page holds of them (Lab name matches, a height)
        ["Units of lab tests", "sec-units", "lab results"], ["Units of height", "sec-units", "tall"]]},
    // (#1118) the diagnostic report, to attach to an issue on GitHub (report.js)
    {id: "report", title: "Report a problem", icon: "bug", part: "You", hint: "how this server and this browser are set up, to attach to an issue on GitHub. Nothing is sent from here.",
     has: ["report"], words: "bug issue github diagnostic report problem error support version browser help make download copy open"},
    // Install: the Admin page's groups (#167: admin.js, admin-sources.js, admin-backups.js, outside.js, activity.js),
    // admins only. General (#998) first: the server's own settings, each of its sections (#1000-#1005) a part in its has
    {id: "general", title: "General", icon: "wrench", part: "Install", admin: true, has: ["gen-instance", "gen-host", "gen-sharing", "gen-phone", "gen-notify", "gen-uploads", "gen-ocr", "gen-demo"], place: "admin",
     words: "server install configuration restart now applies after a restart waits",   // (#1173) Install's bar
     // (#1173) the restart settings' words, the old section's (#1121, #1159; its rows' labels, #524) each with the section its setting is in now
     finds: [["This server", "gen-instance", "name save instance title update check new version release github defaults new people time zone date format units"],   // (#1159)
       ["Name of this server", "gen-instance", "instance title"],   // (#1166: its row's own, found before the profile's page's Lab name matches)
       ["Host", "gen-host", "public addresses origins reverse proxy domain url passkey names published web port forwarded request " +
        "taken from the environment env once got trusted proxies url base path address certificate key file built-in https port hsts strict transport security"],   // (#1158: what the first start took, its Got it; #1177 HSTS)
       // (#1339) the sharing port; each of its rows' labels its own (#524), found here first
       ["Sharing port", "gen-sharing", "sharing port internet outside tunnel publish published"],
       ["Sharing address", "gen-sharing", "domain"],
       ["Sharing port's HTTPS", "gen-sharing", "tls"],
       ["Sharing port's trusted proxies", "gen-sharing", "forwarded"],
       ["Phone receiver", "gen-phone", "upload address watch scale health connect receiver port time zone unclaimed data kept days restore replaced trusted proxies reverse proxy bad signatures"],
       ["Notifications", "gen-notify", "notification server ntfy topic push access token test send timeout wait"],   // (#1130)
       // ("ones", so "one" is found but "one-time password" stays Accounts', #502)
       ["Uploads and Health Links", "gen-uploads", "upload limits file size files ones most unpacked zip ratio journal photo health links what one link brings each request wait server timeout"],
       ["Text recognition", "gen-ocr", "ocr tesseract scanned documents scans searchable search text languages language file traineddata import download tessdata timeout wait"],   // (#1129)
       ["Demo profile", "gen-demo", "demo sample example fictional made-up look around try add remove demo"]]},   // (#1101)
    // (#1119, the owner's decision) Accounts and sign-in: People, then Sign-in rules and Sign-in provider (General's
    // before), found by their words as there
    {id: "accounts", title: "Accounts and sign-in", icon: "user-cog", part: "Install", admin: true, has: ["users", "signin-rules", "signin-provider"], place: "admin",
     words: "users new create add account reset password one-time temporary remove delete disable enable make admin " +
       "owner ownerless profile without an turn off sign-in admin someone people",   // (#495, #499, #502: what's done to an account; #506: Make owner, under the list; #515: enable)
     finds: [   // (each of its rows' labels finds it, #524; "onetime", not "one-time": a word typed is found at a word's start, so it's
       // still found by "one-time", but not whole, so "one-time password" finds the group first, where one is made, #502)
       ["Sign-in rules", "signin-rules", "security sign-in lasts session length days hours with second factor without idle when unused sign out " +
        "who may create profiles admins only shortest password length characters two factor onetime temporary time works fresh " +
        "check minutes secure cookie https password checks at once hash parallel"],   // (#1158: the Secure sign-in cookie a row of its own)
       ["Wrong tries before a wait", "signin-rules", "password throttle attempts one account from place address any anywhere"],   // (an entry of its own: "create account" is People's)
       ["Require two-factor sign-in", "signin-rules", "2fa everyone"],   // (#1001; #528: "require 2fa")
       ["Sign-in provider", "signin-provider", "oidc openid connect single sign-on sso issuer client id secret redirect uri scopes acr " +
        "that counts as two factors button's name authentik keycloak authelia google test connection sign in with oidc only passwords off timeout wait"]]},   // (#1109)
    // (#1153, the owner's decision) Backups: the backups themselves, then where they're kept and the key (General →
    // Backups and logging's before); Logs and activity: how long activity is kept and where the logs are read (the
    // same's), then Install activity; one Connected sources group, its switch first (General → Experimental's), the
    // rest of it (csHas) only while they're on, the group itself only if they're on at load (cs, #1442); About last. Each found by its words as before
    {id: "backups", title: "Backups", icon: "archive", part: "Install", admin: true, has: ["backups", "offsite", "bk-files"], place: "admin", words: "backup restore back up now make check show all fewer " +
      "schedule how often daily weekly off keep newest many oldest replaced delete now before-restore what a restore replaced kept days",   // #200 (#595: Restore's; #532: its schedule's; and each field's and segmented control's label finds its place)
     finds: [["Off-site copies", "offsite", "off-site offsite copies copy s3 s3-compatible storage backblaze b2 cloudflare r2 amazon wasabi minio webdav nextcloud owncloud nas " +   // (#156) each label's words
       "not set up set up off-site copies send the newest now change where how often and how long new recovery phrase turn off check bring back " +
       "delete show all fewer size sent checked good not good next attention paused address region bucket folder within it addressing path " +
       "virtual host access key id secret key permissions make the recovery phrase print recovery sheet download as text word " +   // (not “test connection”: a source's and the sign-in provider's, #506; the dialog's is never on the page)
       "confirm key file keep every backup once a day once a week daily weekly monthly who deletes old copies my storage does sanguity lock " +
       "each copy for days object lock check a copy by downloading and test-restoring it never upload speed limit kb/s start sending save"],
     ["Folder and key", "bk-files", "backups and logging folder encryption key file keys where kept mounted"]]},
    {id: "logs", title: "Logs and activity", icon: "logs", part: "Install", admin: true, has: ["logging", "installLog"], place: "admin",
     words: "install activity log sign-ins failed audit",   // (Install activity's, the group's own title before; its card's now)
     finds: [["Logging", "logging", "backups and logs log output docker security activity kept days how long delete older log level debug trace"]]},
    {id: "connected", title: "Connected sources (experimental)", icon: "app-window", part: "Install", admin: true, has: ["cs-switch", "admin", "sec-sync", "directory"],
     csHas: ["admin", "sec-sync", "directory"], cs: true, place: "admin",
     finds: [["On or off", "cs-switch", "experimental connected sources portals health plans fhir epic mychart sync find your provider turn on off"],   // (#1096)
       ["Connected-source apps", "admin", "set up a source client portal app test connection change remove delete waiting for review done id secret issuer vendor epic mychart oracle cerner " +
        "new return address redirect uri sandbox use add another notes name people see fhir base how signs scopes ask"],   // (#506: a source's buttons; #510: its form's; #515: delete; #519: its return address)
       ["Sync defaults", "sec-sync", "attachments time between pulls connection connections records one pull fetches attachment at most wait connected vendor timeout"],
       ["Provider directory", "directory", "providers epic oracle cerner hospitals lists add the update now download keep them up to date weekly wait timeout"]]},
    {id: "outside", title: "Outside connections", icon: "globe", part: "Install", admin: true, has: ["outside"], place: "admin", words: "network internet block host proxy socks test reachability switch no outside connections log history clear " +
       "save username password reached without kind filter"},   // (#1167: the proxy's fields, and what bypasses it)
    {id: "install-about", title: "About", icon: "info", part: "Install", admin: true, has: ["install-about"], place: "admin",
     words: "version release releases what's new schema database deployed deployment truenas unraid casaos docker folders runs as user uid gid configuration limits upload size zip journal photo sync timeout health links " +
        "server internal port bind secure session cookie"},   // (#1004; Host's and Security's before, #1119)
    {id: "more", title: "More", icon: "folder", has: [], rest: true},   // a section no group names yet
  ]},
};
