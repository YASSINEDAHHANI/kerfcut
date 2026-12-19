from kerfcut.models import Decision
from kerfcut.pipeline import takes

from conftest import make_island


def kept(decisions):
    return {d.island_id for d in decisions if d.keep}


def test_english_false_start_and_cue(cfg):
    islands = [
        make_island(0, 0.5, 1.6, -8, "So the best way to"),
        make_island(1, 2.0, 2.4, -9, "sorry"),
        make_island(2, 3.0, 6.0, -7, "So the best way to start is with a plan"),
        make_island(3, 6.5, 9.0, -7, "and then you write it down"),
        make_island(4, 9.5, 9.9, -24, "yeah good"),
    ]
    d = takes.rule_decisions(islands, cfg)
    assert kept(d) == {2, 3}


def test_clean_recording_is_left_alone(cfg):
    islands = [
        make_island(0, 0.0, 2.0, -8, "Welcome back to the channel"),
        make_island(1, 2.4, 5.0, -7, "today we look at three cameras"),
        make_island(2, 5.5, 8.0, -8, "the first camera is the cheapest"),
        make_island(3, 8.4, 11.0, -7, "the second camera is the lightest"),
    ]
    assert kept(takes.rule_decisions(islands, cfg)) == {0, 1, 2, 3}


def test_darija_retakes_rules(cfg, darija):
    """The rule-based picker on a real shoot: every shipped phrase is kept, almost all junk is dropped."""
    d = takes.rule_decisions(darija["islands"], cfg)
    got, want = kept(d), set(darija["expected_keep"])
    assert want <= got, f"wrongly dropped: {sorted(want - got)}"
    # Remaining extras are chatter before the content starts, which needs a language model or --drop.
    extras = got - want
    assert extras <= {0, 1, 3, 6}, f"unexpected extras: {sorted(extras)}"


def test_restart_with_misheard_first_word(cfg):
    """The ASR heard the opening word differently in each take ('الا' / 'الو'): still one line, retaken."""
    islands = [
        make_island(0, 15.6, 18.3, -7, "الا كنتي ناويه ديري بليزو صافي نبدا"),
        make_island(1, 18.6, 24.2, -7, "الو كنتي ناويه ديري بليزيونسيونس ديبيلاسيون لكور كومبلي"),
    ]
    assert kept(takes.rule_decisions(islands, cfg)) == {1}


def test_darija_warmup_cues(cfg):
    islands = [
        make_island(0, 6.9, 7.8, -8, "صافي جكوموس"),
        make_island(1, 10.1, 11.5, -8, "الحم احم"),
        make_island(2, 14.3, 14.8, -8, "ممتازن"),
        make_island(3, 18.6, 24.2, -7, "الا كنتي ناويه ديري سيونس ديبيلاسيون لكور كومبلي"),
    ]
    assert kept(takes.rule_decisions(islands, cfg)) == {3}


def test_off_mic_repeats_never_make_a_retake(cfg):
    """The ASR wrote the same sentence twice over room noise: no retake span, the line between stays."""
    ghost = "ماكاتبقاش فيا هاد انيا غادي يخلي ليها بزاف ديال لفلوس"
    islands = [
        make_island(0, 0.0, 2.0, -8, "first line of the video here"),
        make_island(1, 3.0, 3.2, -27, ghost),
        make_island(2, 4.0, 7.0, -7, "a line said only once and kept"),
        make_island(3, 8.0, 8.2, -29, ghost),
        make_island(4, 9.0, 12.0, -8, "the closing line of this video"),
    ]
    assert kept(takes.rule_decisions(islands, cfg)) == {0, 2, 4}


def test_overrides_win():
    d = [Decision(0, True), Decision(1, False, "x"), Decision(2, True)]
    out = takes.apply_overrides(d, keep={1}, drop={2})
    assert [x.keep for x in out] == [True, True, False]


def test_parse_ids():
    assert takes.parse_ids("3,5,10-12") == {3, 5, 10, 11, 12}
    assert takes.parse_ids(None) == set()


def test_llm_decisions_uses_one_compact_request(darija, cfg):
    calls = []

    class FakeLLM:
        name = "fake"

        def complete(self, system, user):
            calls.append(user)
            return '```json\n{"keep": "8,12-13"}\n```'

    rules = takes.rule_decisions(darija["islands"], cfg)
    d = takes.llm_decisions(darija["islands"], FakeLLM(), rules)
    assert kept(d) == {8, 12, 13}
    assert len(calls) == 1
    by_rule = {r.island_id: r for r in rules}
    sent = {int(line.split("|")[0].rstrip("x")) for line in calls[0].splitlines()}
    settled = {i.id for i in darija["islands"] if not i.text or by_rule[i.id].reason.startswith("off-mic")}
    assert settled and not sent & settled  # noise and off-mic voices cost no tokens
    assert "false start" in d[7].reason  # the rules' reason is better than 'not chosen'
    assert d[14].reason == "not chosen by fake"
