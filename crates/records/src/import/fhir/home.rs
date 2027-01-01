//! Observations measured at home, read into a watch summary instead of the records:
//!
//! - a home reading: one the Patient measured (their performer) of blood pressure, body temperature, blood oxygen or
//!   glucose. Its source is the device that took it, its app the one it came through, and one with no device was typed
//!   in;
//! - Sanguity's own export's codes: the phone's daily measures into `metrics`, an ECG into `ecg` with its waveform's
//!   samples, an irregular rhythm notification into `ecg`; its cycle records are left out, and counted.
