import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SHELL_PATH = shutil.which("sh")
HAS_POSIX_SHELL = SHELL_PATH is not None
SHELL = SHELL_PATH if SHELL_PATH is not None else "sh"
SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "deploy.sh"

FAKE_DOCKER = """#!/bin/sh
printf '%s\\n' "$*" >> "$DOCKER_LOG"
if [ "$1" = "compose" ] && [ "$2" = "config" ]; then
    if [ "$3" = "--services" ]; then
        printf 'bot\\nworker\\n'
    else
        printf '%s:latest\\n%s:latest\\n' "$GHCR_IMAGE" "$GHCR_IMAGE"
    fi
    exit 0
fi
if [ "$1" = "compose" ] && [ "$2" = "ps" ]; then
    printf 'bot-container\\nworker-container\\n'
    exit 0
fi
if [ "$1" = "inspect" ]; then
    printf '%s\\n' "$CURRENT_IMAGE_ID"
    exit 0
fi
if [ "$1" = "image" ] && [ "$2" = "inspect" ]; then
    printf '%s\\n' "$TARGET_IMAGE_ID"
    exit 0
fi
if [ "$1" = "compose" ] && [ "$2" = "up" ]; then
    if [ "${IMAGE_TAG:-latest}" = "rollback" ]; then
        exit 0
    fi
    if [ "${FAIL_UPDATE:-0}" = "1" ]; then
        exit 1
    fi
fi
exit 0
"""


@unittest.skipUnless(HAS_POSIX_SHELL, "requires a POSIX shell")
class TestDeployScript(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.bin_directory = self.directory / "bin"
        self.bin_directory.mkdir()
        fake_docker = self.bin_directory / "docker"
        fake_docker.write_text(FAKE_DOCKER, encoding="utf-8")
        fake_docker.chmod(0o755)
        self.state_directory = self.directory / "state"
        self.state_directory.mkdir()
        self.log_file = self.directory / "docker.log"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def run_update(
        self, current_image_id: str, target_image_id: str, fail_update: bool = False
    ) -> subprocess.CompletedProcess[str]:
        environment = os.environ.copy()
        environment.update(
            {
                "PATH": f"{self.bin_directory}{os.pathsep}{environment['PATH']}",
                "STATE_DIRECTORY": str(self.state_directory),
                "GHCR_IMAGE": "ghcr.io/example/bot",
                "CURRENT_IMAGE_ID": current_image_id,
                "TARGET_IMAGE_ID": target_image_id,
                "DOCKER_LOG": str(self.log_file),
                "FAIL_UPDATE": "1" if fail_update else "0",
            }
        )
        return subprocess.run(
            [SHELL, str(SCRIPT)],
            cwd=self.directory,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_skips_unchanged_image_and_rolls_back_failed_update_once(self) -> None:
        unchanged = self.run_update("sha256:same", "sha256:same")
        self.assertEqual(unchanged.returncode, 0, unchanged.stderr)
        self.assertNotIn("compose up", self.log_file.read_text(encoding="utf-8"))

        self.log_file.write_text("", encoding="utf-8")
        failed = self.run_update("sha256:old", "sha256:new", fail_update=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(
            (self.state_directory / "failed-image-id").read_text(encoding="utf-8").strip(),
            "sha256:new",
        )
        self.assertEqual(
            sum(line.startswith("compose up") for line in self.log_file.read_text().splitlines()),
            2,
        )

        self.log_file.write_text("", encoding="utf-8")
        skipped = self.run_update("sha256:old", "sha256:new")
        self.assertEqual(skipped.returncode, 0, skipped.stderr)
        self.assertNotIn("compose up", self.log_file.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
