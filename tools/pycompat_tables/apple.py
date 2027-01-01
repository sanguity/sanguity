"""apple: Apple Health exports and what 0.4.2's importers/apple_health makes of each. "recorded" rows are the
repository's recorded cases, "parse" rows made-up ones, fixed first and seeded mixtures after; "find" rows say which
files of an upload are the export's."""
import glob
import json
import os
import random
import sys
import tempfile
import types

from pycompat_tables._labs import ROOT, line, server

CRATE = "records"
UPDATED = "2027-01-01T12:00:00+00:00"   # the clock of both
EXPORT = "apple_health_export/export.xml"

DOCTYPE = """<!DOCTYPE HealthData [
<!ELEMENT HealthData (ExportDate,Me,(Record|Correlation|Workout|ActivitySummary)*)>
<!ATTLIST HealthData locale CDATA #REQUIRED>
<!ELEMENT Record ((MetadataEntry|HeartRateVariabilityMetadataList)*)>
<!ATTLIST Record type CDATA #REQUIRED unit CDATA #IMPLIED value CDATA #IMPLIED>
<!ELEMENT MetadataEntry EMPTY>
]>
"""
Q = "HKQuantityTypeIdentifier"
C = "HKCategoryTypeIdentifier"
BP = "HKCorrelationTypeIdentifierBloodPressure"
SLEEP = C + "SleepAnalysis"
W = "HKWorkoutActivityType"


