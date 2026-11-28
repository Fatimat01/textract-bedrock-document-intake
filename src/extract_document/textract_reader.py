"""Read a document with Amazon Textract and check extracted values against it.

Textract AnalyzeDocument with the FORMS feature returns every line of text,
the form's key-value pairs and checkbox states, and a confidence score for
each word. This module:
    - Turns that into plain text for the Bedrock prompt.
    - Flags extracted values that Textract didn't read, or read with low
      confidence, so an employee checks them.
"""

import re
from dataclasses import dataclass, field

# Textract errors that mean the document itself can't be read, so a retry
# won't help. Other errors, such as throttling, are retried.
PERMANENT_ERRORS = {
    "BadDocumentException",
    "DocumentTooLargeException",
    "UnsupportedDocumentException",
    "InvalidParameterException",
}


@dataclass
class TextractResult:
    """What Textract read from one document."""

    lines: list[str] = field(default_factory=list)
    form_fields: list[tuple[str, str]] = field(default_factory=list)
    # Each word, normalized, with the highest confidence Textract gave it.
    word_confidence: dict[str, float] = field(default_factory=dict)


def normalize(text: str) -> str:
    """Reduce text to lowercase letters and digits, for comparing values.

    Args:
        text: A word or value, such as "GRP-20571".

    Returns:
        The normalized text, such as "grp20571".
    """
    return re.sub(r"[^0-9a-z]", "", text.lower())


def child_ids(block: dict, relationship: str) -> list[str]:
    """Return the IDs of a block's related blocks of one relationship type.

    Args:
        block: A Textract block.
        relationship: "CHILD" or "VALUE".

    Returns:
        The related block IDs.
    """
    ids = []
    for related in block.get("Relationships", []):
        if related["Type"] == relationship:
            ids.extend(related["Ids"])
    return ids


def block_text(block: dict, blocks: dict[str, dict]) -> str:
    """Return the text of a key or value block, with checkboxes as [X] or [ ].

    Args:
        block: A KEY_VALUE_SET block.
        blocks: Every block, by ID.

    Returns:
        The block's text.
    """
    parts = []
    for child_id in child_ids(block, "CHILD"):
        child = blocks[child_id]
        if child["BlockType"] == "WORD":
            parts.append(child["Text"])
        elif child["BlockType"] == "SELECTION_ELEMENT":
            parts.append("[X]" if child["SelectionStatus"] == "SELECTED" else "[ ]")
    return " ".join(parts)


def form_fields_in(blocks: dict[str, dict]) -> list[tuple[str, str]]:
    """List the form's key-value pairs.

    Args:
        blocks: Every block, by ID.

    Returns:
        (key, value) pairs, such as ("Date of birth:", "08/19/1986").
    """
    pairs = []
    for block in blocks.values():
        if block["BlockType"] != "KEY_VALUE_SET" or "KEY" not in block.get("EntityTypes", []):
            continue
        values = [blocks[value_id] for value_id in child_ids(block, "VALUE")]
        value_text = " ".join(block_text(value, blocks) for value in values)
        pairs.append((block_text(block, blocks), value_text))
    return pairs


def word_confidence_in(blocks: dict[str, dict]) -> dict[str, float]:
    """Map each normalized word to the highest confidence Textract gave it.

    Args:
        blocks: Every block, by ID.

    Returns:
        The confidence of each word, from 0 to 100.
    """
    confidence: dict[str, float] = {}
    for block in blocks.values():
        if block["BlockType"] != "WORD":
            continue
        word = normalize(block["Text"])
        if word:
            confidence[word] = max(confidence.get(word, 0.0), block["Confidence"])
    return confidence


def parse_response(response: dict) -> TextractResult:
    """Turn an AnalyzeDocument response into a TextractResult.

    Args:
        response: The AnalyzeDocument response.

    Returns:
        The lines, form fields and word confidences.
    """
    blocks = {block["Id"]: block for block in response.get("Blocks", [])}
    lines = [block["Text"] for block in blocks.values() if block["BlockType"] == "LINE"]
    return TextractResult(
        lines=lines,
        form_fields=form_fields_in(blocks),
        word_confidence=word_confidence_in(blocks),
    )


def prompt_text(result: TextractResult) -> str:
    """Format what Textract read for the Bedrock prompt.

    Args:
        result: What Textract read.

    Returns:
        The lines of text, then the form fields as "key: value".
    """
    if not result.lines:
        return "(Textract found no text.)"
    fields = "\n".join(f"{key} {value}".strip() for key, value in result.form_fields)
    return "\n".join(result.lines) + "\n\nForm fields:\n" + (fields or "(none)")


def value_at(data: dict, path: str) -> object:
    """Return the value at a dotted path, such as "patient.dateOfBirth".

    Args:
        data: The extracted data.
        path: The dotted path.

    Returns:
        The value, or an empty string if the path isn't there.
    """
    value: object = data
    for name in path.split("."):
        value = value.get(name, "") if isinstance(value, dict) else ""
    return value


def is_confirmed(value: str, word_confidence: dict[str, float], threshold: float) -> bool:
    """Check that Textract read every word of a value with enough confidence.

    Args:
        value: An extracted value, such as "07/22/2015".
        word_confidence: The confidence of each word Textract read.
        threshold: The lowest confidence that counts, from 0 to 100.

    Returns:
        True if every word was found at or above the threshold.
    """
    words = [normalize(word) for word in value.split()]
    return all(word_confidence.get(word, 0.0) >= threshold for word in words if word)


def flag_fields(
    extracted: dict, verify_fields: list[str], result: TextractResult, threshold: float
) -> list[str]:
    """List the fields an employee should check.

    A field is flagged when it has a value that Textract didn't read, or read
    with less confidence than the threshold. Empty fields aren't flagged.

    Args:
        extracted: The extracted data, in the document type's shape.
        verify_fields: Dotted paths of the fields to check.
        result: What Textract read.
        threshold: The lowest confidence that counts, from 0 to 100.

    Returns:
        The dotted paths of the flagged fields.
    """
    flagged = []
    for path in verify_fields:
        value = value_at(extracted, path)
        if (
            isinstance(value, str)
            and value
            and not is_confirmed(value, result.word_confidence, threshold)
        ):
            flagged.append(path)
    return flagged
