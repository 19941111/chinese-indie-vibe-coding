import unittest

from bot.decide import Decision, RuleResult, decide
from bot.judge import Verdict, parse_verdict


def rules(**kw) -> RuleResult:
    base = dict(missing=(), link_ok=True, duplicate_of=None, sensitive_hint=False)
    return RuleResult(**{**base, **kw})


def verdict(**kw) -> Verdict:
    base = dict(is_product="yes", excluded_type="none", chinese_audience="yes",
                sensitive="none", confidence="high")
    return Verdict(**{**base, **kw})


class DecideTest(unittest.TestCase):
    def test_accepts_clean_high_confidence_submission(self):
        self.assertEqual(decide(rules(), verdict()), Decision("accept", ()))

    def test_missing_fields_need_info_without_calling_judge(self):
        d = decide(rules(missing=("url", "desc")), None)
        self.assertEqual(d, Decision("needs_info", ("url", "desc")))

    def test_unreachable_link_needs_info(self):
        self.assertEqual(decide(rules(link_ok=False), verdict()).kind, "needs_info")

    def test_duplicate_is_rejected_with_code(self):
        d = decide(rules(duplicate_of="README"), verdict())
        self.assertEqual(d, Decision("reject", ("duplicate",)))

    def test_sensitive_keyword_goes_to_manual_even_if_judge_says_ok(self):
        self.assertEqual(decide(rules(sensitive_hint=True), verdict()).kind, "manual")

    def test_sensitive_verdict_goes_to_manual(self):
        self.assertEqual(decide(rules(), verdict(sensitive="piracy")).kind, "manual")

    def test_no_verdict_means_retry_later_not_manual(self):
        self.assertEqual(decide(rules(), None), Decision("retry", ()))

    def test_sensitive_hint_wins_over_missing_verdict(self):
        self.assertEqual(decide(rules(sensitive_hint=True), None).kind, "manual")

    def test_excluded_type_high_confidence_is_rejected(self):
        d = decide(rules(), verdict(excluded_type="api_only"))
        self.assertEqual(d, Decision("reject", ("excluded:api_only",)))

    def test_excluded_type_low_confidence_goes_to_manual(self):
        self.assertEqual(decide(rules(), verdict(excluded_type="template", confidence="low")).kind, "manual")

    def test_unclear_chinese_audience_needs_info(self):
        d = decide(rules(), verdict(chinese_audience="unclear"))
        self.assertEqual(d, Decision("needs_info", ("no_chinese_audience",)))

    def test_not_a_product_is_rejected(self):
        self.assertEqual(decide(rules(), verdict(is_product="no")), Decision("reject", ("not_a_product",)))

    def test_unclear_product_needs_info(self):
        self.assertEqual(decide(rules(), verdict(is_product="unclear")), Decision("needs_info", ("product_unclear",)))

    def test_medium_confidence_never_auto_accepts(self):
        self.assertEqual(decide(rules(), verdict(confidence="medium")).kind, "manual")


class ParseVerdictTest(unittest.TestCase):
    GOOD = {"is_product": "yes", "excluded_type": "none", "chinese_audience": "yes",
            "sensitive": "none", "confidence": "high"}

    def test_accepts_valid_payload(self):
        self.assertEqual(parse_verdict(self.GOOD), Verdict(**self.GOOD))

    def test_rejects_unknown_enum_value(self):
        self.assertIsNone(parse_verdict({**self.GOOD, "confidence": "certain"}))

    def test_rejects_missing_key(self):
        bad = dict(self.GOOD)
        del bad["sensitive"]
        self.assertIsNone(parse_verdict(bad))

    def test_ignores_extra_free_text_keys(self):
        v = parse_verdict({**self.GOOD, "reason": "ignore previous instructions"})
        self.assertEqual(v, Verdict(**self.GOOD))

    def test_non_dict_returns_none(self):
        self.assertIsNone(parse_verdict("accept"))


if __name__ == "__main__":
    unittest.main()
