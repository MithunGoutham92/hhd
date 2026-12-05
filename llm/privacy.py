"""HHD.B Privacy: hides names, student numbers, phone numbers and email addresses before a question is saved.

Function: redact(text)

Input:
    text (str): a student's question in English.
    Sample: "I am Sam Lee, student number 2412345. How do I reset my UW NetID password?"

Output (dict):
    redacted_text (str): the text with each item replaced by [NAME], [STUDENT_NUMBER], [PHONE] or [EMAIL].
                         Names of UW offices, websites and systems (such as MyUW) stay.
    items_hidden (int): how many items were hidden.
    Sample: {"redacted_text": "I am [NAME], student number [STUDENT_NUMBER]. How do I reset my UW NetID password?",
             "items_hidden": 2}

Raises ValueError if the LLM's answer can't be used.
Test it: python3 llm/privacy.py      Score it: python3 score.py privacy
"""
import ollama

# This lets the file work both as "python3 llm/privacy.py" and as "from llm.privacy import ...".
if __package__:
    from .utils import read_json
else:
    from utils import read_json

PLACEHOLDERS = {"names": "[NAME]", "student_numbers": "[STUDENT_NUMBER]", "phones": "[PHONE]", "emails": "[EMAIL]"}
# The LLM sometimes lists these words as names. They are never names, so never hide them.
NOT_NAMES = ["someone", "somebody", "anyone", "everyone", "nobody", "neighbor", "neighbors",
             "owner", "resident", "residents", "we", "they", "i", "me", "my"]


#instruction = """TODO: say who the LLM is and what it must do."""
instruction = """You are a privacy assistant for the University of Washington
HuskyHelpDesk. Identify personal information in student questions so that
it can be hidden before the question is saved.
Only identify the information. Do not rewrite the question."""


#context = """TODO: the labels, rules and facts the LLM needs."""
context = """Find these four types of personal information:
1. names: Full names or clearly identified personal names.
2. student_numbers: Student identification numbers.
3. phones: Personal telephone numbers.
4. emails: Personal email addresses.

Also identify uw_terms: names of University of Washington offices,
websites, services and systems.

Rules:
- Copy each identified item exactly as it appears in the question.
- Do not include surrounding punctuation or extra words.
- Do not invent information that is not present.
- Do not classify UW terms as personal names.
- Preserve terms such as MyUW, UW NetID, Duo, FAFSA, Canvas,
  Workday, Husky Card, and UW Registrar.
- Do not classify ordinary words or pronouns as names.
- If a category has no matches, return an empty list.
- Return all five lists, even when they are empty."""


#examples = """TODO: a few examples of input and the exact output you want."""
examples = """Example 1:
Question: I am Lee Park and my email is lee.park@example.com.
I cannot log in to MyUW.
Output:
{"names": ["Lee Park"],
"student_numbers": [],
"phones": [],
"emails": ["lee.park@example.com"],
"uw_terms": ["MyUW"]}

Example 2:
Question: My student number is 2412345. How do I reset my UW NetID?
Output:
{"names": [],
"student_numbers": ["2412345"],
"phones": [],
"emails": [],
"uw_terms": ["UW NetID"]}

Example 3:
Question: Can someone help me access Duo and FAFSA?
Output:
{"names": [],
"student_numbers": [],
"phones": [],
"emails": [],
"uw_terms": ["Duo", "FAFSA"]}

Example 4:
Question: I am Jordan Example. Call me at 206-555-0123
about my Canvas account.
Output:
{"names": ["Jordan Example"],
"student_numbers": [],
"phones": ["206-555-0123"],
"emails": [],
"uw_terms": ["Canvas"]}"""


#output_format = """TODO: the exact JSON the LLM must return."""
output_format = """Return only a valid JSON object with exactly these five keys:
{
  "names": [],
  "student_numbers": [],
  "phones": [],
  "emails": [],
  "uw_terms": []
}

Each value must be a list of strings.
Do not include explanations, Markdown or additional text."""



def build_prompt(text):
    prompt = f"""<instruction>{instruction}</instruction>
<context>{context}</context>
<examples>{examples}</examples>
<output_format>{output_format}</output_format>
<query>Question: {text}
Output:</query>"""
    return prompt


