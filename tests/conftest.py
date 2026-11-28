"""Load each Lambda handler as its own module, with test settings."""

import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType

import pytest

SOURCE_DIR = Path(__file__).resolve().parent.parent / "src"

# extract_document imports textract_reader from its own folder, as Lambda does.
sys.path.insert(0, str(SOURCE_DIR / "extract_document"))

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault(
    "EXTRACTED_DATA_QUEUE_URL", "https://sqs.us-east-1.amazonaws.com/111122223333/extracted"
)
os.environ.setdefault("INTAKE_DLQ_URL", "https://sqs.us-east-1.amazonaws.com/111122223333/dlq")
os.environ.setdefault("BUCKET_NAME", "test-documents-bucket")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
os.environ.setdefault("MODEL_ID", "us.amazon.nova-2-lite-v1:0")
os.environ.setdefault("TABLE_NAME", "test-documents")
os.environ.setdefault(
    "REFERENCE_PREFIXES", '{"patient_intake_form": "PI", "health_insurance_card": "IC"}'
)


def load_handler(function_name: str) -> ModuleType:
    """Import a function's handler.py under a unique module name.

    Every function names its file handler.py, so each is loaded from its own
    path to keep them apart.

    Args:
        function_name: The folder under src/, such as "extract_document".

    Returns:
        The loaded module.
    """
    path = SOURCE_DIR / function_name / "handler.py"
    spec = importlib.util.spec_from_file_location(f"{function_name}_handler", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def extract_module() -> ModuleType:
    """Return a fresh copy of the extract_document handler."""
    return load_handler("extract_document")


@pytest.fixture
def save_module() -> ModuleType:
    """Return a fresh copy of the save_document handler."""
    return load_handler("save_document")


@pytest.fixture
def upload_module() -> ModuleType:
    """Return a fresh copy of the create_upload_url handler."""
    return load_handler("create_upload_url")
