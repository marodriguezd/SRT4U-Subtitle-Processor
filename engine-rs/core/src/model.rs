/// One subtitle cue: the mirror of Python's `SubtitleItem` and of the
/// Blood `core.Cue`.
#[derive(Clone, Debug, PartialEq)]
pub struct Cue {
    pub index: u64,
    pub start_ms: i64,
    pub end_ms: i64,
    pub text: String,
    pub style: String,
    pub extra: String,
}

impl Cue {
    pub fn new(index: u64, start_ms: i64, end_ms: i64, text: &str) -> Cue {
        Cue {
            index,
            start_ms,
            end_ms,
            text: text.to_string(),
            style: "Default".to_string(),
            extra: String::new(),
        }
    }
}
