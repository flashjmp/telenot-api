"""The example installation (invented names) as a test fixture."""
from pathlib import Path

from telenot_api import Installation

EXAMPLE = Path(__file__).parent.parent / "examples" / "telenot.json"
INSTALLATION = Installation.load(EXAMPLE)
MAPPING = INSTALLATION.build_mapping()
