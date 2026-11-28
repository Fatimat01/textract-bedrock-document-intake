"""Unit tests for image_check. No AWS calls are made."""

import image_check

EXTRACTED = {"patient": {"dateOfBirth": "08/19/1986"}, "insurance": {"memberId": "LSH448120937"}}


def test_matching_readings_are_cleared():
    second = {"patient.dateOfBirth": "08-19-1986", "insurance.memberId": "LSH448120931"}

    flagged, opinion = image_check.compare_readings(
        ["patient.dateOfBirth", "insurance.memberId"], EXTRACTED, second
    )

    assert flagged == ["insurance.memberId"]
    assert opinion == {"insurance.memberId": "LSH448120931"}


def test_an_empty_first_reading_stays_flagged():
    extracted = {"patient": {"dateOfBirth": ""}}

    flagged, _ = image_check.compare_readings(["patient.dateOfBirth"], extracted, {})

    assert flagged == ["patient.dateOfBirth"]


def test_the_prompt_lists_only_the_flagged_fields_with_their_first_reading():
    intro, fields, outro = image_check.check_prompt_parts(
        "a patient intake form", ["patient.dateOfBirth"], EXTRACTED
    )

    assert fields == '- patient.dateOfBirth (first reading: "08/19/1986")'
    assert "08/19/1986" not in intro + outro
    assert "memberId" not in intro + fields + outro


def test_a_masked_value_is_never_confirmed():
    extracted = {"insurance": {"memberId": "SSN {SSN}"}}
    second = {"insurance.memberId": "SSN {SSN}"}

    flagged, _ = image_check.compare_readings(["insurance.memberId"], extracted, second)

    assert flagged == ["insurance.memberId"]


def test_images_and_pdfs_get_the_right_block():
    image = image_check.content_block("uploads/t/PI-1.png", b"x")
    pdf = image_check.content_block("uploads/t/PI-1.pdf", b"x")

    assert image["image"]["format"] == "png"
    assert pdf["document"]["format"] == "pdf"


def test_files_over_the_converse_limit_get_no_block():
    image = b"x" * (image_check.MAX_IMAGE_BYTES + 1)
    pdf = b"x" * (image_check.MAX_PDF_BYTES + 1)

    assert image_check.content_block("uploads/t/PI-1.jpeg", image) is None
    assert image_check.content_block("uploads/t/PI-1.pdf", pdf) is None


def test_an_answer_without_json_reads_as_empty():
    assert image_check.parse_reading("I can't see that field.") == {}
    assert image_check.parse_reading('["not", "an", "object"]') == {}
    assert image_check.parse_reading('```json\n{"a": "1"}\n```') == {"a": "1"}


def test_collapse_masks_reduces_stacked_tags():
    value = "SSN {US_SOCIAL_SECURITY_NUMBER}{US_SOCIAL_SECURITY_NUMBER}{SSN}"
    assert image_check.collapse_masks(value) == "SSN {US_SOCIAL_SECURITY_NUMBER}"


def test_collapse_masks_leaves_single_tags():
    assert image_check.collapse_masks("{SSN} and {SSN}") == "{SSN} and {SSN}"


def test_parse_reading_collapses_stacked_tags():
    reading = image_check.parse_reading('{"insurance.memberId": "{SSN}{SSN}"}')
    assert reading == {"insurance.memberId": "{SSN}"}
