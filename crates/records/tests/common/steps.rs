//! The records as a recorded step found or left them: each step's "in" and "out" put over one another in order

use pycompat::json::{Object, Value};

fn applied(steps: &Value, stop: &str, through: bool) -> Object {
    let mut state = Object::new();
    let Value::Object(steps) = steps else {
        return state;
    };
    for (name, step) in steps.iter() {
        let Value::Object(step) = step else { continue };
        let here = name.as_str() == stop;
        for side in ["in", "out"] {
            if here && side == "out" && !through {
                return state;
            }
            if let Some(Value::Object(parts)) = step.get(side) {
                for (key, value) in parts.iter() {
                    state.insert(key.as_str().to_owned(), value.clone());
                }
            }
        }
        if here {
            break;
        }
    }
    state
}

/// The parts as `step` was given them
pub fn before(steps: &Value, step: &str) -> Object {
    applied(steps, step, false)
}

/// The parts as `step` left them
pub fn after(steps: &Value, step: &str) -> Object {
    applied(steps, step, true)
}
