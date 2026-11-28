"""Unit tests for textract_reader. No AWS calls are made."""

import textract_reader

# A Textract response with one line, one form field and one checked box.
RESPONSE = {
    "Blocks": [
        {"Id": "line", "BlockType": "LINE", "Text": "Member ID: LSH448120937"},
        {
            "Id": "key-1",
            "BlockType": "KEY_VALUE_SET",
            "EntityTypes": ["KEY"],
            "Relationships": [
                {"Type": "CHILD", "Ids": ["word-member", "word-id"]},
                {"Type": "VALUE", "Ids": ["value-1"]},
            ],
        },
        {
            "Id": "value-1",
            "BlockType": "KEY_VALUE_SET",
            "EntityTypes": ["VALUE"],
            "Relationships": [{"Type": "CHILD", "Ids": ["word-number"]}],
        },
        {
            "Id": "key-2",
            "BlockType": "KEY_VALUE_SET",
            "EntityTypes": ["KEY"],
            "Relationships": [
                {"Type": "CHILD", "Ids": ["word-yes"]},
                {"Type": "VALUE", "Ids": ["value-2"]},
            ],
        },
        {
            "Id": "value-2",
            "BlockType": "KEY_VALUE_SET",
            "EntityTypes": ["VALUE"],
            "Relationships": [{"Type": "CHILD", "Ids": ["box"]}],
        },
        {"Id": "word-member", "BlockType": "WORD", "Text": "Member", "Confidence": 99.0},
        {"Id": "word-id", "BlockType": "WORD", "Text": "ID:", "Confidence": 99.0},
        {"Id": "word-number", "BlockType": "WORD", "Text": "LSH448120937", "Confidence": 95.5},
        {"Id": "word-yes", "BlockType": "WORD", "Text": "Yes", "Confidence": 98.0},
        {"Id": "box", "BlockType": "SELECTION_ELEMENT", "SelectionStatus": "SELECTED"},
    ]
}


def test_lines_form_fields_and_checkboxes_are_read():
    result = textract_reader.parse_response(RESPONSE)

    assert result.lines == ["Member ID: LSH448120937"]
    assert result.form_fields == [("Member ID:", "LSH448120937"), ("Yes", "[X]")]
    assert result.word_confidence["lsh448120937"] == 95.5


def test_the_prompt_text_has_lines_and_form_fields():
    text = textract_reader.prompt_text(textract_reader.parse_response(RESPONSE))

    assert text.startswith("Member ID: LSH448120937")
    assert "Form fields:\nMember ID: LSH448120937\nYes [X]" in text


def test_an_empty_document_says_so():
    text = textract_reader.prompt_text(textract_reader.parse_response({"Blocks": []}))

    assert text == "(Textract found no text.)"


def test_values_are_compared_without_case_or_punctuation():
    result = textract_reader.TextractResult(word_confidence={"grp20571": 97.0})
    extracted = {"member": {"groupNumber": "grp 20571"}}

    flagged = textract_reader.flag_fields(extracted, ["member.groupNumber"], result, 90)

    assert flagged == ["member.groupNumber"]


def test_a_value_read_above_the_threshold_is_not_flagged():
    result = textract_reader.TextractResult(word_confidence={"grp20571": 97.0})
    extracted = {"member": {"groupNumber": "GRP-20571"}}

    assert textract_reader.flag_fields(extracted, ["member.groupNumber"], result, 90) == []


def test_every_word_of_a_value_must_be_confirmed():
    result = textract_reader.TextractResult(word_confidence={"priya": 99.0, "raman": 71.0})
    extracted = {"member": {"memberName": "Priya Raman"}}

    flagged = textract_reader.flag_fields(extracted, ["member.memberName"], result, 90)

    assert flagged == ["member.memberName"]


def test_empty_and_missing_values_are_not_flagged():
    result = textract_reader.TextractResult()
    extracted = {"member": {"memberId": ""}}

    paths = ["member.memberId", "member.groupNumber", "pharmacy.rxBin"]

    assert textract_reader.flag_fields(extracted, paths, result, 90) == []
