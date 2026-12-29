//! Ported from `engine/core/handmatch_tests.blood`.
//! The Blood suite asserts hand == regex-Cleaner; here the cleaner IS
//! the hand matchers, so the tests assert the verdicts directly. The
//! expected values are the Blood engine's own verdicts (verified
//! against the Blood suite): they agree with the Python oracle on
//! every line except "Music: [music] playing", where the Blood
//! engine's combined whole-line pattern fires on the bracketed token
//! mid-line and Python's fullmatch does not — a pre-existing
//! Blood/Python divergence the twin reproduces from its spec.

use srt4u_engine_core::handmatch::is_spam_line_hand;

fn check(line: &str, want: bool) {
    assert_eq!(is_spam_line_hand(line), want, "line: {line:?}");
}

#[test]
fn hand_matches_on_the_cleaning_corpus() {
    check("Subtitled by AnimeFansubPro", true);
    check("SUBTITULADO POR ALGUIEN", true);
    check("Subtítulos sincronizados por alguien", true);
    check("Traducción de alguien", true);
    check("www.city.com", true);
    check("https://example.org/path", true);
    check("t.me/channel", true);
    check("telegram: @channel", true);
    check("YTS.MX", true);
    check("rarbg", true);
    check("opensubtitles.org", true);
    check("♪", true);
    check("♪ music ♪", true);
    check("[music]", true);
    check("(music playing)", true);
    check("We compress knowledge for you!", true);
    check("Visit us at www.site.org for more.", true);
    check("Please download from t.me/x", true);
    check("Watch this free online HD movie now", true);
    check("Your free subtitles are available on our site", true);
    check("Donate to our project", true);
    check("Rate this movie on IMDb", true);
    check("I went to www.city.com yesterday.", false);
    check("The rarbg group released it.", false);
    check("I downloaded it from opensubtitles.", false);
    check("Hello, how are you?", false);
    check("Señor, ¿qué pasa?", false);
    check("♪ La la la ♪", false);
    check("", false);
    check("   ", false);
    check("♪ Música ♪", false);
    check("♪ música ♪", true);
    check("Visita t.me/canalspam para descargar mas", false);
}

#[test]
fn hand_matches_on_adversarial_lines() {
    check("Sincronizados por Grupo", false);
    check("syncronized by someone", false);
    check("Synchronized by Team X", true);
    check("descargadoo de internet", false);
    check("Descargada de la web", true);
    check("Downloaded from the site", true);
    check("por favor descarga en http://ejemplo.com", false);
    check("por favor visit www.example.com now", true);
    check("please download from www.example.com", true);
    check("Visit our site at telegram", true);
    check("watch online free movies at the place", true);
    check("Watch this now in hd quality", true);
    check("Full movie available here", true);
    check("full episode watch now", true);
    check("Your free subtitles are available now", true);
    check("our subs provided by us", true);
    check("Donate to our project please", true);
    check("Support this channel now", true);
    check("Rate this movie", true);
    check("release: GroupName presents", true);
    check("Release: X", true);
    check("uploaded by User", false);
    check("Uploads from Studio", true);
    check("https://example.com/file", true);
    check("http://x", true);
    check("www.example.co.uk", true);
    check("www.example.c", false);
    check("t.me/canal123", true);
    check("joinchat/AbC-123_x", true);
    check("Telegram: @canal", true);
    check("telegram @user_name", true);
    check("YTS.MX", true);
    check("rarbg", true);
    check("opensubtitles.org", true);
    check("YIFY", true);
    check("subscene.com", true);
    check("yts", true);
    check("♪ Music ♪", false);
    check("♪ música ♪", true);
    check("♪♪♪", true);
    check("♫♫", true);
    check("-♪ soundtrack ♪-", true);
    check("~♪~", false);
    check("♪ instrumental ♪", false);
    check("♪ song ♪", true);
    check("[MUSIC PLAYING]", true);
    check("(music)", true);
    check("Music: [music] playing", true);
    check("We compress knowledge for you!", true);
    check("we compress knowledge for you", true);
    check("Subtitled by: John", true);
    check("[Subtitled by John]", true);
    check("(SUBTITULADO POR EQUIPO)", true);
    check("Subtítulos sincronizados por Ana", true);
    check("Traducción de María", true);
    check("Ripped by YIFY", true);
    check("Encoded by Me", true);
    check("Hello world", false);
    check("Just a normal subtitle line.", false);
    check("Visit the city of Telegram in Spain", true);
    check("Please rate this video on www.example.com", true);
    check("Available now at www.example.com", true);
    check("Disponible en t.me/canal", true);
    check("Get it at http://example.com", true);
    check("The music was lovely", false);
    check("[sighs]", false);
    check("www.example.com is a website", false);
    check("Check http://example.com for info", false);
}
