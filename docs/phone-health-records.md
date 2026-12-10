# Hospital records through the phone: Apple Health Records and Health Connect

**Status: research, nothing built.** Read in November 2026. The iPhone prototype is #1248. This is a second way to
get live hospital records, beside connected sources ([connected-sources-oauth.md](connected-sources-oauth.md)). The
phone's platform connects to the hospital, and Sanguity reads what lands on the phone. So nobody registers an app
with Epic or any other vendor, and the install needs no public return address.

A claim marked *(unverified)* comes from a third party, from an inference, or from nowhere. Check it before relying
on it.

## Summary

| | Apple Health Records (iPhone) | Health Connect medical records (Android) |
|---|---|---|
| Connects to hospitals itself | Yes: the Health app, in the US, Canada and the UK | No. Apps must write records into it, and almost none do |
| A third-party app can read the records | Yes, raw FHIR JSON, with the person's permission per category | Yes, raw FHIR JSON, with the source app and provider |
| Reads in the background | Yes, per Apple's WWDC18 session *(to test on a device)* | Yes, with the background-read permission |
| An existing app sends the records to a URL | No | Health.md, but whether scheduled uploads include records is *(unverified)* |
| What Sanguity would build | A small iPhone app that uploads to the receiver | Nothing yet. Possibly accept Health.md's export |
| Verdict | **Workable now.** Worth a prototype | **Not yet.** Nothing feeds it hospital records |

## Why this route