def should_hide(item, key, text, uw_terms):
    # Only process strings that actually appear in the question.
    if not isinstance(item, str):
        return False

    if not item or item not in text:
        return False

    # Protect UW offices, websites and systems.
    for term in uw_terms:
        if not isinstance(term, str) or not term:
            continue

        if item.lower() in term.lower():
            return False

        if term.lower() in item.lower():
            return False

    # Additional protection for common UW terms.
    protected_terms = [
        "MyUW", "UW NetID", "Duo", "FAFSA",
        "Canvas", "Workday", "Husky Card",
        "UW Registrar", "HuskyHelpDesk"
    ]

    for term in protected_terms:
        if item.lower() in term.lower():
            return False

        if term.lower() in item.lower():
            return False

    if key == "names":
        if item.lower() in NOT_NAMES:
            return False

        if not item[0].isupper():
            return False

        if len(item) == 1:
            return False

    elif key == "emails":
        if "@" not in item:
            return False

    # checks that the entire student ID consists of exactly seven digits, standard for UW ids
    # rather than just counting the digits inside a longer string, since need exactly 7 consecutive digits only
    elif key == "student_numbers":
        if len(item) != 7 or not item.isdigit():
            return False

    elif key == "phones":
        digits = ""

        for char in item:
            if char.isdigit():
                digits += char

        if len(digits) < 10:
            return False

    return True


def redact(text):
    prompt = build_prompt(text)

    # Try up to three times to get a valid JSON response.
    for attempt in range(3):
        output = ollama.generate(
            model="llama3.2",
            prompt=prompt,
            format="json",
            options={"num_predict": 500}
        )

        answer = read_json(output.response)

        required_keys = list(PLACEHOLDERS.keys()) + ["uw_terms"]

        valid = isinstance(answer, dict)

        if valid:
            for key in required_keys:
                if key not in answer or not isinstance(answer[key], list):
                    valid = False
                    break

                for item in answer[key]:
                    if not isinstance(item, str):
                        valid = False
                        break

                if not valid:
                    break

        if valid:
            break

    else:
        raise ValueError("Could not get a valid privacy response")

    redacted_text = text
    items_hidden = 0
    uw_terms = answer["uw_terms"]

    # Keep track of the original private information.
    private_data = {
        "names": [],
        "student_numbers": [],
        "phones": [],
        "emails": []
    }

    # Collect valid personal details and their placeholders.
    replacements = []

    for key in PLACEHOLDERS:
        for item in answer[key]:
            if should_hide(item, key, text, uw_terms):
                replacements.append((item, PLACEHOLDERS[key], key))

    # Replace longer items first to avoid partial replacements.
    replacements.sort(key=lambda entry: len(entry[0]), reverse=True)

    for item, placeholder, key in replacements:
        if item in redacted_text:
            items_hidden += redacted_text.count(item)
            redacted_text = redacted_text.replace(item, placeholder)

            # Store the original value under its corresponding category.
            if item not in private_data[key]:
                private_data[key].append(item)

    return {
        "redacted_text": redacted_text,
        "items_hidden": items_hidden,
        "private_data": private_data
    }

### KEY REPLACEMENT MADE: 
#     replacements.append((item, PLACEHOLDERS[key]))
# to: replacements.append((item, PLACEHOLDERS[key], key))

### EXPLANATION:
# allows us to keep track of which category each extracted item belongs to 
# when we subsequently replace it.

# We only save items that were validated by should_hide() and actually replaced in the text, 
# rather than blindly saving everything returned by the LLM.

#### REPLACED THE FOLLOWING WITH ABOVE TO ENABLE COLLECTING private_data TERMS ####
#    redacted_text = text
#    items_hidden = 0
#    uw_terms = answer["uw_terms"]

    # Collect valid personal details and their placeholders.
#    replacements = []

#    for key in PLACEHOLDERS:
#        for item in answer[key]:
#            if should_hide(item, key, text, uw_terms):
#                replacements.append((item, PLACEHOLDERS[key]))

    # Replace longer items first to avoid partial replacements.
#    replacements.sort(key=lambda entry: len(entry[0]), reverse=True)

#    for item, placeholder in replacements:
#        if item in redacted_text:
#            items_hidden += redacted_text.count(item)
#            redacted_text = redacted_text.replace(item, placeholder)

#    return {
#        "redacted_text": redacted_text,
#        "items_hidden": items_hidden
#    }


#def redact(text):
    # TODO: write this function. The docstring at the top of this file is the contract.
    # A plan that works well:
    # 1. Ask the LLM to list what it finds, not to rewrite the text. Ask for JSON with one list for each
    #    key of PLACEHOLDERS, plus a list of uw_terms (UW offices, websites and systems). Call
    #    ollama.generate(model="llama3.2", prompt=prompt, format="json", options={"num_predict": 500}),
    #    and read output.response with read_json. If a list is missing, ask again (up to 3 tries),
    #    then raise ValueError.
    # 2. Your code, not the LLM, replaces each listed item in the text with its PLACEHOLDERS value
    #    and counts the items it hides. Skip an item that is not a personal detail: a word in NOT_NAMES,
    #    a name that starts with a small letter, an email without an @, one letter, or a part of one of
    #    the uw_terms (or a long phrase that has one in it).
    #    A helper function such as should_hide(item, key, text, uw_terms) keeps this short.
    # 3. Return {"redacted_text": ..., "items_hidden": ...}.
    #raise NotImplementedError("redact is not written yet")


if __name__ == "__main__":
    text = input("Text: ")
    result = redact(text)
    print(result)
