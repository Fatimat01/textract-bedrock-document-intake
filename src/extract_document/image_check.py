"""Check flagged fields against the document image with a multimodal model.

The first pass sends only Textract's text to the model. When some values are
flagged, because Textract read them with low confidence or not at all, this
second pass shows the model the document itself and asks for just those
fields. Its answer is a second reading:
    - Where it matches the extracted value, the field is confirmed and no
      longer flagged.
    - Where it differs, the field stays flagged and the second reading is
      kept next to it, so a reviewer sees both.

Only flagged documents get this pass, so most documents cost one text-only
model call.

Values the guardrail masked, such as {SSN}, always stay
flagged: a masked value can't be confirmed, and staff need to ask for the real
value.
"""

import json
import re
from pathlib import Path

from textract_reader import normalize, value_at

# The Converse API's limits for an image and for a document such as a PDF.
MAX_IMAGE_BYTES = int(3.75 * 1024 * 1024)
MAX_PDF_BYTES = int(4.5 * 1024 * 1024)

IMAGE_FORMATS = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png"}

# How the guardrail marks a masked value, such as {SSN}.
MASKED_VALUE = re.compile(r"\{[A-Z0-9_]+\}")
# Two filters matching the same text leave tags side by side: {A}{A}{B}.
STACKED_MASKS = re.compile(r"(\{[A-Z0-9_]+\})(?:\{[A-Z0-9_]+\})+")


def content_block(key: str, document_bytes: bytes) -> dict | None:
    """Build the Converse content block that shows the model the document.

    Args:
        key: The S3 object key, for its file extension.
        document_bytes: The document contents.

    Returns:
        An image or document block, or None if the file is over the
        Converse size limit for its type.
    """
    suffix = Path(key).suffix.lower()
    if suffix == ".pdf":
        if len(document_bytes) > MAX_PDF_BYTES:
            return None
        source = {"format": "pdf", "name": "document", "source": {"bytes": document_bytes}}
        return {"document": source}
    if len(document_bytes) > MAX_IMAGE_BYTES:
        return None
    return {"image": {"format": IMAGE_FORMATS[suffix], "source": {"bytes": document_bytes}}}


def check_prompt_parts(
    description: str, flagged: list[str], extracted: dict
) -> tuple[str, str, str]:
    """Ask the model to read only the flagged fields from the document.

    The prompt is split in three so the field list, which holds values read
    from the document, can be sent as guard content on its own.

    Args:
        description: What the document is, from the document type.
        flagged: Dotted paths of the flagged fields.
        extracted: The values from the first pass.

    Returns:
        The instructions, the field list, and the closing instructions.
    """
    intro = (
        f"This is {description}. An earlier reading of the fields below may be wrong.\n"
        "For each field, write the value exactly as it appears on the document. "
        "Use an empty string if the field is blank or not on the document. "
        "Do not guess.\n\n"
    )
    fields = "\n".join(
        f'- {path} (first reading: "{value_at(extracted, path)}")' for path in flagged
    )
    outro = (
        "\n\nReturn only a JSON object with the field names above as keys, "
        "with no other text and no code fences."
    )
    return intro, fields, outro


def collapse_masks(value: str) -> str:
    """Replace side-by-side mask tags with the first one.

    Args:
        value: A value from the model's answer.

    Returns:
        The value with each run of tags reduced to one, e.g. {A}{A}{B} to {A}.
    """
    return STACKED_MASKS.sub(r"\1", value)


def is_masked(value: str) -> bool:
    """Check whether the guardrail masked part of a value.

    Args:
        value: An extracted value.

    Returns:
        True if the value holds a mask such as {SSN}.
    """
    return bool(MASKED_VALUE.search(value))


def compare_readings(
    flagged: list[str], extracted: dict, second_reading: dict
) -> tuple[list[str], dict[str, str]]:
    """Compare the second reading with the extracted values.

    Args:
        flagged: Dotted paths of the flagged fields.
        extracted: The values from the first pass.
        second_reading: The model's answer: field path to value.

    Returns:
        The fields still flagged, and the second reading of each of them.
    """
    still_flagged = []
    second_opinion = {}
    for path in flagged:
        first = str(value_at(extracted, path))
        second = str(second_reading.get(path, ""))
        confirmed = normalize(first) and normalize(first) == normalize(second)
        if confirmed and not is_masked(first):
            continue
        still_flagged.append(path)
        second_opinion[path] = second
    return still_flagged, second_opinion


def parse_reading(text: str) -> dict:
    """Read the JSON object in the model's answer.

    Args:
        text: The answer text.

    Returns:
        The parsed object, or an empty dict if there is none.
    """
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        return {}
    try:
        answer = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return {}
    if not isinstance(answer, dict):
        return {}
    return {
        name: collapse_masks(value) if isinstance(value, str) else value
        for name, value in answer.items()
    }
