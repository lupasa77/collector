from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from config import load_local_env


class LocalEnvLoaderTests(unittest.TestCase):
    def test_load_local_env_reads_plain_and_quoted_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = Path(tmpdir) / ".env"
            env_path.write_text(
                "\n".join(
                    [
                        "TEST_ENV_ALPHA=alpha",
                        "TEST_ENV_BRAVO='quoted value'",
                        'export TEST_ENV_CHARLIE="123"',
                    ]
                ),
                encoding="utf-8",
            )

            previous = {key: os.environ.get(key) for key in ["TEST_ENV_ALPHA", "TEST_ENV_BRAVO", "TEST_ENV_CHARLIE"]}
            try:
                for key in previous:
                    os.environ.pop(key, None)

                load_local_env(env_path, force=True)

                self.assertEqual(os.environ.get("TEST_ENV_ALPHA"), "alpha")
                self.assertEqual(os.environ.get("TEST_ENV_BRAVO"), "quoted value")
                self.assertEqual(os.environ.get("TEST_ENV_CHARLIE"), "123")
            finally:
                for key, value in previous.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value

    def test_load_local_env_does_not_override_existing_values_without_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = Path(tmpdir) / ".env"
            env_path.write_text("TEST_ENV_OVERRIDE=from_file\n", encoding="utf-8")

            previous = os.environ.get("TEST_ENV_OVERRIDE")
            try:
                os.environ["TEST_ENV_OVERRIDE"] = "from_os"

                load_local_env(env_path, force=True)
                self.assertEqual(os.environ.get("TEST_ENV_OVERRIDE"), "from_os")

                load_local_env(env_path, override=True, force=True)
                self.assertEqual(os.environ.get("TEST_ENV_OVERRIDE"), "from_file")
            finally:
                if previous is None:
                    os.environ.pop("TEST_ENV_OVERRIDE", None)
                else:
                    os.environ["TEST_ENV_OVERRIDE"] = previous


if __name__ == "__main__":
    unittest.main()
