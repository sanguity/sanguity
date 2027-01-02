//! What is enforced of the install's settings where they can't be read at all

use pycompat::json::{Int, Value};
use store::error::StoreError;
use store::rows::install::settings as rows_of;

use super::{enforced, install_in_force};
use crate::ActionError;
use crate::desk::Given;

use crate::common::Made;
use crate::common::desk::server;
use crate::common::rows::write;

#[test]
fn settings_that_can_t_be_read_at_all_are_the_last_read_or_the_strictest() -> Made<()> {
    let d = server("settings_that_can_t_be_read")?;
    let unread = || enforced(&d, Err(ActionError::Unreadable));
    let set = rows_of::Set {
        key: "outside.none",
        value: rows_of::Value::Plain("true"),
        changed: 0,
        changed_by: None,
    };
    write(&d, |w| {
        rows_of::set_install(w, &set)?;
        Ok::<_, StoreError>(())
    })?;
    let int = |n| Some(Value::Int(Int::Small(n)));
    let first = unread();
    assert!(first.unreadable && first.origins_unread);
    assert_eq!(first.values.get("security.passwordMin").cloned(), int(64));
    assert_eq!(first.values.get("security.sessionHours").cloned(), int(0));
    assert_eq!(first.values.get("activity.days").cloned(), int(365));
    let read = install_in_force(&d);
    assert!(!read.unreadable);
    assert_eq!(unread(), read);
    // the ones last read are said to be older
    assert!(unread().older && !read.older && !first.older);
    // with saved values left out, the values are the defaults and the rest is said as before
    let off = Some(Value::Bool(false));
    d.set_given(Given {
        saved_ignored: true,
        ..Given::default()
    });
    let left_out = unread();
    assert!(!left_out.unreadable && !left_out.origins_unread);
    assert_eq!(left_out.values.get("outside.none").cloned(), off);
    let d = server("settings_left_out_that_can_t_be_read")?;
    d.set_given(Given {
        saved_ignored: true,
        ..Given::default()
    });
    let first = enforced(&d, Err(ActionError::Unreadable));
    assert!(first.unreadable && first.origins_unread);
    assert_eq!(first.values.get("outside.none").cloned(), off);
    assert_eq!(first.values.get("security.passwordMin").cloned(), int(12));
    Ok(())
}
