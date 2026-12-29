//! Hand-written matchers for the cleaner's 32 patterns, ported from the
//! Blood `core.handmatch`: direct code-point scans replacing the regex
//! engine on the hot path, with the same verdicts and short-circuits.

use crate::model::Cue;

fn cps_of(s: &str) -> Vec<u32> {
    s.chars().map(|c| c as u32).collect()
}

fn lower_cps(cps: &[u32]) -> Vec<u32> {
    cps.iter()
        .map(|&c| {
            if (65..=90).contains(&c) || ((0xC0..=0xDE).contains(&c) && c != 0xD7) {
                c + 32
            } else {
                c
            }
        })
        .collect()
}

fn is_ws(c: u32) -> bool {
    c == 32
        || c == 9
        || c == 10
        || c == 13
        || c == 0x0B
        || c == 0x0C
        || c == 0x85
        || c == 0xA0
        || (0x1C..=0x1F).contains(&c)
}

fn is_word(c: u32) -> bool {
    if c < 128 {
        (48..=57).contains(&c) || (65..=90).contains(&c) || (97..=122).contains(&c) || c == 95
    } else {
        !(c == 0xA1
            || c == 0xAB
            || c == 0xBB
            || c == 0xBF
            || c == 0xA9
            || c == 0xAE
            || c == 0xB7
            || c == 0xD7
            || c == 0xF7
            || c == 0x2026
            || (0x2018..=0x201F).contains(&c))
    }
}

fn skip_ws(v: &[u32], pos: usize) -> usize {
    let mut p = pos;
    while p < v.len() && is_ws(v[p]) {
        p += 1;
    }
    p
}

fn skip_ws_plus(v: &[u32], pos: usize) -> Option<usize> {
    if pos < v.len() && is_ws(v[pos]) {
        Some(skip_ws(v, pos))
    } else {
        None
    }
}

fn eat(v: &[u32], pos: usize, lit: &str) -> Option<usize> {
    // The literal is compared char by char: decoding it into a fresh
    // vector per probe (as the Blood source does) dominated the job.
    let mut p = pos;
    for c in lit.chars() {
        if p >= v.len() || v[p] != c as u32 {
            return None;
        }
        p += 1;
    }
    Some(p)
}

/// First alternative that eats wins; there is no backtracking, and the
/// alternative lists are ordered longest-first on purpose.
fn eat_any(v: &[u32], pos: usize, lits: &[&str]) -> Option<usize> {
    for lit in lits {
        if let Some(p) = eat(v, pos, lit) {
            return Some(p);
        }
    }
    None
}

fn boundary(v: &[u32], pos: usize) -> bool {
    pos >= v.len() || !is_word(v[pos])
}

fn contains_lit(v: &[u32], from: usize, lit: &str) -> Option<usize> {
    let lit_len = lit.chars().count();
    if lit_len == 0 || v.len() < lit_len {
        return None;
    }
    let mut i = from;
    while i + lit_len <= v.len() {
        if v[i..].iter().zip(lit.chars()).all(|(&a, c)| a == c as u32) {
            return Some(i);
        }
        i += 1;
    }
    None
}

fn find_word(v: &[u32], from: usize, word: &str) -> bool {
    find_word_range(v, from, v.len(), word)
}

fn find_word_range(v: &[u32], lo: usize, hi: usize, word: &str) -> bool {
    // Word occurrence fully inside [lo, hi); the edges count as boundaries
    // (callers guarantee a non-word char or a line edge just outside).
    let word_len = word.chars().count();
    let mut at = contains_lit(v, lo, word);
    while let Some(i) = at {
        if i + word_len > hi {
            return false;
        }
        let before_ok = i == lo || !is_word(v[i - 1]);
        let after = i + word_len;
        let after_ok = after == hi || !is_word(v[after]);
        if before_ok && after_ok {
            return true;
        }
        at = contains_lit(v, i + 1, word);
    }
    false
}

fn credit_prefix(v: &[u32]) -> usize {
    let mut p = 0;
    if p < v.len() && (v[p] == 91 || v[p] == 40) {
        p += 1;
    }
    skip_ws(v, p)
}

