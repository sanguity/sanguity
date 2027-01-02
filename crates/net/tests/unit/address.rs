//! Where plain HTTP may go

use super::takes_plain;

#[test]
fn plain_http_never_goes_into_the_local_translation_prefix() {
    for ip in ["64:ff9b:1::a00:5", "64:ff9b:1:a00:0:500::", "64:ff9b:1::"] {
        assert!(!takes_plain(ip.parse().unwrap()), "{ip}");
    }
    for ip in ["10.0.0.5", "fd00::5", "::ffff:10.0.0.5"] {
        assert!(takes_plain(ip.parse().unwrap()), "{ip}");
    }
}
