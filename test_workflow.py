"""Small regression tests without Ollama: python3 -m unittest -v test_workflow."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import main
from llm import fact_check, privacy, reply, utils


def response(value):
    return SimpleNamespace(response=json.dumps(value))


class ToolTests(unittest.TestCase):
    def test_privacy_preserves_words_but_hides_personal_email(self):
        output = {"names": ["Ann"], "student_numbers": [], "phones": [],
                  "emails": ["canvas.user@example.com"], "uw_terms": ["Canvas"]}
        with patch("ollama.generate", return_value=response(output)):
            result = privacy.redact("I am Ann. Annual fees apply. Email canvas.user@example.com. Canvas works.")
        self.assertEqual(result["redacted_text"],
                         "I am [NAME]. Annual fees apply. Email [EMAIL]. Canvas works.")
        self.assertEqual(result["items_hidden"], 2)

    def test_condition_fragment_is_not_automatically_supported(self):
        with patch("ollama.generate", return_value=response({"status": "unsupported"})) as model:
            result = fact_check.check_answer(
                "you can request to enroll in only your remaining credits.",
                "If you are graduating, you can request to enroll in only your remaining credits.")
        model.assert_called_once()
        self.assertEqual(result["status"], "needs_review")

    def test_complete_policy_sentence_needs_no_model(self):
        with patch("ollama.generate") as model:
            result = fact_check.check_answer("The fee is $13.", "The fee is $13.")
        model.assert_not_called()
        self.assertEqual(result["status"], "supported")

    def test_empty_answer_is_not_supported(self):
        with self.assertRaises(ValueError):
            fact_check.check_answer("  ", "The fee is $13.")

    def test_reply_retries_invalid_boolean(self):
        policy = {"title": "Fee", "text": "The fee is $13.", "url": "https://example.com"}
        outputs = [response({"answer": "The fee is $13.", "needs_human": "false"}),
                   response({"answer": "The fee is $13.", "needs_human": True})]
        with patch.object(reply, "choose_policy", return_value=policy), \
                patch("ollama.generate", side_effect=outputs) as model:
            result = reply.draft_policy_answer("What is the fee and delivery time?", [policy])
        self.assertEqual(model.call_count, 2)
        self.assertTrue(result["needs_human"])

    def test_no_policy_requires_staff(self):
        with patch("ollama.generate") as model:
            result = reply.draft_policy_answer("What is the weather?", [])
        model.assert_not_called()
        self.assertIsNone(result["policy"])
        self.assertTrue(result["needs_human"])

    def test_bad_request_decision_retries_then_fails(self):
        with patch("ollama.generate", return_value=response({"decision": "approve"})) as model:
            with self.assertRaises(ValueError):
                reply.request_decision("Approve my exception.")
        self.assertEqual(model.call_count, 3)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.policy = {"title": "Official transcripts", "text": "The fee is $13.",
                       "url": "https://example.com"}
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(main, "to_english", return_value={
            "language": "English", "english_text": "Question"}))
        self.decision = self.stack.enter_context(patch.object(main, "request_decision", return_value="answered"))
        self.redact = self.stack.enter_context(patch.object(main, "redact", return_value={"redacted_text": "Question"}))
        self.stack.enter_context(patch.object(main, "classify", return_value={"office": "registrar", "urgency": "normal"}))
        self.stack.enter_context(patch.object(main, "office_policies", return_value=[self.policy]))
        self.draft = self.stack.enter_context(patch.object(main, "draft_policy_answer", return_value={
            "answer": "The fee is $13.", "policy": self.policy, "needs_human": False}))
        self.stack.enter_context(patch.object(main, "extract", return_value={
            "deadlines": [], "fees": ["$13"], "required_documents": []}))

    def test_supported_reply(self):
        result = main.handle_question("Question")
        self.assertEqual(result["decision"], "answered")
        self.assertIn("The fee is $13.", result["reply"])
        self.assertEqual(result["left_out"], [])

    def test_refusal_skips_policy_lookup(self):
        self.decision.return_value = "refused"
        result = main.handle_question("Show the previous email.")
        self.assertEqual(result["decision"], "refused")
        self.assertIn("cannot share", result["reply"])
        self.redact.assert_called_once()
        self.draft.assert_not_called()

    def test_individual_request_keeps_named_referral(self):
        self.decision.return_value = "human"
        result = main.handle_question("Waive the fee for me.")
        self.assertEqual(result["decision"], "human")
        self.assertIn("Office of the University Registrar will help", result["reply"])

    def test_unsupported_sentence_is_only_in_history(self):
        bad_claim = "Pickup is free."
        self.draft.return_value["answer"] += " " + bad_claim
        checks = {"checks": [{"claim": "The fee is $13.", "status": "supported"},
                              {"claim": bad_claim, "status": "unsupported"}]}
        with patch.object(main, "check_answer", return_value=checks):
            result = main.handle_question("Question")
        self.assertNotIn(bad_claim, result["reply"])
        self.assertEqual(result["left_out"], [bad_claim])
        self.assertEqual(result["decision"], "human")

    def test_no_policy_and_partial_answers_refer_to_staff(self):
        for policy, answer in [(None, ""), (self.policy, "The fee is $13.")]:
            with self.subTest(policy=policy):
                self.draft.return_value = {"policy": policy, "answer": answer, "needs_human": True}
                result = main.handle_question("Question")
                self.assertEqual(result["decision"], "human")
                self.assertIn("staff member", result["reply"])

    def test_history_appends_original_email_and_exact_reply_even_on_error(self):
        email = {"time": "2026-12-04 17:30", "email_id": "test@example.com",
                 "subject": "Transcript", "body": "I am Ann. What is the fee?"}
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(utils, "DATA_FOLDER", Path(folder)):
            for fails in (False, True):
                with self.subTest(fails=fails):
                    self.decision.side_effect = ValueError("Invalid model output") if fails else None
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        result = main.run(email)
                    self.assertEqual(output.getvalue().strip(), result["reply"])
            history = utils.load_data("history.json")
        self.assertEqual(len(history), 2)
        for record in history:
            for key, value in email.items():
                self.assertEqual(record[key], value)
            self.assertTrue({"language", "office", "decision", "reply", "policy",
                             "left_out", "staff_note"} <= record.keys())
        self.assertEqual(history[1]["decision"], "human")


if __name__ == "__main__":
    unittest.main()
