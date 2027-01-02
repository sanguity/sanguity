//! The public addresses as they are kept between reads

use std::time::Duration;

use super::Names;

#[test]
fn a_read_begun_before_a_change_is_not_kept() {
    let names = Names::kept_for(Duration::from_secs(3600));
    let read = ["https://health.example.test".to_owned()];
    let since = names.fresh().err();
    names.forget();
    assert_eq!(since.map(|since| names.keep_read(since, &read)), Some(()));
    let since = names.fresh().err();
    assert_eq!(since, Some(1), "nothing was to be kept");
    assert_eq!(since.map(|since| names.keep_read(since, &read)), Some(()));
    assert_eq!(names.fresh(), Ok(read.to_vec()));
}
