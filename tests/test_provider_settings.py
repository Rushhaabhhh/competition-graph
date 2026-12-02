"""Ensure a partial local configuration doesn't hide shared provider settings."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from direct_search.engine import provider_settings


class ProviderSettingsTests(unittest.TestCase):
    @patch.dict("os.environ", {}, clear=True)
    def test_local_nonempty_overrides_shared_without_hiding_other_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared, local = root / "shared", root / "local"
            shared.write_text("GEMINI_API_KEY=shared-key\nFIRECRAWL_API_KEY=old-key\n")
            local.write_text("GEMINI_API_KEY=\nFIRECRAWL_API_KEY=local-key\n")
            self.assertEqual(
                provider_settings(local, shared),
                {"GEMINI_API_KEY": "shared-key", "FIRECRAWL_API_KEY": "local-key"},
            )