fn after_by(v: &[u32], pos: usize) -> bool {
    let Some(p) = skip_ws_plus(v, pos) else {
        return false;
    };
    let Some(q) = eat(v, p, "by") else {
        return false;
    };
    boundary(v, q)
}

fn whole_credits(l: &[u32]) -> bool {
    let base = credit_prefix(l);
    // 1/12: subtitled? by
    if let Some(p0) = eat(l, base, "subtitle") {
        let mut p = p0;
        if p < l.len() && l[p] == 100 {
            p += 1;
        }
        if after_by(l, p) {
            return true;
        }
    }
    // 2: subtitulad[oa]s? (por|de)
    if let Some(p0) = eat(l, base, "subtitulad") {
        if let Some(p) = eat_any(l, p0, &["o", "a"]) {
            let mut q = p;
            if q < l.len() && l[q] == 115 {
                q += 1;
            }
            if let Some(r) = skip_ws_plus(l, q) {
                if let Some(s) = eat_any(l, r, &["por", "de"]) {
                    if boundary(l, s) {
                        return true;
                    }
                }
            }
        }
    }
    // 3: subt[ií]tulos (por|de|sincronizad[oa]s? por)
    if let Some(p0) = eat(l, base, "subt") {
        if let Some(p) = eat_any(l, p0, &["i", "í"]) {
            if let Some(q) = eat(l, p, "tulos") {
                if let Some(r) = skip_ws_plus(l, q) {
                    if let Some(s) = eat_any(l, r, &["por", "de"]) {
                        if boundary(l, s) {
                            return true;
                        }
                    }
                    if let Some(s0) = eat(l, r, "sincronizad") {
                        if let Some(s) = eat_any(l, s0, &["o", "a"]) {
                            let mut t = s;
                            if t < l.len() && l[t] == 115 {
                                t += 1;
                            }
                            if let Some(u) = skip_ws_plus(l, t) {
                                if let Some(w) = eat(l, u, "por") {
                                    if boundary(l, w) {
                                        return true;
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    // 4: traducción (de|por)
    if let Some(p0) = eat(l, base, "traducci") {
        if let Some(p) = eat_any(l, p0, &["o", "ó"]) {
            if let Some(q) = eat(l, p, "n") {
                if let Some(r) = skip_ws_plus(l, q) {
                    if let Some(s) = eat_any(l, r, &["de", "por"]) {
                        if boundary(l, s) {
                            return true;
                        }
                    }
                }
            }
        }
    }
    // 5/6: ripped by / encoded by
    if let Some(p) = eat_any(l, base, &["ripped", "encoded"]) {
        if after_by(l, p) {
            return true;
        }
    }
    // 7: sync(ed|hronized|hronizado|hronizada|hronizados|hronizadas) by
    if let Some(p0) = eat(l, base, "sync") {
        if let Some(p) = eat_any(
            l,
            p0,
            &[
                "hronizados",
                "hronizadas",
                "hronizado",
                "hronizada",
                "hronized",
                "ed",
            ],
        ) {
            if after_by(l, p) {
                return true;
            }
        }
    }
    // 8: (downloaded|descargad[oa]o?) from
    if let Some(p) = eat_any(
        l,
        base,
        &[
            "downloaded",
            "descargadoo",
            "descargadao",
            "descargado",
            "descargada",
        ],
    ) {
        if let Some(r) = skip_ws_plus(l, p) {
            if let Some(s) = eat(l, r, "from") {
                if boundary(l, s) {
                    return true;
                }
            }
        }
    }
    // 9: descargad[oa]s? de
    if let Some(p0) = eat(l, base, "descargad") {
        if let Some(p) = eat_any(l, p0, &["o", "a"]) {
            let mut q = p;
            if q < l.len() && l[q] == 115 {
                q += 1;
            }
            if let Some(r) = skip_ws_plus(l, q) {
                if let Some(s) = eat(l, r, "de") {
                    if boundary(l, s) {
                        return true;
                    }
                }
            }
        }
    }
    // 10: release\s*:\s*\S+
    if let Some(p0) = eat(l, base, "release") {
        let p = skip_ws(l, p0);
        if p < l.len() && l[p] == 58 {
            let q = skip_ws(l, p + 1);
            if q < l.len() && !is_ws(l[q]) {
                return true;
            }
        }
    }
    // 11: uploads? (by|from)
    if let Some(p0) = eat(l, base, "upload") {
        let mut p = p0;
        if p < l.len() && l[p] == 115 {
            p += 1;
        }
        if let Some(r) = skip_ws_plus(l, p) {
            if let Some(s) = eat_any(l, r, &["by", "from"]) {
                if boundary(l, s) {
                    return true;
                }
            }
        }
    }
    false
}

fn domain_tail_ok(l: &[u32], pos: usize) -> bool {
    // [a-z0-9-]+(.[a-z0-9-]+)*.[a-z]{2,} consuming exactly to the end.
    let mut labels: u64 = 0;
    let mut last_start: usize = 0;
    let mut last_len: usize = 0;
    let mut p = pos;
    while p < l.len() {
        let start = p;
        let mut n: usize = 0;
        while p < l.len()
            && ((97..=122).contains(&l[p]) || (48..=57).contains(&l[p]) || l[p] == 45)
        {
            p += 1;
            n += 1;
        }
        if n == 0 {
            return false;
        }
        labels += 1;
        last_start = start;
        last_len = n;
        if p < l.len() {
            if l[p] != 46 {
                return false;
            }
            p += 1;
            if p >= l.len() {
                return false;
            }
        }
    }
    if labels < 2 || last_len < 2 {
        return false;
    }
    (last_start..last_start + last_len).all(|i| (97..=122).contains(&l[i]))
}

fn whole_urls(l: &[u32]) -> bool {
    // 13: https?://\S+$
    if let Some(p0) = eat(l, 0, "http") {
        let mut p = p0;
        if p < l.len() && l[p] == 115 {
            p += 1;
        }
        if let Some(q) = eat(l, p, "://") {
            if q < l.len() && l[q..].iter().all(|&c| !is_ws(c)) {
                return true;
            }
        }
    }
    // 14: www.domain
    if let Some(p) = eat(l, 0, "www.") {
        if domain_tail_ok(l, p) {
            return true;
        }
    }
    // 15/16: t.me/<token> / joinchat/<token>
    let token_prefix = eat(l, 0, "t.me/").or_else(|| eat(l, 0, "joinchat/"));
    if let Some(prefix) = token_prefix {
        if prefix < l.len()
            && l[prefix..].iter().all(|&c| {
                (48..=57).contains(&c)
                    || (65..=90).contains(&c)
                    || (97..=122).contains(&c)
                    || c == 95
                    || c == 45
            })
        {
            return true;
        }
    }
    // 17: telegram:?\s*@\w+$
    if let Some(p0) = eat(l, 0, "telegram") {
        let mut p = p0;
        if p < l.len() && l[p] == 58 {
            p += 1;
        }
        let q = skip_ws(l, p);
        if q < l.len() && l[q] == 64 {
            let r = q + 1;
            if r < l.len() && l[r..].iter().all(|&c| is_word(c)) {
                return true;
            }
        }
    }
    // 18: brand[\w.-]* (the optional .tld tail is subsumed by the class)
    let brands = ["opensubtitles", "addic7ed", "subscene", "rarbg", "yify", "yts"];
    for brand in brands {
        if let Some(p) = eat(l, 0, brand) {
            if l[p..].iter().all(|&c| is_word(c) || c == 46 || c == 45) {
                return true;
            }
        }
    }
    false
}

fn whole_music_marks(o: &[u32]) -> bool {
    // 20/21: ^♪+$ / ^♫+$
    if !o.is_empty() && (o[0] == 0x266A || o[0] == 0x266B) {
        let mark = o[0];
        if o.iter().all(|&c| c == mark) {
            return true;
        }
    }
    // 19: [-~]?♪\s*(middle without ♪/♫, keyword as a word)?♪[-~]?
    let mut p = 0;
    if p < o.len() && (o[p] == 45 || o[p] == 126) {
        p += 1;
    }
    if p >= o.len() || o[p] != 0x266A {
        return false;
    }
    let q = skip_ws(o, p + 1);
    let mut end = o.len();
    if end > q && (o[end - 1] == 45 || o[end - 1] == 126) {
        end -= 1;
    }
    if end <= q || o[end - 1] != 0x266A {
        return false;
    }
    let mid_end = end - 1;
    if o[q..mid_end].iter().any(|&c| c == 0x266A || c == 0x266B) {
        return false;
    }
    // The middle may be only whitespace (the optional group stays empty).
    if o[q..mid_end].iter().all(|&c| is_ws(c)) {
        return true;
    }
    let keywords = ["music", "música", "soundtrack", "theme", "song"];
    for word in keywords {
        if find_word_range(o, q, mid_end, word) {
            return true;
        }
    }
    false
}

fn bracket_music(l: &[u32], open: u32, close: u32) -> bool {
    let mut i = 0;
    while i < l.len() {
        if l[i] == open {
            let mut j = i + 1;
            while j < l.len() && l[j] != close {
                j += 1;
            }
            if j < l.len() {
                if let Some(at) = contains_lit(l, i + 1, "music") {
                    if at + 5 <= j {
                        return true;
                    }
                }
            }
            i = if j < l.len() { j + 1 } else { l.len() };
        } else {
            i += 1;
        }
    }
    false
}

fn whole_we_compress(l: &[u32]) -> bool {
    let Some(mut q) = eat(l, 0, "we") else {
        return false;
    };
    for word in ["compress", "knowledge", "for", "you"] {
        let Some(r) = skip_ws_plus(l, q) else {
            return false;
        };
        let Some(s) = eat(l, r, word) else {
            return false;
        };
        q = s;
    }
    if q < l.len() && l[q] == 33 {
        q += 1;
    }
    q == l.len()
}

fn domain_tail_loose(l: &[u32], pos: usize) -> bool {
    // A www. token inside a line: labels of [a-z0-9-] joined by dots with a
    // final [a-z]{2,} label; the token may end before whitespace/punct.
    let mut p = pos;
    let mut labels: u64 = 0;
    let mut last_len: usize = 0;
    let mut last_all_alpha = true;
    while p < l.len() {
        let mut n: usize = 0;
        let mut alpha = true;
        while p < l.len()
            && ((97..=122).contains(&l[p]) || (48..=57).contains(&l[p]) || l[p] == 45)
        {
            if !(97..=122).contains(&l[p]) {
                alpha = false;
            }
            p += 1;
            n += 1;
        }
        if n == 0 {
            break;
        }
        labels += 1;
        last_len = n;
        last_all_alpha = alpha;
        if p < l.len() && l[p] == 46 {
            p += 1;
        } else {
            break;
        }
    }
    labels >= 2 && last_len >= 2 && last_all_alpha
}

fn has_source_token(l: &[u32], from: usize) -> bool {
    // https?://\S+ — only the first occurrence of each scheme is tried,
    // exactly as the Blood scan does.
    for scheme in ["http://", "https://"] {
        if let Some(i) = contains_lit(l, from, scheme) {
            let after = i + scheme.len();
            if after < l.len() && !is_ws(l[after]) {
                return true;
            }
        }
    }
    // www.<domain>
    if let Some(i) = contains_lit(l, from, "www.") {
        if domain_tail_loose(l, i + 4) {
            return true;
        }
    }
    // t.me/\S+
    if let Some(i) = contains_lit(l, from, "t.me/") {
        if i + 5 < l.len() && !is_ws(l[i + 5]) {
            return true;
        }
    }
    // telegram (bare alternative in the pattern: plain substring)
    if contains_lit(l, from, "telegram").is_some() {
        return true;
    }
    // \b(brand)\b
    let brands = ["yts", "rarbg", "yify", "opensubtitles", "addic7ed", "subscene"];
    for brand in brands {
        if find_word(l, from, brand) {
            return true;
        }
    }
    false
}

fn promo_hand(l: &[u32]) -> bool {
    // P1: (please | por favor)? VERB\b .* TOKEN
    // P2: (please)? OPENER\b .* TOKEN  -- "por favor" is P1-only.
    let verbs = [
        "visit",
        "download",
        "watch",
        "stream",
        "get",
        "grab",
        "click",
        "support",
        "rate",
        "join",
        "order",
        "follow",
        "subscribe",
        "suscrib",
    ];
    let openers = ["available", "descargar", "descargalo", "descarga", "disponible"];
    let mut starts_p1: Vec<usize> = vec![0];
    let mut starts_p2: Vec<usize> = vec![0];
    if let Some(p) = eat(l, 0, "please") {
        if let Some(q) = skip_ws_plus(l, p) {
            starts_p1.push(q);
            starts_p2.push(q);
        }
    }
    if let Some(p) = eat(l, 0, "por") {
        if let Some(q) = skip_ws_plus(l, p) {
            if let Some(r) = eat(l, q, "favor") {
                if let Some(s) = skip_ws_plus(l, r) {
                    starts_p1.push(s);
                }
            }
        }
    }
    for start in &starts_p1 {
        for verb in verbs {
            if let Some(p) = eat(l, *start, verb) {
                if boundary(l, p) && has_source_token(l, p) {
                    return true;
                }
            }
        }
    }
    for start in &starts_p2 {
        for opener in openers {
            if let Some(p) = eat(l, *start, opener) {
                if boundary(l, p) && has_source_token(l, p) {
                    return true;
                }
            }
        }
    }
    // P3: (watch|stream)\s+(this|online|now|free)\b .*\b(free|online|hd|movie|film|episode|season)\b
    if let Some(p0) = eat_any(l, 0, &["watch", "stream"]) {
        if let Some(q) = skip_ws_plus(l, p0) {
            if let Some(r) = eat_any(l, q, &["this", "online", "now", "free"]) {
                if boundary(l, r) {
                    let seconds = ["free", "online", "hd", "movie", "film", "episode", "season"];
                    for word in seconds {
                        if find_word(l, r, word) {
                            return true;
                        }
                    }
                }
            }
        }
    }
    // P4: full\s+(movie|episode|season)\s+(available|watch|download|here|at|stream)\b
    if let Some(p0) = eat(l, 0, "full") {
        if let Some(q) = skip_ws_plus(l, p0) {
            if let Some(r) = eat_any(l, q, &["movie", "episode", "season"]) {
                if let Some(s) = skip_ws_plus(l, r) {
                    if let Some(t) = eat_any(
                        l,
                        s,
                        &["available", "watch", "download", "here", "at", "stream"],
                    ) {
                        if boundary(l, t) {
                            return true;
                        }
                    }
                }
            }
        }
    }
    false
}

fn ads_hand(l: &[u32]) -> bool {
    // A1: (your|our)\s+(free\s+)?(subtitle|subtitles|subs)\s+(are\s+)?(available|provided|offered)\b
    if let Some(p0) = eat_any(l, 0, &["your", "our"]) {
        if let Some(q0) = skip_ws_plus(l, p0) {
            let mut q = q0;
            if let Some(f) = eat(l, q, "free") {
                if let Some(g) = skip_ws_plus(l, f) {
                    q = g;
                }
            }
            if let Some(r) = eat_any(l, q, &["subtitles", "subtitle", "subs"]) {
                if let Some(s0) = skip_ws_plus(l, r) {
                    let mut s = s0;
                    if let Some(a) = eat(l, s, "are") {
                        if let Some(b) = skip_ws_plus(l, a) {
                            s = b;
                        }
                    }
                    if let Some(t) = eat_any(l, s, &["available", "provided", "offered"]) {
                        if boundary(l, t) {
                            return true;
                        }
                    }
                }
            }
        }
    }
    // A2: donate\s+(to\s+)?(our|this)\s+project\b
    if let Some(p0) = eat(l, 0, "donate") {
        if let Some(q0) = skip_ws_plus(l, p0) {
            let mut q = q0;
            if let Some(t0) = eat(l, q, "to") {
                if let Some(t1) = skip_ws_plus(l, t0) {
                    q = t1;
                }
            }
            if let Some(r) = eat_any(l, q, &["our", "this"]) {
                if let Some(s) = skip_ws_plus(l, r) {
                    if let Some(t) = eat(l, s, "project") {
                        if boundary(l, t) {
                            return true;
                        }
                    }
                }
            }
        }
    }
    // A3: support\s+(our|this)\s+(channel|project|subs)\b
    if let Some(p0) = eat(l, 0, "support") {
        if let Some(q) = skip_ws_plus(l, p0) {
            if let Some(r) = eat_any(l, q, &["our", "this"]) {
                if let Some(s) = skip_ws_plus(l, r) {
                    if let Some(t) = eat_any(l, s, &["channel", "project", "subs"]) {
                        if boundary(l, t) {
                            return true;
                        }
                    }
                }
            }
        }
    }
    // A4: rate\s+(this|our)\s+(movie|film|episode|video)\b
    if let Some(p0) = eat(l, 0, "rate") {
        if let Some(q) = skip_ws_plus(l, p0) {
            if let Some(r) = eat_any(l, q, &["this", "our"]) {
                if let Some(s) = skip_ws_plus(l, r) {
                    if let Some(t) = eat_any(l, s, &["movie", "film", "episode", "video"]) {
                        if boundary(l, t) {
                            return true;
                        }
                    }
                }
            }
        }
    }
    false
}

/// Classify one subtitle line as spam with hand-written matchers only.
/// Same verdicts and short-circuit order as the regex `Cleaner`.
pub fn is_spam_line_hand(line: &str) -> bool {
    let stripped = line.trim();
    if stripped.is_empty() {
        return false;
    }
    let original = cps_of(stripped);
    let lowered = lower_cps(&original);
    if whole_credits(&lowered)
        || whole_urls(&lowered)
        || whole_music_marks(&original)
        || bracket_music(&lowered, 91, 93)
        || bracket_music(&lowered, 40, 41)
        || whole_we_compress(&lowered)
    {
        return true;
    }
    if promo_hand(&lowered) {
        return true;
    }
    ads_hand(&lowered)
}

/// The whole-line group verdict on an already stripped line.
pub fn whole_matches_hand(stripped: &str) -> bool {
    let original = cps_of(stripped);
    let lowered = lower_cps(&original);
    whole_credits(&lowered)
        || whole_urls(&lowered)
        || whole_music_marks(&original)
        || bracket_music(&lowered, 91, 93)
        || bracket_music(&lowered, 40, 41)
        || whole_we_compress(&lowered)
}

/// The promotional group verdict on an already stripped line.
pub fn promo_matches_hand(stripped: &str) -> bool {
    let lowered = lower_cps(&cps_of(stripped));
    promo_hand(&lowered)
}

/// The advertisement group verdict on an already stripped line.
pub fn ads_matches_hand(stripped: &str) -> bool {
    let lowered = lower_cps(&cps_of(stripped));
    ads_hand(&lowered)
}

/// Clean one cue: (kept cue with a placeholder index, lines seen, deleted).
/// The caller assigns the final index; used by `clean_hand`.
pub fn clean_one_hand(item: &Cue) -> (Option<Cue>, u64, u64) {
    let mut kept: Vec<String> = Vec::new();
    let mut total: u64 = 0;
    let mut deleted: u64 = 0;
    for line in item.text.split('\n') {
        total += 1;
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        if is_spam_line_hand(line) {
            deleted += 1;
            continue;
        }
        kept.push(trimmed.to_string());
    }
    if kept.is_empty() {
        (None, total, deleted)
    } else {
        let mut cue = Cue::new(0, item.start_ms, item.end_ms, &kept.join("\n"));
        cue.style = item.style.clone();
        cue.extra = item.extra.clone();
        (Some(cue), total, deleted)
    }
}

/// `Cleaner.clean` with the hand matchers: identical outputs, no regex.
pub fn clean_hand(items: &[Cue]) -> (Vec<Cue>, u64, u64) {
    let mut out: Vec<Cue> = Vec::new();
    let mut total: u64 = 0;
    let mut deleted: u64 = 0;
    for item in items {
        let (kept, t, d) = clean_one_hand(item);
        total += t;
        deleted += d;
        if let Some(cue) = kept {
            let mut cue = cue;
            cue.index = out.len() as u64 + 1;
            out.push(cue);
        }
    }
    (out, total, deleted)
}