def attr(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")


def el(tag, inside="", **attrs):
    said = "".join(f' {k}="{attr(str(v))}"' for k, v in attrs.items() if v is not None)
    return f"<{tag}{said}>{inside}</{tag}>\n" if inside else f"<{tag}{said}/>\n"


def entry(key, value=None):
    return el("MetadataEntry", key=key, value=value)


def record(typ, start, end=None, value=None, unit=None, source="Watch", inside=""):
    return el("Record", inside, type=typ, sourceName=source, unit=unit, startDate=start, endDate=end or start,
              value=value)


def pressure(start, sys_, dia, source="Cuff", pulse=None, alone=False):
    parts = [record(Q + "BloodPressureSystolic", start, value=sys_, unit="mmHg", source=source),
             record(Q + "BloodPressureDiastolic", start, value=dia, unit="mmHg", source=source)]
    if pulse is not None:
        parts.append(record(Q + "HeartRate", start, value=pulse, unit="count/min", source=source))
    if alone:
        return "".join(parts)
    return el("Correlation", "".join(parts), type=BP, sourceName=source, startDate=start, endDate=start)


def document(body, head='<?xml version="1.0" encoding="UTF-8"?>\n' + DOCTYPE):
    return head + '<HealthData locale="en_US">\n' + body + "</HealthData>\n"


def at(day, clock="10:00:00", zone="-0500"):
    return f"{day} {clock} {zone}"


def fixed():
    d = "2026-03-02"
    step = Q + "StepCount"
    made = {
        "empty": "",
        "two_devices": record(step, at(d), value=100, unit="count", source="Phone")
        + record(step, at(d, "11:00:00"), value=50, unit="count", source="Phone")
        + record(step, at(d), value=120, unit="count", source="Watch"),
        "midnight": record(step, at(d, "23:00:00"), at("2026-03-03", "01:00:00"), value=101, unit="count")
        + record(step, at(d, "23:00:00", "+0900"), at(d, "23:30:00", "-0700"), value=999, unit="count"),
        "half_steps": record(step, at(d), value=2.5, unit="count") + record(step, at("2026-03-03"), value=3.5, unit="count"),
        "huge_steps": record(step, at(d), value="1e300", unit="count")
        + record(step, at("2026-03-03"), value="1e308", unit="count")
        + record(step, at("2026-03-03"), value="1e308", unit="count"),
        "spans": record(step, at("2026-01-01"), at("2026-01-09"), value=80, unit="count")
        + record(step, at("2026-02-01"), at("2026-02-10"), value=80, unit="count")
        + record(step, at("2026-03-01"), at("2026-03-09", "10:00:01"), value=80, unit="count")
        + record(Q + "HeartRate", at("2026-01-01"), at("2026-03-01"), value=60, unit="count/min"),
        "backwards": record(step, at(d, "12:00:00"), at("2026-03-01"), value=7, unit="count"),
        "units": "".join(record(Q + t, at(d), value=v, unit=u) for t, v, u in (
            ("BodyMass", 70, "kg"), ("LeanBodyMass", 11, "st"), ("BodyFatPercentage", 0.215, "%"),
            ("OxygenSaturation", 0.97, "%"), ("OxygenSaturation", 0.91, "%"), ("DistanceWalkingRunning", 1.5, "mi"),
            ("ActiveEnergyBurned", 418.4, "kJ"), ("VO2Max", 41.5, "mL/min\u00b7kg"), ("RestingHeartRate", 52, "count/min"),
            ("HeartRateVariabilitySDNN", 41, "ms"), ("RespiratoryRate", 14.5, "count/min"), ("BodyMass", 154, "lb"))),
        "bad_units": record(Q + "BodyMass", at(d), value=70, unit="stone") * 2
        + record(Q + "BodyMass", at(d), value=70, unit="a'b\"c\u00e9")
        + record(step, at(d), value=70) + record(Q + "HeartRate", at(d), value="x", unit="bad")
        + record(Q + "BodyTemperature", at(d), value=37, unit="K")
        + record(Q + "BodyTemperature", at(d), unit="K"),
        "not_finite": record(step, at(d), value="inf", unit="count") + record(Q + "HeartRate", at(d), value="nan", unit="count/min")
        + record(Q + "HeartRate", at(d), value="1e999", unit="count/min")
        + record(Q + "BodyTemperature", at(d), value="1.7e308", unit="degF")
        + record(Q + "BodyTemperature", at(d), value="inf", unit="degC")
        + el("Workout", workoutActivityType=W + "Running", duration="inf", durationUnit="min", startDate=at(d), endDate=at(d, "10:30:00"))
        + el("Workout", el("WorkoutStatistics", type=Q + "HeartRate", average="nan", maximum="180.25"),
             workoutActivityType=W + "Running", duration="3", durationUnit="hr", startDate=at(d, "11:00:00"), endDate=at(d, "12:00:00")),
        "dates": "".join(record(step, s, value=1, unit="count") for s in (
            "", "2026-13-01 10:00:00 +0000", "2026-02-30 10:00:00 +0000", "0001-06-01 10:00:00 +0000",
            "9999-06-01 10:00:00 +0000", "2026-03-02 10:00:00 +9999", "2026-03-02 10:00:00 -2400",
            "2026-03-02 10:00:00 +0199", "2026-3-2 9:5:7 +05:30", "2026-03-02  10:00:00\t+0000", "2026-03-02 10:00:00 Z",
            "2026-03-02T10:00:00 +0000", "2026-03-02 10:00:00+0000", "2026-03- 5 10:00:00 +0000", "2026-03-  5 10:00:00 +0000",
            "2026-03-02 10:00:00 +05:30:15.5", "2026-03-02 10:00:00", " 2026-03-02 10:00:00 +0000",
            "2026-03-02 10:00:00 +0000 ", "2026-03-02 10:00:00 +00\u0660\u0660"))
        + record(step, None, value=1, unit="count") + el("Record", type=step, startDate=at(d), unit="count", value=1),
        "sleep_stages": "".join(record(SLEEP, at(a, b), at(c, e), value="HKCategoryValueSleepAnalysis" + v, source=s,
                                       inside=entry("HKTimeZone", z) if z else "") for a, b, c, e, v, s, z in (
            (d, "23:00:00", d, "23:30:00", "InBed", "Watch", ""),
            (d, "23:10:00", "2026-03-03", "01:00:00", "AsleepCore", "Watch", "America/Chicago"),
            ("2026-03-03", "00:30:00", "2026-03-03", "02:00:00", "AsleepDeep", "Watch", ""),
            ("2026-03-03", "01:00:00", "2026-03-03", "01:30:00", "Awake", "Watch", ""),
            ("2026-03-03", "03:00:00", "2026-03-03", "06:00:00", "AsleepREM", "Watch", ""),
            ("2026-03-03", "14:00:00", "2026-03-03", "14:30:00", "AsleepUnspecified", "Watch", ""),
            (d, "22:00:00", "2026-03-03", "07:00:00", "Asleep", "Phone", "Europe/Paris"),
            ("2026-03-04", "01:00:00", "2026-03-04", "01:00:00", "AsleepCore", "Watch", ""),
            ("2026-03-04", "03:00:00", "2026-03-04", "02:00:00", "AsleepCore", "Watch", ""),
            ("2026-03-05", "03:00:00", "2026-03-05", "04:00:00", "Awake", "Watch", ""),
            ("2026-03-05", "03:00:00", "2026-03-05", "04:00:00", "Nothing", "Watch", ""))),
        "sleep_sessions": "".join(record(SLEEP, at("2026-03-" + a, b, z), at("2026-03-" + c, e, z),
                                         value="HKCategoryValueSleepAnalysisAsleep" + v,
                                         inside=entry("HKTimeZone", name) if name else "")
                                  for a, b, c, e, v, z, name in (
            # within two hours of each other over midnight
            ("10", "22:00:00", "10", "23:00:00", "Core", "-0500", ""),
            ("11", "00:30:00", "11", "06:00:00", "Deep", "-0500", ""),
            # a long segment, and two inside it hours apart
            ("12", "22:00:00", "13", "08:00:00", "Core", "-0500", ""),
            ("12", "23:00:00", "12", "23:30:00", "Deep", "-0500", ""),
            ("13", "04:00:00", "13", "05:00:00", "REM", "-0500", ""),
            # two that end at one instant, on two days by their offsets
            ("15", "22:00:00", "15", "23:30:00", "Core", "-0500", "America/Chicago"),
            ("16", "03:00:00", "16", "04:30:00", "Deep", "+0000", "Europe/London"),
            # two that start at one instant, the longer one written first
            ("18", "01:00:00", "18", "05:00:00", "Deep", "-0500", ""),
            ("18", "01:00:00", "18", "02:00:00", "REM", "-0500", ""))),
        "namespaced_attributes": '<Record xmlns:x="urn:x" x:type="' + step + '" x:value="9" type="' + step
        + '" unit="count" startDate="' + at(d) + '" endDate="' + at(d) + '" x:unit="km"/>\n'
        + '<Record xmlns:x="urn:x" x:value="9" type="' + step + '" unit="count" startDate="' + at(d)
        + '" endDate="' + at(d) + '"/>\n',
        "sleep_tie": record(SLEEP, at(d, "01:00:00"), at(d, "02:00:00"), value="HKCategoryValueSleepAnalysisAsleep", source="B")
        + record(SLEEP, at(d, "03:00:00", "+0000"), at(d, "04:00:00", "+0000"), value="HKCategoryValueSleepAnalysisAsleep", source="A")
        + record(SLEEP, at(d, "01:00:00"), None, value="HKCategoryValueSleepAnalysisAsleep")
        + record(SLEEP, "x", value="HKCategoryValueSleepAnalysisAsleep"),
        "workouts": el("Workout", entry("HKTimeZone", "America/Denver")
                       + el("WorkoutStatistics", type=Q + "ActiveEnergyBurned", average="5")
                       + el("WorkoutStatistics", type=Q + "HeartRate", average="120.25", maximum="x", unit="count/min"),
                       workoutActivityType=W + "TraditionalStrengthTraining", duration="45.5", durationUnit="min",
                       startDate=at(d), endDate=at(d, "10:45:30"))
        + el("Workout", el("WorkoutStatistics", type=Q + "HeartRate", average="99"),
             workoutActivityType="TraditionalStrengthTraining", duration="7", startDate=at(d, "15:00:00", "+0000"),
             endDate=at(d, "15:45:30", "+0000"))
        + el("Workout", workoutActivityType=W, duration="x", startDate=at(d, "08:00:00"), endDate=at(d, "08:01:30"))
        + el("Workout", startDate=at(d, "07:00:00"), endDate=at(d, "07:02:30"), durationUnit="")
        + el("Workout", workoutActivityType=W + "HIIT\u00c9", duration="90", durationUnit="s", startDate=at(d, "06:00:00"), endDate=at(d, "06:02:00"))
        + el("Workout", el("WorkoutStatistics", type=Q + "HeartRate", average="1", unit="x") + el("WorkoutStatistics", type=Q + "HeartRate")
             + el("WorkoutStatistics", type=Q + "HeartRate", average="5"),
             workoutActivityType=W + "Yoga", duration="5", durationUnit="furlong", startDate=at(d, "05:00:00"), endDate=at(d, "05:09:00"))
        + el("Workout", workoutActivityType=W + "Yoga", startDate="x", endDate=at(d)),
        "pressure": pressure(at(d, "08:00:00"), 120, 80, pulse=61) + pressure(at(d, "08:00:00"), 120, 80, alone=True)
        + pressure(at(d, "08:00:30"), 120, 80, source="Other") + pressure(at(d, "09:00:00"), 131, 86, alone=True)
        + record(Q + "BloodPressureSystolic", at(d, "12:00:00"), value=140, unit="mmHg")
        + pressure(at("2026-03-03", "07:00:00"), "x", 80) + pressure("x", 1, 2) + pressure(at("2026-03-03"), 128.005, 79)
        + el("Correlation", type="HKCorrelationTypeIdentifierFood", startDate="x")
        + el("Correlation", el("Record", pressure(at(d), 1, 1, alone=True), type="x")
             + record(Q + "BloodPressureSystolic", at(d), value="x") + record(Q + "BloodPressureSystolic", at(d), value=5),
             type=BP, startDate=at("2026-03-04")),
        "temperature": "".join(record(Q + "BodyTemperature", at(d, c), value=v, unit=u, source=s) for c, v, u, s in (
            ("08:00:00", 37.25, "degC", "A"), ("08:00:00", 37.5, "degC", "A"), ("09:00:00", 98.6, "degF", "A"),
            ("09:00:10", 37, " \u00b0C ", "B"), ("10:00:00", 38, "CEL", "B"), ("11:00:00", "x", "degC", "B"),
            ("12:00:00", 40, None, "B"))) + record(Q + "BodyTemperature", "x", value=1, unit="degC"),
        "glucose_meter": "".join(record(Q + "BloodGlucose", at(d, c), value=v, unit=u, source=s) for c, v, u, s in (
            ("08:00:00", 101, "mg/dL", "Meter"), ("08:00:00", 103, "mg/dL", "Meter"),
            ("12:00:00", 5.5, "mmol<180.1558800000541>/L", "Meter"), ("12:00:10", 99.0858, "mg/dL", "App"),
            ("13:00:00", 2, "mg/dL", "Meter"), ("14:00:00", 100, "g/L", "Meter"), ("15:00:00", "x", "mg/dL", "Meter")))
        + record(Q + "BloodGlucose", "x", value=100, unit="mg/dL"),
        "glucose_sensor": "".join(record(Q + "BloodGlucose", at(d, f"{h:02d}:{m:02d}:00"), value=60 + h * 9 + m // 5,
                                         unit="mg/dL", source="Sensor") for h in range(3, 20) for m in range(0, 60, 5)),
        "heights": "".join(record(Q + "Height", at(day, c), value=v, unit=u, source=s) for day, c, v, u, s in (
            (d, "08:00:00", 1.75, "m", "A"), (d, "07:00:00", 180, "cm", "B"), (d, "08:00:00", 69, "in", ""),
            ("2026-03-01", "08:00:00", 5.75, "ft", "C"), ("2026-03-03", "08:00:00", 1750, "mm", "C"),
            ("2026-03-04", "08:00:00", 5, "yd", "C"), ("2026-03-05", "08:00:00", "x", "cm", "C"),
            ("2026-03-06", "08:00:00", 3, None, "C"))),
        "cycle": record(C + "MenstrualFlow", at(d), value="HKCategoryValueMenstrualFlowMedium",
                        inside=entry("HKMenstrualCycleStart", "1") + entry("date", "2000-01-01 00:00:00 +0000"))
        + record(C + "OvulationTestResult", at("2026-03-14"), value="HKCategoryValueOvulationTestResultPositive")
        + record(C + "CervicalMucusQuality", at("2026-03-13"), value="HKCategoryValueCervicalMucusQualityCreamy")
        + record(C + "IntermenstrualBleeding", at("2026-03-20"), value="HKCategoryValueNotApplicable")
        + record(C + "MenstrualFlow", "x", value="1") + record(C + "SexualActivity", at(d))
        + record(Q + "BasalBodyTemperature", at(d), value=36.5, unit="degC"),
        "notifications": record("HKCategoryTypeIdentifierIrregularHeartRhythmEvent", at(d), source="Watch  of\nA")
        + record("HKCategoryTypeIdentifierIrregularHeartRhythmEvent", at(d), source="Again")
        + record("HKCategoryTypeIdentifierIrregularHeartRhythmEvent", "x"),
        "not_read": "".join(record(C + k, at(d)) for k in (
            "HighHeartRateEvent", "AudioExposureEvent", "EnvironmentalAudioExposureEvent", "Fatigue", "Fever", "Fever",
            "AppleStandHour", "SomethingNew", "SexualActivity", "Pregnancy", "ToothbrushingEvent", "MenstrualFlow", "MENSTRUALFLOW"))
        + record(C + "FATIGUE", at(d)) + record(C + "LowHeartRateEvent", at(d)) * 1001
        + record(Q + "SomethingElse", at(d)) + el("Record") + el("ActivitySummary", dateComponents=d),
        "me": el("ExportDate", value=at(d, "12:00:00", "+0545")) + el("Me", HKCharacteristicTypeIdentifierDateOfBirth="1980-05-06")
        + record(step, at(d), value=1, unit="count"),
        "me_last_wins": el("ExportDate", value=at(d)) + el("ExportDate", value="x") + el("Me", HKCharacteristicTypeIdentifierDateOfBirth="1980-05-06")
        + el("Me"),
        "nested": el("Other", record(step, at(d), value=1, unit="count"))
        + record(SLEEP, at(d), at(d, "11:00:00"), value="HKCategoryValueSleepAnalysisAsleep",
                 inside=el("A", entry("HKOther", "Made/Up") + entry("HKTimeZone") + entry("HKTimeZone", "") + entry("HKTimeZone", "Asia/Tokyo")
                           + entry("HKTimeZone", "Europe/Rome")))
        + '<x:Record xmlns:x="urn:x" type="' + step + '" unit="count" value="5" startDate="' + at(d) + '" endDate="' + at(d) + '"/>\n',
    }
    # HealthKit's other reproductive health records, each alone
    for name in ("Pregnancy", "PregnancyTestResult", "Contraceptive", "Lactation", "ProgesteroneTestResult",
                 "IrregularMenstrualCycles", "InfrequentMenstrualCycles", "ProlongedMenstrualPeriods",
                 "PersistentIntermenstrualBleeding", "BleedingDuringPregnancy", "BleedingAfterPregnancy"):
        made["never_" + name] = record(C + name, at(d))
    made["units_of_other_spellings"] = "".join(
        record(Q + "VO2Max", at(f"2026-03-0{i}"), value=40 + i, unit=u)
        for i, u in enumerate(("mL/kg/min", "mL/(kg\u00b7min)", "ml/(kg\u00b7min)"), 1)) \
        + record(Q + "ActiveEnergyBurned", at(d), value=8368, unit="J") \
        + "".join(record(Q + "BodyTemperature", at(d, f"1{i}:00:00"), value=100 + i, unit=u, source=u)
                  for i, u in enumerate(("f", "[degF]", "\u00b0f"))) \
        + el("Workout", workoutActivityType=W + "Rowing", duration="600", durationUnit="sec", startDate=at(d),
             endDate=at(d, "11:00:00"))
    # a capital newer than the Unicode the server's Python knows
    made["activity_of_a_newer_character"] = el("Workout", workoutActivityType=W + "Row\U00010d50Ing", duration="600",
                                               startDate=at(d), endDate=at(d, "11:00:00"))
    made["sleep_gap_of_two_hours"] = "".join(
        record(SLEEP, at(a, b), at(c, e), value="HKCategoryValueSleepAnalysisAsleep") for a, b, c, e in (
            (d, "22:00:00", d, "23:00:00"), ("2026-03-03", "01:00:00", "2026-03-03", "06:00:00")))
    made["height_past_the_largest_in_cm"] = record(Q + "Height", at(d), value="1e308", unit="m")
    # before 1970, where cutting off a fraction of a second and rounding down differ
    made["before_1970"] = "".join(
        record(Q + "BodyTemperature", start, value=37, unit="degC") for start in (
            "1969-12-31 23:59:30 +0000", "1970-01-01 00:00:30 +0000")) \
        + pressure("1960-01-01 00:00:00 +00:00:00.500000", 120, 80) \
        + record(Q + "BodyTemperature", "1959-01-01 00:00:00 +00:00:00.500000", value=38, unit="degC")
    return [(name, document(body)) for name, body in made.items()]


def mixed(rng):
    """A made-up export of records of every kind, some of them odd"""
    days = ["2026-03-01", "2026-03-02", "2026-03-03", "2025-12-31"]
    zones = ["-0500", "-0500", "+0000", "+1300", "-1100", "+0545"]
    sources = ["Watch", "Watch", "Phone", "", "Caf\u00e9"]

    def when():
        if not rng.randrange(25):
            return rng.choice(["", "x", "2026-02-30 00:00:00 +0000", None])
        return at(rng.choice(days), f"{rng.randrange(24):02d}:{rng.choice((0, 0, 15, 59)):02d}:{rng.randrange(60):02d}",
                  rng.choice(zones))

    def later(start):
        if not start or len(start) != 25 or rng.randrange(8) == 0:
            return when()
        h = int(start[11:13])
        return f"{start[:11]}{min(23, h + rng.randrange(0, 4)):02d}{start[13:]}"

    def one():
        s, src = when(), rng.choice(sources)
        e = later(s)
        meta = entry("HKTimeZone", rng.choice(["America/Chicago", "Asia/Tokyo"])) if not rng.randrange(6) else ""
        kind = rng.randrange(14)
        if kind < 4:
            t, units = rng.choice([("StepCount", ["count"]), ("DistanceWalkingRunning", ["km", "m", "mi", "ft", "yd"]),
                                   ("ActiveEnergyBurned", ["kcal", "Cal", "cal", "kJ", "J"]),
                                   ("HeartRate", ["count/min"]), ("BodyMass", ["lb", "kg", "g", "st", "oz"]),
                                   ("OxygenSaturation", ["%"]), ("HeartRateVariabilitySDNN", ["ms"]),
                                   ("RestingHeartRate", ["count/min"]), ("RespiratoryRate", ["count/min"])])
            v = rng.choice([rng.randrange(1, 200), round(rng.random() * 100, rng.randrange(6)), 0, -3, "x", "1_000", " 7 "])
            return record(Q + t, s, e, v, rng.choice(units), src)
        if kind < 7:
            stage = rng.choice(["AsleepCore", "AsleepDeep", "AsleepREM", "AsleepUnspecified", "Asleep", "Awake", "InBed"])
            return record(SLEEP, s, e, "HKCategoryValueSleepAnalysis" + stage, source=src, inside=meta)
        if kind == 7:
            stats = el("WorkoutStatistics", type=Q + "HeartRate", average=rng.choice([120, 99.95, "x", None]),
                       maximum=rng.choice([180, "inf", None])) if rng.randrange(2) else ""
            return el("Workout", meta + stats, workoutActivityType=W + rng.choice(["Running", "CrossCountrySkiing"]),
                      duration=rng.choice([rng.randrange(100), 30.5, None]), durationUnit=rng.choice(["min", "s", "h", None]),
                      startDate=s, endDate=e)
        if kind == 8:
            return pressure(s, rng.randrange(90, 180), rng.randrange(50, 110), src,
                            rng.choice([None, 60, 61.5]), alone=not rng.randrange(3))
        if kind == 9:
            return record(Q + "BodyTemperature", s, value=rng.choice([36.5, 37.25, 38, 37]), unit="degC", source=src)
        if kind == 10:
            return record(Q + "BloodGlucose", s, value=rng.randrange(40, 300), unit="mg/dL", source=src)
        if kind > 11:
            flow = "HKCategoryValueMenstrualFlow" + rng.choice(["Light", "Heavy", "Unspecified", "None"])
            start = entry("HKMenstrualCycleStart", "1") if not rng.randrange(3) else ""
            return record(C + "MenstrualFlow", s, e, flow, source=src, inside=start)
        return record(Q + "Height", s, value=rng.randrange(150, 200), unit="cm", source=src)

    head = el("ExportDate", value=when()) + el("Me", HKCharacteristicTypeIdentifierDateOfBirth=rng.choice(["1970-01-02", ""]))
    return document(head + "".join(one() for _ in range(rng.randrange(1, 30))))


OTHER_DOCS = {
    "no_root": "",
    "cut_short": document(record(Q + "StepCount", at("2026-03-02"), value=1, unit="count"))[:-14],
    "mismatched": document("<Record></Workout>\n"),
    "another_root": "<Health><Record/></Health>",
    "root_in_a_namespace": '<HealthData xmlns="urn:x"/>',
    "another_root_then_broken": "<Health><Record></Health>",
    "entity": '<?xml version="1.0"?>\n<!DOCTYPE HealthData [\n<!ENTITY a "b">\n]>\n<HealthData/>',
    "entity_in_a_comment": document("<!-- <!ENTITY -->"),
    "latin": '<?xml version="1.0" encoding="ISO-8859-1"?>\n<HealthData/>',
    "ascii": "<?xml version='1.0' encoding = 'US-ASCII'?>\n<HealthData/>",
    "utf_8": '<?xml version="1.0" encoding="utf_8"?>\n<HealthData/>',
    "encoding_after_the_declaration": '<?xml version="1.0"?>\n<HealthData encoding="latin"/>',
    "nul": "\0\0<HealthData/>",
    "no_declaration": "<HealthData/>",
    "external_dtd": '<!DOCTYPE HealthData SYSTEM "x.dtd">\n<HealthData/>',
    "undefined_entity": document('<Record type="&nbsp;"/>'),
    "after_the_root": "<HealthData/><x/>",
}


def parsed(apple, common, people_of, files, cycle, phone):
    config = sys.modules.get("server.config")
    stub = config is None
    if stub:
        config = sys.modules["server.config"] = types.SimpleNamespace(PHONE=False)
    was, config.PHONE = config.PHONE, phone
    try:
        with tempfile.TemporaryDirectory() as folder:
            paths = {}
            for i, (name, text) in enumerate(files):
                paths[name] = os.path.join(folder, str(i))
                with open(paths[name], "w", encoding="utf-8", newline="") as f:
                    f.write(text)
            try:
                with common.reading_heard() as read, common.whose_heard() as whose:
                    out = apple.parse(paths, cycle=cycle)
            except ValueError as e:
                return {"error": str(e)}
    finally:
        config.PHONE = was
        if stub:
            del sys.modules["server.config"]
    data = out["data"]
    data["watch"]["updated"] = UPDATED
    waves = data["watch"].pop("ecg_waves", {})
    said = [people_of.person(name, born) for name, born in whose]
    return json.loads(json.dumps({
        "data": data, "warnings": out["warnings"], "waves": list(waves.values()), "took": sorted(read.read),
        "told": sorted(read.told), "passed_over": sorted(read.own), "unsure": sorted(read.unsure),
        "whose": [[p["name"], p["born"]] for p in said if p["name"] or p["born"]]}))


def found(apple, files):
    with tempfile.TemporaryDirectory() as folder:
        paths = {}
        for i, (name, text) in enumerate(files):
            paths[name] = os.path.join(folder, str(i))
            with open(paths[name], "w", encoding="utf-8", newline="") as f:
                f.write(text)
        return {"detect": apple.detect(paths), "reads": sorted(apple.reads(paths)),
                "exports": {root: sorted(its) for root, its in apple.exports(paths).items()}}


def recorded(case):
    folder = os.path.join(ROOT, "tests", "fixtures", "importers", "apple-health", case)
    files = []
    for path in sorted(glob.glob(os.path.join(folder, "**", "*"), recursive=True)):
        if os.path.isfile(path):
            with open(path, encoding="utf-8", newline="") as f:
                files.append([os.path.relpath(path, folder).replace(os.sep, "/"), f.read()])
    return files


def zoned(files, zone):
    """The export's own dates said in another zone"""
    return [[name, text.replace(" -0400", " " + zone).replace(" -0500", " " + zone) if name.endswith(".xml") else text]
            for name, text in files]


def uploads():
    """Uploads of several files: which of them are the export's"""
    health = document("")
    typed = document(record(Q + "StepCount", at("2026-03-02"), value=1, unit="count"))
    ecg = "Name,Made Up\nDate of Birth,\"Jan 1, 1980\"\nRecorded Date,2026-03-02 10:00:00 -0500\n" \
          "Classification,Sinus Rhythm\nSample Rate,512 hertz\n\nUnit,\u00b5V\n\n1\n2\n3\n"
    return [
        [],
        [["notes.txt", "x"]],
        [["a/b/export.xml", typed], ["c/export.xml", health]],
        [["export.xml", "<other/>"]],
        [["export.xml", typed]],
        [["Export.XML", health]],
        [["renamed.xml", health]],
        [["b.xml", typed], ["a.xml", health]],
        [["renamed.txt", health]],
        [["x/export.xml", typed], ["export.xml", health]],
        [["export.xml", typed], ["d/apple_health_export/export.xml", health], ["d/apple_health_export/export_cda.xml", health]],
        [[EXPORT, typed], ["apple_health_export/export_cda.xml", "<ClinicalDocument/>"],
         ["apple_health_export/electrocardiograms/ecg_2026-03-02.csv", ecg],
         ["apple_health_export/electrocardiograms/bad.csv", "nothing"],
         ["apple_health_export/workout-routes/route.gpx", "<gpx/>"], ["apple_health_export/other.txt", "x"],
         ["elsewhere.txt", "x"]],
        [["a/exportar.xml", typed], ["a/exportar_cda.xml", "<x/>"], ["b/export.xml", health],
         ["b/clinical-records/x.json", "{}"], ["b/more/export.xml", health], ["b/more/electrocardiograms/e.csv", ecg]],
    ]


def health_records():
    """Exports with Health Records beside them, read and not"""
    body = document(el("Me", HKCharacteristicTypeIdentifierDateOfBirth="1980-05-06")
                    + pressure(at("2026-03-02"), 120, 80))
    observation = {"resourceType": "Observation", "id": "a1", "status": "final", "effectiveDateTime": "2026-03-04",
                   "code": {"coding": [{"system": "http://loinc.org", "code": "2345-7", "display": "Glucose"}]},
                   "valueQuantity": {"value": 90, "unit": "mg/dL"}}
    pressure_of = {"resourceType": "Observation", "id": "b1", "status": "final", "effectiveDateTime": "2026-03-05",
                   "code": {"coding": [{"system": "http://loinc.org", "code": "29463-7"}]},
                   "valueQuantity": {"value": 70, "unit": "kg"}}
    gone = dict(observation, id="c1", status="entered-in-error")
    odd = dict(observation, id="d1", effectiveDateTime="2026-02-30")
    folder = "apple_health_export/clinical-records/"

    def with_(*records):
        return [[EXPORT, body]] + [[folder + f"R{i}.json", r if isinstance(r, str) else json.dumps(r)]
                                   for i, r in enumerate(records)]
    return [with_(observation), with_(pressure_of, observation, gone), with_(observation, odd), with_("{"),
            with_({"resourceType": "Goal", "id": "g"}), with_(gone), with_("{}"),
            [["Clinical-Records/a.json", json.dumps(observation)], ["export.xml", body]],
            [["export.xml", body], ["clinical-records", "x"]]]


def lines():
    server()
    from server.importers import _people, apple_health as apple, common
    out = []
    for case in ("health-records", "ecg"):
        for zone in ("", "+0900", "-0930"):
            files = recorded(case) if not zone else zoned(recorded(case), zone)
            out.append(line("recorded", [files, False, False], parsed(apple, common, _people, files, False, False)))
    made = [[[EXPORT, text]] for _, text in fixed()]
    made += [[["export.xml", text]] for text in OTHER_DOCS.values()]
    made += uploads() + health_records()
    # every record nothing reads that the phone speaks of, one of each
    made.append([[EXPORT, document("".join(record(k, at("2026-03-02")) for k in apple.NOT_READ))]])
    rng = random.Random(23)
    made += [[[EXPORT, mixed(rng)]] for _ in range(80)]
    for i, files in enumerate(made):
        # every fixed upload in both editions and with cycle records on and off, the mixtures in turn
        turns = ((False, False), (True, True), (False, True)) if i < len(made) - 80 else ((i % 2 == 0, i % 3 == 0),)
        for cycle, phone in turns:
            out.append(line("parse", [files, cycle, phone], parsed(apple, common, _people, files, cycle, phone)))
    for files in uploads() + [[["export.xml", text]] for text in OTHER_DOCS.values()]:
        out.append(line("find", [files], found(apple, files)))
    return out
