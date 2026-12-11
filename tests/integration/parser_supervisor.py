"""Test the parser supervisor inside the real networkless container."""

import json
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from unittest.mock import patch

import parser


def verify():
    assert os.getuid() == 10002
    assert set(os.listdir("/sys/class/net")) == {"lo"}
    assert not Path("/run/secrets").exists()
    assert not Path("/var/run/docker.sock").exists()
    assert not Path("/storage").exists()
    try:
        socket.create_connection(("198.51.100.1", 443), timeout=0.2)
    except OSError:
        pass
    else:
        raise AssertionError("Offline parser opened an external connection")
    try:
        Path("/spool/input/parser-test-probe").touch(exist_ok=False)
    except OSError:
        pass
    else:
        raise AssertionError("Parser could modify the input spool")

    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        script = root / "child.py"
        script.write_text("raise SystemExit(7)\n")
        metadata = {"run_id": "synthetic", "generation": 1}
        crashed = root / "crashed"
        missed = root / "timed-out"
        with patch.object(parser, "__file__", str(script)):
            parser.supervise(metadata, crashed, timeout_seconds=2)
            marker = json.loads((crashed / "complete.json").read_text())
            assert marker == {"input": metadata, "error": "PARSER_FAILED"}

            child_id = root / "pid"
            script.write_text(
                "from pathlib import Path\nimport os, time\n"
                f"Path({str(child_id)!r}).write_text(str(os.getpid()))\n"
                "time.sleep(30)\n"
            )
            parser.supervise(metadata, missed, timeout_seconds=1)
            assert json.loads((missed / "complete.json").read_text())["error"] == "PARSER_TIMEOUT"
            assert child_id.exists()
            try:
                os.kill(int(child_id.read_text()), 0)
            except ProcessLookupError:
                pass
            else:
                raise AssertionError("Timed-out parser process survived its completion marker")
    print("Parser network denial, mount boundaries, child crash and enforced process-group timeout passed.")


verify()
