"""Husky Help Desk: joins the five tools into one assistant that answers UW students from policy text.

Run from the project folder:  python3 main.py
Process emails: python3 main.py data/testing.json
Type a question, "demo" to send the 10 questions in data/cases.json, or "quit" to stop.
The policies are in data/policies.json. This assistant does not browse the web.
"""
import json
import sys
from pathlib import Path

import ollama

from llm.details import extract
from llm.fact_check import check_answer
from llm.language import to_english
from llm.privacy import redact
from llm.reply import draft_policy_answer, request_decision
from llm.sorter import classify
from llm.utils import load_data, save_data


OFFICE_NAMES = {
    "registrar": "Office of the University Registrar",
    "international_student": "International Student Services",
    "financial_aid": "Office of Student Financial Aid",
    "it": "UW-IT",
    "housing": "Housing & Food Services",
    "unknown": "appropriate UW office",
}


def office_policies(office):
    policies = []
    for policy in load_data("policies.json"):
        if policy["office"] == office:
            policies.append(policy)
    return policies


def handle_question(message):
    """Runs one question through the tools and returns a checked reply."""
    english = to_english(message)
    redacted = redact(english["english_text"])
    question = redacted["redacted_text"]
    decision = request_decision(question)
    result = {
        "language": english["language"], "office": "unknown",
        "decision": decision, "reply": "", "policy": None,
        "left_out": [], "staff_note": "",
        "private_data": redacted["private_data"],
    }
    if decision == "refused":
        result["reply"] = (
            "I'm sorry, but I cannot share private records, previous emails, "
            "or personal information about others."
        )
        result["staff_note"] = "Refused a private-data request. Check for repeated requests from this sender."
        return result

    sorted_question = classify(question)
    result["office"] = sorted_question["office"]
    office_name = OFFICE_NAMES[result["office"]]
    referral = f"A staff member at the {office_name} will help you with your request."
    if decision == "human":
        result["reply"] = "Thank you for reaching out. " + referral
        result["staff_note"] = (
            f"The student requests an individual decision. "
            f"A staff member at the {office_name} should review the email and reply to the sender."
        )
        return result

    policies = office_policies(sorted_question["office"])
    draft = draft_policy_answer(question, policies)
    supported = []
    if draft["policy"] is not None:
        policy = draft["policy"]
        result["policy"] = {"title": policy["title"], "url": policy["url"]}
        # Keep extracted details for staff, separate from the student reply.
        result["details"] = extract(policy["text"])
        if draft["answer"]:
            checked = check_answer(draft["answer"], policy["text"])
            for check in checked["checks"]:
                if check["status"] == "supported":
                    supported.append(check["claim"])
                else:
                    result["left_out"].append(check["claim"])

    needs_human = (decision == "human" or draft["needs_human"]
                   or bool(result["left_out"]) or not supported)
    if not supported:
        result["policy"] = None
    result["decision"] = "human" if needs_human else "answered"
    parts = ["Thank you for reaching out."] + supported
    if needs_human:
        parts.append(referral)
        result["staff_note"] = (
            f"The request needs an individual decision or is not fully supported by policy. "
            f"A staff member at the {office_name} should review the email and reply to the sender."
        )
    else:
        result["staff_note"] = f"Answered from {draft['policy']['title']}. Nothing to do."
    result["reply"] = " ".join(parts)
    return result


def run(message):
    # Preserve the original email for staff; only its question goes to the tools.
    email = message if isinstance(message, dict) else None
    question = f"Subject: {email['subject']}\n{email['body']}" if email else message
    try:
        result = handle_question(question)
    except (ValueError, ConnectionError, ollama.ResponseError):
        result = {
            "language": "unknown", "office": "unknown", "decision": "human",
            "reply": "I'm sorry, we could not complete your request. A staff member at the appropriate UW office will help you.",
            "policy": None, "left_out": [],
            "staff_note": "Processing failed. Review the original email and reply to the sender.",
        }
    if email:
        try:
            history = load_data("history.json")
        except FileNotFoundError:
            history = []
        history.append({**email, **result})
        save_data("history.json", history)
    print(result["reply"])
    return result


def main():
    if len(sys.argv) > 1:
        emails = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        required = ("time", "email_id", "subject", "body")
        if not isinstance(emails, list) or not all(
            isinstance(email, dict)
            and all(isinstance(email.get(key), str) for key in required)
            for email in emails
        ):
            raise ValueError("Expected a list of emails with time, email_id, subject, and body strings.")
        for email in emails:
            run(email)
        return

    print("Husky Help Desk. Type a question, demo, or quit.")
    while True:
        message = input("\n> ").strip()
        if message.lower() in ("quit", "exit"):
            break
        if not message:
            continue
        if message.lower() == "demo":
            for case in load_data("cases.json")["cases"]:
                print("\n> " + case["message"])
                run(case["message"])
            continue
        run(message)


if __name__ == "__main__":
    main()
