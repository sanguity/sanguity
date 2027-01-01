"""The calls of the ECG functions that no test makes itself (calls.py): Health Auto Export's upload."""
import calls

START = "2026-10-03 08:15:00 -0400"
HAND = (
    ("hae-recording", "from_hae", {"d": {"ecg": [{
        "start": START, "end": "2026-10-03 08:15:30 -0400", "classification": "Sinus Rhythm", "averageHeartRate": 64,
        "samplingFrequency": 512, "source": "A made-up watch",
        "voltageMeasurements": [{"date": 2, "voltage": 12.34567, "units": "mcV"},
                                {"date": 1, "voltage": -5, "units": "mcV"}]}]}}),
    ("hae-millivolts", "from_hae", {"d": {"ecg": [{"start": START, "samplingFrequency": {"qty": 300},
                                                   "voltageMeasurements": [{"voltage": 0.5, "units": "mV"}]}]}}),
    ("hae-notification", "from_hae", {"d": {"heartRateNotifications": [
        {"start": START, "heartNotification": "Irregular rhythm", "source": {"name": "A made-up watch"}},
        {"start": START, "heartNotification": "High heart rate"}]}}),
    ("hae-unread", "from_hae", {"d": {"ecg": [{"start": "yesterday"}, 3], "heartRateNotifications": "none"}}),
    ("hae-nothing", "from_hae", {"d": {}}),
)


def cases():
    return calls.made_calls("ecg", HAND)
