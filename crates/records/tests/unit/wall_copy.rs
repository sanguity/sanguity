use rustix::fs::{MemfdFlags, memfd_create};
use rustix::io::Errno;

use super::memory_file;

/// What was asked for, and whether a file came, where the system answers as `said` says, one call after another
fn made(said: &[Option<Errno>]) -> (Vec<MemfdFlags>, bool) {
    let mut asked = Vec::new();
    let file = memory_file(|flags| {
        let answer = said.get(asked.len()).copied().flatten();
        asked.push(flags);
        match answer {
            Some(why) => Err(why),
            None => memfd_create("test", MemfdFlags::CLOEXEC),
        }
    });
    (asked, file.is_some())
}

#[test]
fn a_memory_file_is_one_that_is_never_run_where_the_system_knows_how() {
    let plain = MemfdFlags::CLOEXEC | MemfdFlags::ALLOW_SEALING;
    let never_run = plain | MemfdFlags::NOEXEC_SEAL;
    assert_eq!(made(&[None]), (vec![never_run], true));
    // a system that doesn't know the flag
    assert_eq!(
        made(&[Some(Errno::INVAL), None]),
        (vec![never_run, plain], true)
    );
    // one that makes none
    assert_eq!(
        made(&[Some(Errno::INVAL), Some(Errno::INVAL)]),
        (vec![never_run, plain], false)
    );
    assert_eq!(made(&[Some(Errno::ACCESS)]), (vec![never_run], false));
    assert_eq!(made(&[Some(Errno::NOMEM)]), (vec![never_run], false));
}
