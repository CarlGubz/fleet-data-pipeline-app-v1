import os
import sys
import tempfile
from pathlib import Path

# Must happen before app.config is imported: isolated data dir, no LLM/AI calls in tests.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="fdp-test-")
os.environ["USE_LLM"] = "false"
os.environ["VALIDATOR_USE_AI"] = "false"
os.environ["ENRICHMENT_MODE"] = "mock"

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
