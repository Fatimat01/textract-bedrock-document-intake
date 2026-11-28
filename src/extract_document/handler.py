"""Extract data from uploaded documents with Amazon Textract and Amazon Bedrock.

Reads the intake queue, where S3 puts a message for every upload under
uploads/<document type>/. For each document:
    1. Amazon Textract reads the text, form fields and checkboxes, with a
       confidence score for each word.
    2. Amazon Bedrock receives Textract's text, not the image, through the
       Converse API, and fills in the fields for the document type. Textract
       is the only service that reads the document; the model maps, cleans up
       and translates what Textract read.
    3. Fields listed in verifyFields are checked against Textract. Any value
       Textract didn't read, or read with low confidence, is flagged.
    4. Only when fields are flagged, the model looks at the document image
       and reads just those fields again (image_check.py). Fields where both
       readings agree are cleared. The rest stay flagged with the second
       reading next to them, and the document is marked needs_review.
    5. Textract's full output is saved to S3 under textract/, so reviewers
       and auditors can see exactly what was read.

The extraction call goes through a Bedrock Guardrail. The document text is
sent as guard content, so the prompt attack filter checks the text read from
the upload, not the app's own instructions. A blocked call fails the document.
    6. The result goes to the extracted-data queue for save_document.

Document types are defined in document_types/, one JSON file each:
    - name: A display name, such as "Patient intake form".
    - referencePrefix: Starts the customer's reference number, such as "PI".
    - description: What the document is, used in the prompt.
    - role: Who the model acts as. Sent as the system prompt.
    - action: What to do with the document.
    - rules: Extra instructions for this document type.
    - summaryFields: Values copied to their own columns in DynamoDB, so
      employees see them at a glance. Column name to dotted path.
    - verifyFields: Dotted paths of the values to check against Textract.
    - fields: The JSON object to fill in. The answer is shaped to match it.
prompt_template.txt holds the instructions shared by every document type.
Adding a document type means adding one JSON file. No code changes.

Nothing is lost. Each upload ends up in one of these places:
    - The extracted-data queue, when the document was read.
    - The extracted-data queue as a failed record, and the intake dead-letter
      queue, when the document can't be read: wrong file type, too large, not
      the expected document, or no usable answer. Retrying would fail the
      same way. Employees see the failed record in the table.
    - The intake dead-letter queue after three attempts, for errors that may
      pass on a retry, such as throttling. SQS moves those messages itself.

The extracted values are personal data, so they are never written to the
logs or to the dead-letter queue. Logs hold only the document key, model,
token counts, flagged field names and errors.
"""

import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from string import Template
from urllib.parse import unquote_plus

import boto3
import image_check
from botocore.exceptions import ClientError
from textract_reader import (
    PERMANENT_ERRORS,
    flag_fields,
    parse_response,
    prompt_text,
    value_at,
)

logger = logging.getLogger()
logger.setLevel(logging.INFO)

EXTRACTED_DATA_QUEUE_URL = os.environ["EXTRACTED_DATA_QUEUE_URL"]
INTAKE_DLQ_URL = os.environ["INTAKE_DLQ_URL"]
MODEL_ID = os.environ["MODEL_ID"]
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "2048"))

# Values Textract read with less confidence than this (0 to 100) are flagged.
REVIEW_CONFIDENCE = float(os.environ.get("REVIEW_CONFIDENCE", "90"))

# Where Textract's full output is saved in the documents bucket.
TEXTRACT_OUTPUT_PREFIX = os.environ.get("TEXTRACT_OUTPUT_PREFIX", "textract/")

# Bedrock Guardrail applied to the extraction call. Empty means no guardrail,
# as in the unit tests.
GUARDRAIL_ID = os.environ.get("GUARDRAIL_ID", "")
GUARDRAIL_VERSION = os.environ.get("GUARDRAIL_VERSION", "")
GUARDRAIL_BLOCKED = os.environ.get("GUARDRAIL_BLOCKED", "BLOCKED_BY_GUARDRAIL")

# Stands in for the document text while the prompt is split around it.
DOCUMENT_TEXT_MARKER = "\x00DOCUMENT_TEXT\x00"

HERE = Path(__file__).parent
PROMPT_TEMPLATE = Template((HERE / "prompt_template.txt").read_text())

# File types Textract AnalyzeDocument reads (single-page PDFs only).
SUPPORTED_TYPES = {".jpg", ".jpeg", ".png", ".pdf"}

