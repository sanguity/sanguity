//! What a program built for release must not hold

/// Whether the program the tests built holds these words
fn holds(words: &str) -> std::io::Result<bool> {
    let program = std::fs::read(env!("CARGO_BIN_EXE_sanguity"))?;
    Ok(program
        .windows(words.len())
        .any(|at| at == words.as_bytes()))
}

#[test]
fn a_release_has_no_hooks() {
    // the search finds what the program does say
    assert!(holds("usage: sanguity ").unwrap());
    assert_eq!(
        holds(concat!("SANGUITY_TEST", "_HOOKS")).unwrap(),
        cfg!(feature = "hooks")
    );
}
