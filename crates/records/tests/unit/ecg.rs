use super::*;

struct Held(String);

impl Open for Held {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, crate::import::OpenError> {
        Ok(Box::new(self.0.as_bytes()))
    }

    fn size(&self) -> Result<u64, crate::import::OpenError> {
        Ok(self.0.len() as u64)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, crate::import::OpenError> {
        Err(crate::import::OpenError::Unreadable)
    }
}

/// All the recordings of one upload have a number of samples at most
#[test]
fn an_upload_has_so_many_samples_and_not_one_more() {
    let file = |day: u8| {
        Held(format!(
            "Recorded Date,2026-09-{day:02} 08:15:04 -0400\n\n1\n2\n"
        ))
    };
    let (a, b) = (file(1), file(2));
    let names = [
        "electrocardiograms/a.csv".to_owned(),
        "electrocardiograms/b.csv".to_owned(),
    ];
    let read = |most| {
        let files: [(&Rel, &dyn Open); 2] = [(&names[0], &a), (&names[1], &b)];
        gather(
            files,
            &mut Budget::new(crate::import::Limits::default()),
            most,
        )
    };
    assert_eq!(read(4).ok().map(|out| out.waves.len()), Some(2));
    assert!(read(3).err() == Some(Stop::Refused(Refusal::OverLimit)));
    assert_eq!(MAX_UPLOAD_SAMPLES, 60_000_000);
}

/// A recording read again is counted in place of the one before
#[test]
fn a_replaced_recordings_samples_are_not_counted() {
    let file = Held("Recorded Date,2026-09-12 08:15:04 -0400\n\n1\n2\n".to_owned());
    let names = ["electrocardiograms/a.csv", "electrocardiograms/b.csv"].map(str::to_owned);
    let files: [(&Rel, &dyn Open); 2] = [(&names[0], &file), (&names[1], &file)];
    let mut budget = Budget::new(crate::import::Limits::default());
    let out = gather(files, &mut budget, 2);
    assert_eq!(out.ok().map(|out| out.waves.len()), Some(1));
}