# Textract's limit for documents sent as bytes.
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024


def load_document_types(folder: Path) -> dict[str, dict]:
    """Read every document type definition in a folder.

    Args:
        folder: The folder holding one JSON file per document type.

    Returns:
        The definitions, keyed by file name without the extension, such as
        "patient_intake_form".
    """
    return {path.stem: json.loads(path.read_text()) for path in sorted(folder.glob("*.json"))}


DOCUMENT_TYPES = load_document_types(HERE / "document_types")

s3 = boto3.client("s3")
sqs = boto3.client("sqs")
bedrock = boto3.client("bedrock-runtime")
textract = boto3.client("textract")


class DocumentError(Exception):
    """A document that can't be processed, so retrying won't help."""


@dataclass
class Reading:
    """The result of reading one document."""

    extracted: dict
    flagged: list[str]
    second_opinion: dict[str, str]
    input_tokens: int
    output_tokens: int
    textract_output_key: str


@dataclass
class Upload:
    """One uploaded object from an S3 event."""

    bucket: str
    key: str
    submitted_at: str

    @property
    def reference_number(self) -> str:
        """The customer's reference number: the file name without its extension."""
        return Path(self.key).stem


def now() -> str:
    """Return the current UTC time as an ISO 8601 string."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def uploads_in(message_body: str) -> list[Upload]:
    """List the uploaded objects in an S3 event notification.

    S3 sends a test message when the notification is first set up. It has no
    records, so it gives an empty list.

    Args:
        message_body: The SQS message body, which holds the S3 event.

    Returns:
        The uploads, with keys URL-decoded.
    """
    event = json.loads(message_body)
    return [
        Upload(
            bucket=record["s3"]["bucket"]["name"],
            key=unquote_plus(record["s3"]["object"]["key"]),
            submitted_at=record.get("eventTime", now()),
        )
        for record in event.get("Records", [])
    ]


def document_type_for(key: str) -> str:
    """Return the document type from an S3 object key.

    create_upload_url puts each upload under uploads/<document type>/.

    Args:
        key: The S3 object key, such as "uploads/patient_intake_form/1a2b.jpeg".

    Returns:
        The document type, such as "patient_intake_form".

    Raises:
        DocumentError: If the key has no known document type.
    """
    document_type = Path(key).parent.name
    if document_type not in DOCUMENT_TYPES:
        raise DocumentError(f"Unknown document type: {document_type or 'none'}")
    return document_type


def build_prompt(definition: dict, document_text: str) -> str:
    """Fill in the shared prompt template for one document type.

    Args:
        definition: The document type definition.
        document_text: The text Textract read from the document.

    Returns:
        The prompt text.
    """
    rules = "".join(f"- {rule}\n" for rule in definition.get("rules", []))
    return PROMPT_TEMPLATE.substitute(
        description=definition["description"],
        action=definition["action"],
        document_text=document_text,
        rules=rules.rstrip("\n"),
        fields=json.dumps(definition["fields"], indent=2),
    )


def check_file_type(key: str) -> None:
    """Check that Textract can read the file type of an S3 object key.

    Args:
        key: The S3 object key, such as "uploads/patient_intake_form/PI-1.jpeg".

    Raises:
        DocumentError: If the file type isn't supported.
    """
    suffix = Path(key).suffix.lower()
    if suffix not in SUPPORTED_TYPES:
        supported = ", ".join(sorted(SUPPORTED_TYPES))
        raise DocumentError(f"Unsupported file type {suffix}. Supported: {supported}")


def read_document(bucket: str, key: str) -> bytes:
    """Download the document from S3 and check its size.

    Args:
        bucket: The S3 bucket name.
        key: The S3 object key.

    Returns:
        The document bytes.

    Raises:
        DocumentError: If the document is larger than Textract's limit.
    """
    document_bytes = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    if len(document_bytes) > MAX_DOCUMENT_BYTES:
        raise DocumentError("Document is larger than 10 MB.")
    return document_bytes


def read_with_textract(document_bytes: bytes) -> dict:
    """Read the document with Textract AnalyzeDocument (FORMS).

    Args:
        document_bytes: The document contents.

    Returns:
        The AnalyzeDocument response.

    Raises:
        DocumentError: If Textract can't read the document at all.
    """
    try:
        response = textract.analyze_document(
            Document={"Bytes": document_bytes}, FeatureTypes=["FORMS"]
        )
    except ClientError as error:
        code = error.response["Error"]["Code"]
        if code in PERMANENT_ERRORS:
            raise DocumentError(f"Textract could not read the document: {code}") from error
        raise
    return response


def save_textract_output(upload: Upload, document_type: str, response: dict) -> str:
    """Save Textract's full output next to the document, for review and audit.

    The key is outside uploads/, so saving it doesn't start another run.

    Args:
        upload: The uploaded object.
        document_type: The document type.
        response: The AnalyzeDocument response.

    Returns:
        The S3 key of the saved output.
    """
    key = f"{TEXTRACT_OUTPUT_PREFIX}{document_type}/{upload.reference_number}.json"
    body = json.dumps({"Blocks": response.get("Blocks", [])})
    s3.put_object(Bucket=upload.bucket, Key=key, Body=body, ContentType="application/json")
    return key


def prompt_content(definition: dict, document_text: str) -> list[dict]:
    """Build the message content: instructions, then the document text.

    With a guardrail, the document text goes in a guardContent block so the
    guardrail checks it as untrusted input. The instructions around it are
    sent as plain text.

    Args:
        definition: The document type definition.
        document_text: The text Textract read from the document.

    Returns:
        The Converse content blocks.
    """
    if not GUARDRAIL_ID:
        return [{"text": build_prompt(definition, document_text)}]
    before, after = build_prompt(definition, DOCUMENT_TEXT_MARKER).split(DOCUMENT_TEXT_MARKER)
    return [
        {"text": before},
        {"guardContent": {"text": {"text": document_text}}},
        {"text": after},
    ]


def guardrail_config() -> dict:
    """Return the Converse guardrail settings, or nothing without a guardrail."""
    if not GUARDRAIL_ID:
        return {}
    return {
        "guardrailConfig": {
            "guardrailIdentifier": GUARDRAIL_ID,
            "guardrailVersion": GUARDRAIL_VERSION,
            "trace": "disabled",
        }
    }


def ask_model(definition: dict, document_text: str) -> dict:
    """Send Textract's text and the prompt for the document type to the model.

    Only text is sent. Textract already read the document, so the model
    doesn't read the image a second time.

    Args:
        definition: The document type definition.
        document_text: The text Textract read from the document.

    Returns:
        The Converse response.

    Raises:
        DocumentError: If the guardrail blocked the call.
    """
    response = bedrock.converse(
        modelId=MODEL_ID,
        system=[{"text": definition["role"]}],
        messages=[{"role": "user", "content": prompt_content(definition, document_text)}],
        inferenceConfig={"maxTokens": MAX_OUTPUT_TOKENS, "temperature": 0},
        **guardrail_config(),
    )
    if is_blocked(response):
        raise DocumentError("Blocked by the Bedrock guardrail: possible prompt attack.")
    return response


def is_blocked(response: dict) -> bool:
    """Check whether the guardrail blocked a Converse call.

    A masked answer also has stopReason guardrail_intervened, so the answer
    text is compared with the fixed blocked message too.

    Args:
        response: The Converse response.

    Returns:
        True if the call was blocked.
    """
    intervened = response.get("stopReason") == "guardrail_intervened"
    return intervened and answer_text(response).strip() == GUARDRAIL_BLOCKED


def check_with_image(
    key: str, document_bytes: bytes, definition: dict, flagged: list[str], extracted: dict
) -> tuple[list[str], dict[str, str], dict]:
    """Read the flagged fields again, this time from the document image.

    Goes through the same guardrail as the first pass, so the second reading
    is masked the same way. If the document is over the Converse size limit,
    or the call fails or is blocked, the fields stay flagged for a person.

    Args:
        key: The S3 object key.
        document_bytes: The document contents.
        definition: The document type definition.
        flagged: Dotted paths of the flagged fields.
        extracted: The values from the first pass.

    Returns:
        The fields still flagged, the second reading of each of them, and the
        token usage of the call.
    """
    no_usage = {"inputTokens": 0, "outputTokens": 0}
    block = image_check.content_block(key, document_bytes)
    if block is None:
        logger.info("Skipped image check: over the size limit", extra={"documentId": key})
        return flagged, {}, no_usage

    intro, fields, outro = image_check.check_prompt_parts(
        definition["description"], flagged, extracted
    )
    if GUARDRAIL_ID:
        text_blocks = [
            {"text": intro},
            {"guardContent": {"text": {"text": fields}}},
            {"text": outro},
        ]
    else:
        text_blocks = [{"text": intro + fields + outro}]
    try:
        response = bedrock.converse(
            modelId=MODEL_ID,
            system=[{"text": definition["role"]}],
            messages=[{"role": "user", "content": [block, *text_blocks]}],
            inferenceConfig={"maxTokens": MAX_OUTPUT_TOKENS, "temperature": 0},
            **guardrail_config(),
        )
    except ClientError:
        logger.warning("Image check failed; fields stay flagged", extra={"documentId": key})
        return flagged, {}, no_usage
    if is_blocked(response):
        logger.warning("Image check blocked; fields stay flagged", extra={"documentId": key})
        return flagged, {}, response["usage"]

    second_reading = image_check.parse_reading(answer_text(response))
    still_flagged, second_opinion = image_check.compare_readings(flagged, extracted, second_reading)
    return still_flagged, second_opinion, response["usage"]


def answer_text(response: dict) -> str:
    """Collect the text blocks of a Converse response.

    Args:
        response: The Converse response.

    Returns:
        The answer text.
    """
    blocks = response["output"]["message"]["content"]
    return "".join(block["text"] for block in blocks if "text" in block)


def parse_json(text: str) -> dict:
    """Read the JSON object in the model's answer.

    Models sometimes wrap JSON in Markdown code fences or add a sentence, so
    this takes the text from the first "{" to the last "}".

    Args:
        text: The answer text.

    Returns:
        The parsed object.

    Raises:
        DocumentError: If the answer has no valid JSON object.
    """
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise DocumentError("The model's answer had no JSON object.")
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError as error:
        raise DocumentError(f"The model's answer was not valid JSON: {error}") from error


def conform(value: object, shape: object) -> object:
    """Shape the model's answer to match the fields of the document type.

    Keeps only the fields the document type defines, fills in any that are
    missing, and makes every value a string, a list or a nested object as
    defined. Every saved record for a document type then has the same layout.
    Stacked mask tags, such as {A}{A}{B}, are reduced to one.

    Args:
        value: Part of the model's answer.
        shape: The matching part of the document type's fields.

    Returns:
        The value in the defined shape.
    """
    if isinstance(shape, dict):
        found = value if isinstance(value, dict) else {}
        return {name: conform(found.get(name), part) for name, part in shape.items()}
    if isinstance(shape, list):
        # A single value where a list is expected becomes a list of one.
        items = value if isinstance(value, list) else [value]
        item_shape = shape[0] if shape else ""
        shaped = [conform(item, item_shape) for item in items]
        return [item for item in shaped if item != ""]
    if value is None or isinstance(value, dict | list):
        return ""
    return image_check.collapse_masks(str(value))


def summary_of(extracted: dict, summary_fields: dict[str, str]) -> dict[str, str]:
    """Pick the values that get their own columns in DynamoDB.

    Args:
        extracted: The extracted data.
        summary_fields: Column name to dotted path, from the document type.

    Returns:
        Column name to value. Lists are joined with commas.
    """
    summary = {}
    for column, path in summary_fields.items():
        value = value_at(extracted, path)
        summary[column] = ", ".join(value) if isinstance(value, list) else str(value)
    return summary


def base_message(upload: Upload, document_type: str) -> dict:
    """Build the fields every message for save_document has.

    Messages hold only what clinic staff use. Technical details (S3 key,
    model, tokens, Textract output key) go to the logs instead.

    Args:
        upload: The uploaded object.
        document_type: The document type from the key.

    Returns:
        The common message fields.
    """
    return {
        "referenceNumber": upload.reference_number,
        "documentType": document_type,
        "submittedAt": upload.submitted_at,
    }


def build_message(upload: Upload, document_type: str, reading: Reading) -> dict:
    """Build the message for a document that was read.

    Args:
        upload: The uploaded object.
        document_type: The document type, such as "patient_intake_form".
        reading: The result of reading the document.

    Returns:
        The message body.
    """
    definition = DOCUMENT_TYPES[document_type]
    return base_message(upload, document_type) | {
        "status": "needs_review" if reading.flagged else "extracted",
        "flaggedFields": reading.flagged,
        "secondOpinion": reading.second_opinion,
        "summary": summary_of(reading.extracted, definition.get("summaryFields", {})),
        "extracted": reading.extracted,
    }


def read_document_fields(upload: Upload, document_type: str) -> Reading:
    """Read one document with Textract and the model, and check the result.

    Args:
        upload: The uploaded object.
        document_type: The document type from the key.

    Returns:
        The reading.

    Raises:
        DocumentError: If the document can't be processed.
    """
    definition = DOCUMENT_TYPES[document_type]
    check_file_type(upload.key)
    document_bytes = read_document(upload.bucket, upload.key)

    textract_response = read_with_textract(document_bytes)
    textract_key = save_textract_output(upload, document_type, textract_response)
    textract_result = parse_response(textract_response)

    response = ask_model(definition, prompt_text(textract_result))
    answer = parse_json(answer_text(response))
    if not answer:
        raise DocumentError(f"Not {definition['description']}.")

    extracted = conform(answer, definition["fields"])
    verify_fields = definition.get("verifyFields", [])
    flagged = flag_fields(extracted, verify_fields, textract_result, REVIEW_CONFIDENCE)
    second_opinion: dict[str, str] = {}
    check_usage = {"inputTokens": 0, "outputTokens": 0}
    if flagged:
        flagged, second_opinion, check_usage = check_with_image(
            upload.key, document_bytes, definition, flagged, extracted
        )

    return Reading(
        extracted=extracted,
        flagged=flagged,
        second_opinion=second_opinion,
        input_tokens=response["usage"]["inputTokens"] + check_usage["inputTokens"],
        output_tokens=response["usage"]["outputTokens"] + check_usage["outputTokens"],
        textract_output_key=textract_key,
    )


def process_document(upload: Upload) -> None:
    """Read one document and queue the result.

    Args:
        upload: The uploaded object.

    Raises:
        DocumentError: If the document can't be processed.
    """
    document_type = document_type_for(upload.key)
    reading = read_document_fields(upload, document_type)
    logger.info(
        "Document read",
        extra={
            "referenceNumber": upload.reference_number,
            "documentId": upload.key,
            "model": MODEL_ID,
            "inputTokens": reading.input_tokens,
            "outputTokens": reading.output_tokens,
            "textractOutputKey": reading.textract_output_key,
            "flaggedFields": reading.flagged,
        },
    )
    message = build_message(upload, document_type, reading)
    sqs.send_message(QueueUrl=EXTRACTED_DATA_QUEUE_URL, MessageBody=json.dumps(message))


def reject_document(upload: Upload, reason: str) -> None:
    """Record a document that can't be processed.

    Sends it to the intake dead-letter queue, and sends a failed record to
    save_document so employees see it in the table. Neither holds extracted
    data.

    Args:
        upload: The uploaded object.
        reason: Why the document can't be processed.
    """
    document_type = Path(upload.key).parent.name
    failed = base_message(upload, document_type) | {"status": "failed", "reason": reason}
    dead_letter = failed | {"documentKey": upload.key, "stage": "extract"}
    sqs.send_message(QueueUrl=INTAKE_DLQ_URL, MessageBody=json.dumps(dead_letter))
    sqs.send_message(QueueUrl=EXTRACTED_DATA_QUEUE_URL, MessageBody=json.dumps(failed))
    logger.warning(
        "Rejected document",
        extra={
            "referenceNumber": upload.reference_number,
            "documentId": upload.key,
            "reason": reason,
        },
    )


def process_message(record: dict) -> None:
    """Process every upload in one intake message.

    Args:
        record: One record from the SQS event.

    Raises:
        Exception: Any error that may pass on a retry, so SQS tries again.
    """
    for upload in uploads_in(record["body"]):
        try:
            process_document(upload)
        except DocumentError as error:
            reject_document(upload, str(error))


def handler(event: dict, context: object) -> dict:
    """Process a batch of intake messages and report the ones that failed.

    Args:
        event: The SQS event.
        context: The Lambda context (not used).

    Returns:
        The IDs of failed messages, in the format SQS expects for partial
        batch responses. SQS retries those and, after three attempts, moves
        them to the dead-letter queue.
    """
    failures = []
    for record in event["Records"]:
        try:
            process_message(record)
        except Exception:
            logger.exception("Failed to process message", extra={"messageId": record["messageId"]})
            failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}
