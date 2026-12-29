//! The spam cleaner, ported from the Blood `core.cleaner`. The Blood
//! build runs the pattern tables through a regex engine; this twin runs
//! the hand-written matchers of `core.handmatch` instead — the pilot
//! measured them faster and byte-identical in verdicts.

use crate::handmatch;
use crate::model::Cue;

/// The spam matchers, mirroring the Python service's pattern lists.
pub struct Cleaner;

impl Cleaner {
    pub fn new() -> Cleaner {
        Cleaner
    }
}

impl Default for Cleaner {
    fn default() -> Self {
        Self::new()
    }
}

/// Classify one subtitle line as spam, with the Python verdicts.
pub fn is_spam_line(_c: &Cleaner, line: &str) -> bool {
    handmatch::is_spam_line_hand(line)
}

/// Profiling probe: the whole-line group's verdict on a stripped line.
pub fn whole_matches(_c: &Cleaner, stripped: &str) -> bool {
    handmatch::whole_matches_hand(stripped)
}

/// Profiling probe: the promotional group's verdict on a stripped line.
pub fn promo_matches(_c: &Cleaner, stripped: &str) -> bool {
    handmatch::promo_matches_hand(stripped)
}

/// Profiling probe: the advertisement group's verdict on a stripped line.
pub fn ads_matches(_c: &Cleaner, stripped: &str) -> bool {
    handmatch::ads_matches_hand(stripped)
}

/// Clean every cue: drop spam lines, strip kept lines, drop emptied cues,
/// reindex from 1. Returns (kept cues, total lines seen, deleted lines).
pub fn clean(_c: &Cleaner, items: &[Cue]) -> (Vec<Cue>, u64, u64) {
    handmatch::clean_hand(items)
}
