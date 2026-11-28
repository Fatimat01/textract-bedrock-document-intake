"""Return a short-lived link to upload one document.

Called by the public upload page through POST /api/uploads with a JSON body
such as {"fileName": "card.jpeg", "documentType": "health_insurance_card"}.
The function checks the document type and the file type, makes a reference
number for the customer, and returns a pre-signed S3 upload URL for one new
file under uploads/<document type>/<reference number>. The caller uploads the
file to that URL with an HTTP PUT and the Content-Type the answer gives.

The bucket stays private: nobody uploads to S3 directly, and a link stops
working after a few minutes. API Gateway throttling limits how many links can
be requested. Files over the size limit are caught by the extract function.
"""

import base64
import json
import logging
import os
import secrets
from pathlib import Path

import boto3
from botocore.config import Config

logger = logging.getLogger()
logger.setLevel(logging.INFO)

BUCKET_NAME = os.environ["BUCKET_NAME"]
UPLOAD_PREFIX = os.environ.get("UPLOAD_PREFIX", "uploads/")
LINK_EXPIRES_IN = int(os.environ.get("LINK_EXPIRES_IN", "300"))

# The document types the extract function has a definition for, with the
# prefix of their reference numbers, such as {"patient_intake_form": "PI"}.
# Terraform sets this from the files in src/extract_document/document_types/.
REFERENCE_PREFIXES = json.loads(os.environ["REFERENCE_PREFIXES"])

# Reference numbers leave out characters that are easy to mix up: 0, O, 1, I, L.
REFERENCE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
REFERENCE_LENGTH = 8

# File types the extract function can read, with the Content-Type to require.
CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".pdf": "application/pdf",
}

# Textract reads documents up to 10 MB. Larger files are caught by the
# extract function.
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

s3 = boto3.client("s3", config=Config(signature_version="s3v4"))


def response(status_code: int, body: dict) -> dict:
    """Build an API Gateway HTTP API response.

    Args:
        status_code: The HTTP status code.
        body: The JSON body.

    Returns:
        The response in the format API Gateway expects.
    """
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body),
    }


def new_reference_number(prefix: str) -> str:
    """Make a reference number for the customer, such as "PI-7K3F9QXM".

    Args:
        prefix: The document type's prefix, such as "PI".

    Returns:
        The reference number.
    """
    code = "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(REFERENCE_LENGTH))
    return f"{prefix}-{code}"


def read_body(event: dict) -> dict:
    """Read the JSON request body.

    Args:
        event: The API Gateway event.

    Returns:
        The parsed body, or an empty dict if there is none.

    Raises:
        ValueError: If the body isn't valid JSON.
    """
    body = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode()
    return json.loads(body)


def create_upload(file_name: str, document_type: str) -> dict:
    """Create a pre-signed upload URL for one new document.

    The caller picks the document type from a fixed list. The prompt for each
    type is deployed with the code, so a request can't change it.

    Args:
        file_name: The caller's file name, used only for its extension.
        document_type: The document type, such as "patient_intake_form".

    Returns:
        The reference number, the upload URL, the Content-Type to send with
        it, and how long the URL stays valid.

    Raises:
        ValueError: If the document type or file type isn't supported.
    """
    if document_type not in REFERENCE_PREFIXES:
        supported = ", ".join(REFERENCE_PREFIXES)
        raise ValueError(f"Unsupported document type. Supported: {supported}")

    suffix = Path(file_name).suffix.lower()
    if suffix not in CONTENT_TYPES:
        supported = ", ".join(sorted(CONTENT_TYPES))
        raise ValueError(f"Unsupported file type. Supported: {supported}")

    content_type = CONTENT_TYPES[suffix]
    reference_number = new_reference_number(REFERENCE_PREFIXES[document_type])
    key = f"{UPLOAD_PREFIX}{document_type}/{reference_number}{suffix}"
    # The Content-Type is part of the signature, so the upload must send it.
    upload_url = s3.generate_presigned_url(
        "put_object",
        Params={"Bucket": BUCKET_NAME, "Key": key, "ContentType": content_type},
        ExpiresIn=LINK_EXPIRES_IN,
        HttpMethod="PUT",
    )
    return {
        "referenceNumber": reference_number,
        "documentType": document_type,
        "uploadUrl": upload_url,
        "contentType": content_type,
        "expiresInSeconds": LINK_EXPIRES_IN,
        "maxBytes": MAX_UPLOAD_BYTES,
    }


def handler(event: dict, context: object) -> dict:
    """Check the request and return an upload link.

    Args:
        event: The API Gateway HTTP API event (payload format 2.0).
        context: The Lambda context (not used).

    Returns:
        201 with the upload link, or 400 for a bad request.
    """
    try:
        body = read_body(event)
        upload = create_upload(body.get("fileName", ""), body.get("documentType", ""))
    except ValueError as error:
        return response(400, {"message": str(error)})

    logger.info("Created upload link", extra={"referenceNumber": upload["referenceNumber"]})
    return response(201, upload)
