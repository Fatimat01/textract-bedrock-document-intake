"""Unit tests for the create_upload_url function. No AWS calls are made.

Pre-signing happens locally with the test credentials, so these tests use
the real boto3 client.
"""

import base64
import json
import re
from types import ModuleType
from urllib.parse import parse_qs, urlparse


def upload_body(file_name: str, document_type: str = "patient_intake_form") -> dict:
    """Build a POST /api/uploads request body.

    Args:
        file_name: The file name.
        document_type: The document type.

    Returns:
        The body.
    """
    return {"fileName": file_name, "documentType": document_type}


def api_event(body: dict | None = None) -> dict:
    """Build an API Gateway HTTP API event.

    Args:
        body: The JSON body, or None for no body.

    Returns:
        The event.
    """
    return {
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body) if body is not None else None,
        "isBase64Encoded": False,
    }


def test_a_valid_request_gets_a_reference_number_and_upload_link(upload_module: ModuleType):
    response = upload_module.handler(api_event(upload_body("form.jpeg")), None)

    assert response["statusCode"] == 201
    body = json.loads(response["body"])
    assert re.fullmatch(r"PI-[2-9A-HJKMNP-Z]{8}", body["referenceNumber"])
    assert body["contentType"] == "image/jpeg"
    key = f"uploads/patient_intake_form/{body['referenceNumber']}.jpeg"
    assert urlparse(body["uploadUrl"]).path.endswith(key)
    assert "test-documents-bucket" in body["uploadUrl"]


def test_each_document_type_has_its_own_prefix(upload_module: ModuleType):
    body = upload_body("card.png", "health_insurance_card")

    response = upload_module.handler(api_event(body), None)

    assert json.loads(response["body"])["referenceNumber"].startswith("IC-")


def test_each_request_gets_its_own_reference_number(upload_module: ModuleType):
    first = upload_module.handler(api_event(upload_body("form.png")), None)
    second = upload_module.handler(api_event(upload_body("form.png")), None)

    first_number = json.loads(first["body"])["referenceNumber"]
    assert first_number != json.loads(second["body"])["referenceNumber"]


def test_the_link_is_signed_for_the_content_type_and_expiry(upload_module: ModuleType):
    response = upload_module.handler(api_event(upload_body("form.png")), None)

    url = json.loads(response["body"])["uploadUrl"]
    query = parse_qs(urlparse(url).query)
    assert "content-type" in query["X-Amz-SignedHeaders"][0]
    assert query["X-Amz-Expires"] == ["300"]


def test_a_pdf_gets_an_upload_link(upload_module: ModuleType):
    response = upload_module.handler(api_event(upload_body("intake_form.pdf")), None)

    assert response["statusCode"] == 201
    assert json.loads(response["body"])["contentType"] == "application/pdf"


def test_an_unsupported_file_type_is_refused(upload_module: ModuleType):
    response = upload_module.handler(api_event(upload_body("intake_form.webp")), None)

    assert response["statusCode"] == 400
    assert "Unsupported file type" in json.loads(response["body"])["message"]


def test_a_body_that_is_not_json_is_refused(upload_module: ModuleType):
    event = api_event()
    event["body"] = "file=form.jpeg"

    response = upload_module.handler(event, None)

    assert response["statusCode"] == 400


def test_a_base64_encoded_body_is_read(upload_module: ModuleType):
    event = api_event()
    event["body"] = base64.b64encode(json.dumps(upload_body("form.png")).encode()).decode()
    event["isBase64Encoded"] = True

    response = upload_module.handler(event, None)

    assert response["statusCode"] == 201


def test_an_unsupported_document_type_is_refused(upload_module: ModuleType):
    response = upload_module.handler(api_event(upload_body("form.jpeg", "tax_return")), None)

    assert response["statusCode"] == 400
    assert "Unsupported document type" in json.loads(response["body"])["message"]


def test_a_document_type_cannot_change_the_upload_folder(upload_module: ModuleType):
    response = upload_module.handler(api_event(upload_body("form.jpeg", "../other")), None)

    assert response["statusCode"] == 400