Connected sources (option 1) needs each owner to register their own app with Epic, with an HTTPS return address, and
to request only the data types that let Epic send it to hospitals automatically (#1246). Option 2, one project app
with a relay page, runs into Epic's guidelines. The closest open-source project, Fasten Health, ran such a relay
([Lighthouse](https://web.archive.org/web/20241006183547/https://docs.fastenhealth.com/technical/authentication.html),
closed source). Fasten reported pushback from large institutions *(unverified)*. Its self-hosted app's [README](https://raw.githubusercontent.com/fastenhealth/fasten-onprem/main/README.md)
now says it "does not integrate with EHRs directly", and the repository was archived in July 2026. TEFCA's
Individual Access Services ([Epic Nexus](https://open.epic.com/Home/Interoperate/TEFCA/IAS)) are for apps that are
TEFCA participants with identity proofing, which a self-hosted install can't be.

The phone platforms have already done the registrations. Apple registers with each health system, and the person
signs in to their portal inside the Health app.

## Apple Health Records

### Where it works

- **Countries:** the US, Canada and the UK only
  ([Apple](https://support.apple.com/guide/healthregister/apd380e106a1/web)).
- **EHR vendors, FHIR R4:**
  - US: Epic, Oracle Health (Cerner Millennium with Ignite APIs), athenahealth, eClinicalWorks, NextGen, Veradigm,
    Althea.
  - Canada: Epic and Cerner.
  - UK: Cerner.
- **EHR vendors, FHIR DSTU2:** MEDITECH, Altera, CPSI, DrChrono, Oscar Pro, Hixny and others.
- **How a health system joins:** it opts in through Apple Business Register, at no fee from Apple
  ([Apple](https://support.apple.com/guide/healthregister/apd261e67474/web)). It needs patient-facing SMART on FHIR
  with refresh tokens lasting at least three months
  ([Apple](https://support.apple.com/guide/healthregister/apd12d144779/web)). For Epic, the health system downloads
  Apple's app on open.epic, so Apple holds the registration. For other vendors that's *(unverified)*.
- **Size:** Apple publishes no current count of institutions
  ([directory](https://institutions.healthrecords.apple.com)).
- **Refresh:** the Health app "updates the records in the background on a regular basis"
  ([Apple](https://developer.apple.com/documentation/healthkit/accessing-health-records)). How often is
  *(unverified)*.

### What an app can read

HealthKit's clinical types ([`HKClinicalTypeIdentifier`](https://developer.apple.com/documentation/healthkit/hkclinicaltypeidentifier)):

| Type | FHIR resources | Since |
|---|---|---|
| `allergyRecord` | AllergyIntolerance | iOS 12 |
| `conditionRecord` | Condition | iOS 12 |
| `immunizationRecord` | Immunization | iOS 12 |
| `labResultRecord` | Observation (labs) | iOS 12 |
| `vitalSignRecord` | Observation (vital signs) | iOS 12 |
| `medicationRecord` | MedicationRequest, MedicationStatement, MedicationDispense, MedicationOrder (DSTU2) | iOS 12 |
| `procedureRecord` | Procedure | iOS 12 |
| `coverageRecord` | Coverage | iOS 14 |
| `clinicalNoteRecord` | DocumentReference, DiagnosticReport, with attachments through `HKAttachmentStore` | iOS 16.4 |

- **FHIR versions:** DSTU2 and R4 ([`HKFHIRResourceType`](https://developer.apple.com/documentation/healthkit/hkfhirresourcetype)).
- **Attachments:** clinical notes' attachments (PDF, HTML, text) can be read
  ([`HKAttachment`](https://developer.apple.com/documentation/healthkit/hkattachment)).
- **Not available:**
  - Encounter (visits and stays)
  - Appointment
  - ImagingStudy
  - ExplanationOfBenefit (claims)
  - Patient: Apple reads it from the health system but doesn't give it to apps.

Sanguity's FHIR importer already reads every available type except Coverage, DSTU2 included
(`server/importers/fhir.py`, `IMPORTED`). Coverage is read only for the insurer's name on claims, which Apple doesn't
give, so on its own it makes no record.

### Identity and dates

- **What a record carries:** each `HKFHIRResource` has:
  - the raw JSON (`data`)
  - the resource's `id` (`identifier`)
  - `resourceType`
  - the full source address (`sourceURL`)
  - the FHIR version

  ([Apple](https://developer.apple.com/documentation/healthkit/hkfhirresource))
- **The key for skipping duplicates:** Apple guarantees the `id` is unique only "for a particular resource type from
  a given source". So the key is source, type and `id`. The source's bundle identifier is stable per institution
  ([WWDC18 session 706](https://developer.apple.com/videos/play/wwdc2018/706/)).
- **Dates:** the sample's start and end dates are when the record was downloaded, not clinical dates
  ([`HKClinicalRecord`](https://developer.apple.com/documentation/healthkit/hkclinicalrecord)). Clinical dates come
  from the FHIR JSON, as they do in an export.

### Permissions and the background

- **Setup:**
  - Entitlement: `com.apple.developer.healthkit.access` with `health-records` ("Clinical Health Records" in Xcode).
  - Purpose string: `NSHealthClinicalHealthRecordsShareUsageDescription`.
  - Device check: `supportsHealthRecords()`.
- **The permission sheet:** clinical types get their own sheet, which shows the app's privacy policy link. The person
  grants each category separately, and the app isn't told which ones they granted (WWDC18).
- **New records:** by default the person is asked each time new records arrive
  ([Apple](https://support.apple.com/en-us/111755)). They can choose to share future records automatically. Under the
  default, a background upload would wait until they open the app and approve *(inference)*.
- **Background delivery:** observer queries, anchored queries and background delivery work for clinical types "if
  your user has granted continuous access" (WWDC18).
  - On iOS 15 and later, the background-delivery entitlement is needed too.
  - HealthKit throttles delivery, and stops after three missed completion handlers
    ([Apple](https://developer.apple.com/documentation/healthkit/hkhealthstore/enablebackgrounddelivery(for:frequency:withcompletion:))).
  - That page doesn't list clinical types, so test on a device first.

### App Review and distribution

- **Guideline 5.1.3** ([App Review Guidelines](https://developer.apple.com/app-store/review/guidelines/)):
  - It names the Clinical Health Records API.
  - It bars use for advertising or data mining.
  - It requires the app to disclose what health data it collects.
  - It bars storing health data in iCloud, which rules out an iCloud Drive folder design.
- **Your own server:** nothing in the guidelines forbids sending records to a server the person controls. No ruling
  allows it explicitly either. Apple says App Review "may reject apps that don't use clinical record data
  appropriately".
- **Developer account:** the Apple Developer Program costs $99 a year
  ([Apple](https://developer.apple.com/programs/whats-included/)).
- **TestFlight:** reaches up to 10,000 testers by public link. Builds last 90 days, and the first one needs review
  ([Apple](https://developer.apple.com/testflight/)).
- **Free Apple ID:** builds expire after 7 days and install on at most 3 devices
  ([Apple](https://developer.apple.com/support/compare-memberships/)). Whether a free account can enable Clinical Health
  Records is *(unverified, probably not)*.

### Existing apps

| App | Health Records | How |
|---|---|---|
| Health Auto Export (what Sanguity's iPhone guide uses) | **No**, per its [FAQ](https://help.healthyapps.dev/en/health-auto-export/faq) | Automations cover fitness metrics only |
| Health Record Export (same developer) | Yes | Manual CSV or JSON. FHIR not mentioned. No schedule. $4.99 |
| Health Data Export, My Health Export, HealthExport Local, Health Export Kit, Simple Health Export CSV | Not mentioned | Some send metrics to a webhook on a schedule |

No app found sends Health Records to a URL on a schedule. Shortcuts can't read clinical records *(unverified: a
third-party README)*.

### What Sanguity already has

- **Manual route:** the Health app's "Export All Health Data" zip, including its `clinical-records/` folder
  (`server/importers/apple_health.py`). This keeps working at no cost.
- **Receiver:** a receiver (`watch/receiver.py`, plain HTTP on `RECEIVER_PORT`; HTTPS through the owner's own proxy)
  that takes `Authorization: Bearer <secret>` uploads, one secret per profile.
- **Importer:** a FHIR importer that reads every Health Records type except Coverage.

### A companion app (proposed)

A small iPhone app:

1. **Permissions:** asks for each clinical type, and explains why "share new records automatically" matters.
2. **Reading:** keeps one anchored query per type, so it reads only what's new and learns what was deleted. It
   registers for background delivery.
3. **Uploading:** posts new and deleted records to the receiver with the profile's existing bearer secret. Each record
   carries:
   - the source's name and bundle identifier
   - its type, `id`, source address and FHIR version
   - the sample's UUID, because a deletion names only that
   - the raw JSON

   Clinical notes' attachments come too.
4. **Server side:** the server reads them with the FHIR importer, as it reads an export's `clinical-records/`. It
   skips duplicates on source, type and `id`.

**Still to decide:**
- **Review:** whether uploads go through import review like other imports, or are applied directly.
- **Distribution:** whether the project publishes the app (one paid account, App Review, a privacy policy), or each
  person builds it from source.

**Settle on a device first:**
- background delivery for clinical types
- behaviour under "ask each time"
- free-account signing
- how often new records actually arrive

## Health Connect medical records (Android)

### Status

- **Still experimental:** the APIs are marked `ExperimentalPersonalHealthRecordApi`, and Google says Play's policy for
  them "is still being developed"
  ([Android](https://developer.android.com/health-and-fitness/health-connect/medical-records)).
- **Android versions:** they reach Android 14 and later through the Health Connect system module, not only Android 16
  ([`HealthConnectManager`](https://developer.android.com/reference/android/health/connect/HealthConnectManager)).
  Apps check `FEATURE_PERSONAL_HEALTH_RECORD` at runtime.

### Who writes records into it

Health Connect doesn't fetch from hospitals. Apps have to write records into it, and almost none do:

- **Google Health** (the renamed Fitbit app): lists all 12 medical categories as readable and writable
  ([Google](https://support.google.com/googlehealth/answer/14506680)). It syncs US provider records itself through
  b.well, onto Google's servers ([Google](https://support.google.com/googlehealth/answer/16998660)). Whether it writes
  those records into Health Connect is *(unverified)*. That's the deciding question.
- **Don't write medical records there:**
  - MyChart for Android: uses Health Connect only to bring device data in.
  - Samsung Health Records: exports a PDF.
  - Flexpa.
  - CommonHealth.
- **OpenVitals** (Play and F-Droid, AGPL) imports FHIR files into Health Connect by hand
  ([repo](https://github.com/Hale-MTU/OpenVitals)). That shows the feature works on real phones, but it isn't a live
  feed.

### What it holds

- **FHIR versions:** R4 and R4B
  ([Android](https://developer.android.com/health-and-fitness/health-connect/medical-records/data-format)).
- **Twelve categories:**
  - allergies, conditions, labs, medications, procedures, vaccines, vital signs
  - pregnancy, social history
  - visits (Encounter, Location, Organization)
  - personal details (Patient)
  - practitioners
- **Not held:**
  - documents and attachments (DocumentReference, Binary)
  - reports (DiagnosticReport)
  - claims and coverage
  - pharmacy fills (MedicationDispense)
  - appointments
  - imaging

### Reading it

- **Permissions:** one per category (`READ_MEDICAL_DATA_*`), on a separate screen. Background reads need
  `READ_HEALTH_DATA_IN_BACKGROUND`.
- **Provenance:** each record names its source: the app's package, a display name, the FHIR base and the version.
- **No change feed:** a reader has to re-read in full, or re-read the sources whose
  `getLastDataUpdateTime()` changed. It works out deletions itself
  ([`MedicalDataSource`](https://developer.android.com/reference/android/health/connect/datatypes/MedicalDataSource)).
- **Play:** health records need a justification per category
  ([Google Play](https://support.google.com/googleplay/android-developer/answer/15931464)).
- **Precedent:** Health.md, an app on Play, reads all 12 categories and exports exact FHIR JSON to the person's own
  endpoint ([repo](https://github.com/CodyBontecou/health-md-android)). So the use is allowed. Whether its scheduled
  uploads include medical records is *(unverified)*.
- **Life Dashboard** (formerly Life Dashboard Companion), which Sanguity's Android guide uses (on Google Play and F-Droid), has no medical permissions
  ([repo](https://github.com/owen282000/life-dashboard-companion-app)).

### What would make it worth building

- **Writers:** apps that write hospital records into Health Connect. Google Health confirmed writing its synced
  records would be enough.
- **Test:** a US phone on Android 14 or later, with Google Health connected to a provider, then a Health Connect
  reader, settles it in minutes.
- **Then:** accept Health.md's raw FHIR export at the receiver, or ask Life Dashboard to add medical reads.
  Each is cheaper than an Android app of Sanguity's own.

## Unknowns

- **Apple:**
  - How often the Health app refreshes records.
  - Whether background delivery fires reliably for clinical types.
  - What happens under "ask each time".
  - Whether a free Apple ID can sign the app.
  - How App Review treats an app that sends records to a server the person names.
- **Android:**
  - Whether Google Health writes its provider records into Health Connect.
  - Which devices turn the feature on.
  - Whether medical reads have the 30-day history limit that ordinary reads do.
  - How long Play review takes.
  - Whether an F-Droid-only build is granted medical permissions.
