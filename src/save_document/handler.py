"""Save processed documents from SQS to DynamoDB.

Reads the messages that extract_document puts on the queue and writes each
one to the DynamoDB table as one item, keyed by the reference number the
patient was given.

Items hold only what clinic staff use:
    - referenceNumber, documentType, status and submittedAt.
    - status: "extracted", "needs_review" (flaggedFields lists what to check,
      and secondOpinion holds the image check's reading of each) or
      "failed" (reason says why).
    - The document type's summary fields as their own attributes, such as
      patientLastName and memberId, so they show as columns in the console.
    - fields: the full extracted data, with its groups as nested maps.
Technical details (S3 key, model, tokens) are in extract_document's logs.

Messages that fail are reported back to SQS one by one, so only those are
retried. After three failed attempts SQS moves a message to the
dead-letter queue.
"""

import json
import logging
import os

import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)

TABLE_NAME = os.environ["TABLE_NAME"]

table = boto3.resource("dynamodb").Table(TABLE_NAME)


# Attributes every item has. Summary fields with the same name are skipped.
RECORD_ATTRIBUTES = ["referenceNumber", "documentType", "status", "submittedAt"]

# Attributes only documents that were read have.
EXTRACTION_ATTRIBUTES = ["flaggedFields", "secondOpinion"]


def build_item(message: dict) -> dict:
    """Turn a queue message into a DynamoDB item.

    Args:
        message: The message body from extract_document.

    Returns:
        The item to save.

    Raises:
        KeyError: If the message is missing an attribute every item needs.
    """
    item = {name: message[name] for name in RECORD_ATTRIBUTES}
    if message["status"] == "failed":
        item["reason"] = message.get("reason", "")
        return item

    for column, value in message.get("summary", {}).items():
        item.setdefault(column, value)
    for name in EXTRACTION_ATTRIBUTES:
        item[name] = message[name]
    item["fields"] = message["extracted"]
    return item


def save_record(record: dict) -> None:
    """Save one SQS record to the table.

    Args:
        record: One record from the SQS event.

    Raises:
        Exception: Any error from parsing or DynamoDB, so the record is retried.
    """
    item = build_item(json.loads(record["body"]))
    table.put_item(Item=item)
    logger.info(
        "Saved document",
        extra={"referenceNumber": item["referenceNumber"], "status": item["status"]},
    )


def handler(event: dict, context: object) -> dict:
    """Save every record in an SQS batch and report the ones that failed.

    Args:
        event: The SQS event.
        context: The Lambda context (not used).

    Returns:
        The IDs of failed messages, in the format SQS expects for partial
        batch responses.
    """
    failures = []
    for record in event["Records"]:
        try:
            save_record(record)
        except Exception:
            # Any failure is retried by SQS; the stack trace goes to the logs
            # without the message body, which holds personal data.
            logger.exception("Failed to save message", extra={"messageId": record["messageId"]})
            failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}
