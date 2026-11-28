"""Upload a document through the upload API.

Asks the API for an upload URL, then uploads the file to it with an HTTP PUT.
Uses only the Python standard library.

Usage:
    python scripts/upload.py --api-url URL \
        --document-type patient_intake_form --file path/to/form.jpeg

The Makefile's "upload" target fills in the API URL from the Terraform
outputs.
"""

import argparse
import json
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def request_upload_url(api_url: str, file_name: str, document_type: str) -> dict:
    """Ask the upload API for a pre-signed upload URL.

    Args:
        api_url: The API's /api/uploads URL.
        file_name: The name of the file to upload.
        document_type: The document type, such as "patient_intake_form".

    Returns:
        The API's answer: referenceNumber, uploadUrl and contentType.
    """
    body = json.dumps({"fileName": file_name, "documentType": document_type}).encode()
    headers = {"Content-Type": "application/json"}
    with urlopen(Request(api_url, data=body, headers=headers, method="POST")) as answer:
        return json.loads(answer.read())


def upload_file(upload_url: str, content_type: str, path: Path) -> None:
    """Upload the file to the pre-signed URL.

    Args:
        upload_url: The pre-signed S3 URL.
        content_type: The Content-Type the URL was signed for.
        path: The file to upload.
    """
    request = Request(
        upload_url,
        data=path.read_bytes(),
        headers={"Content-Type": content_type},
        method="PUT",
    )
    with urlopen(request):
        pass


def main() -> None:
    """Read the arguments, get an upload URL and upload the file."""
    parser = argparse.ArgumentParser(description="Upload a document through the upload API")
    parser.add_argument("--api-url", required=True, help="The upload API URL")
    parser.add_argument("--document-type", required=True, help="The document type")
    parser.add_argument("--file", required=True, type=Path, help="The document to upload")
    arguments = parser.parse_args()

    try:
        answer = request_upload_url(arguments.api_url, arguments.file.name, arguments.document_type)
        upload_file(answer["uploadUrl"], answer["contentType"], arguments.file)
    except HTTPError as error:
        print(f"{arguments.file.name}: upload failed ({error.code}) {error.read().decode()}")
        sys.exit(1)

    print(f"Uploaded {arguments.file.name}. Reference number: {answer['referenceNumber']}")


if __name__ == "__main__":
    main()
