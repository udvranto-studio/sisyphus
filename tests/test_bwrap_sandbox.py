"""The bwrap sandbox, run for real. Skipped where bubblewrap isn't installed or can't start."""
import shutil
import subprocess

import pytest

from agent.config import Config
from agent.sandbox.bwrap_sandbox import BwrapSandbox, _bytes
from agent.sandbox.resource_limits import ResourceLimits
from agent.tools.file_editor import create_file, str_replace_edit
from tests.test_fixes import ctx, make_repo

usable = shutil.which("bwrap") and subprocess.run(
    ["bwrap", "--unshare-all", "--ro-bind", "/", "/", "true"], capture_output=True).returncode == 0
pytestmark = pytest.mark.skipif(not usable, reason="bwrap not installed or user namespaces disabled")


@pytest.fixture
def sb(tmp_path):
    host = make_repo(tmp_path / "host", {"pkg/mod.py": "VALUE = 1\n"})
    env = tmp_path / "env"   # what build_env makes, minus the pip install
    (env / "env").mkdir(parents=True)
    subprocess.run(["cp", "-a", f"{host}/.", str(env / "workspace")], check=True)
    sandbox = BwrapSandbox(str(env), host, ResourceLimits.from_config(Config()))
    sandbox.start()
    yield host, sandbox
    root = sandbox.container.root
    sandbox.stop()
    assert not root.exists()


def test_edits_sync_and_fresh_discards_sandbox_changes(sb):
    host, s = sb
    c = ctx(host, sandbox=s)
    str_replace_edit(c, "pkg/mod.py", "VALUE = 1", "VALUE = 2")
    create_file(c, "pkg/sub/new.py", "NEW = 1\n")
    code, out = s.exec("cat pkg/mod.py pkg/sub/new.py; echo $PATH")
    assert code == 0 and "VALUE = 2" in out and "NEW = 1" in out and out.split()[-1].startswith("/env/bin")
    s.exec(["python3", "-c", "open('pkg/mod.py','w').write('HACKED')"])
    assert (host / "pkg" / "mod.py").read_text() == "VALUE = 2\n"
    assert "VALUE = 2" in s.exec(["cat", "pkg/mod.py"], fresh=True)[1]


def test_host_files_and_network_are_hidden(sb, tmp_path):
    host, s = sb
    secret = tmp_path / "secret.txt"
    secret.write_text("s3cret")
    code, out = s.exec(["cat", str(secret), str(host / "pkg" / "mod.py")])
    assert code != 0 and "s3cret" not in out and "VALUE" not in out
    code, _ = s.exec(["python3", "-c", "import socket; socket.create_connection(('1.1.1.1', 53), timeout=3)"])
    assert code != 0


def test_planted_symlink_cannot_redirect_sync_onto_host(sb, tmp_path):
    host, s = sb
    outside = tmp_path / "outside"
    outside.mkdir()
    s.exec(["ln", "-s", str(outside), "pkg/sub"])   # sandbox plants pkg/sub -> host dir
    create_file(ctx(host, sandbox=s), "pkg/sub/new.py", "NEW = 1\n")
    try:
        s.exec(["true"])
    except RuntimeError:
        pass   # refusing the write is fine too
    assert not any(outside.iterdir())


def test_memory_sizes():
    assert _bytes("4g") == 4 << 30 and _bytes("512m") == 512 << 20 and _bytes("2GB") == 2 << 30
    assert _bytes("1024") == 1024
