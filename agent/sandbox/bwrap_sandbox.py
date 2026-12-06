"""No-Docker sandbox for Linux, built on bubblewrap (bwrap).

The sandbox sees only the system's read-only /usr, /etc and libraries, plus its own copy of the repo at
/workspace and its own virtualenv at /env. Your home folder, /run (the Docker socket), /tmp and the
network are not visible. Weaker than a container: it shares the host's kernel, tools and Python.
"""
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from agent.sandbox.docker_manager import WORKDIR, DockerSandbox
from agent.sandbox.env_builder import detect_language, render_dockerfile
from agent.utils.git import run_git

ENV = "/env"
HOST_TOOLS = ("bwrap", "git", "rg", "timeout", "tar", "cp")


def _python() -> Path:
    return Path(sys.executable).resolve()   # the real interpreter, not a venv's symlink


def bwrap_argv(ws, env, network: bool = False) -> list[str]:
    argv = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session"]
    for d in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/lib32", "/etc"):
        argv += ["--ro-bind-try", d, d]
    prefix = Path(sys.base_prefix).resolve()
    if not prefix.is_relative_to("/usr"):   # e.g. a pyenv or uv Python under $HOME
        argv += ["--ro-bind", str(prefix), str(prefix)]
    argv += [
        "--dev-bind", "/dev/null", "/etc/profile",   # login shells (`bash -lc`) would reset PATH
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
        "--bind", str(ws), WORKDIR, "--bind", str(env), ENV, "--chdir", WORKDIR,
        "--clearenv", "--setenv", "PATH", f"{ENV}/bin:/usr/local/bin:/usr/bin:/bin",
        "--setenv", "HOME", "/tmp", "--setenv", "VIRTUAL_ENV", ENV,
        "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
    ]
    if network:   # /etc/resolv.conf is often a link into /run/systemd/resolve
        argv += ["--share-net", "--ro-bind-try", "/run/systemd/resolve", "/run/systemd/resolve"]
    return argv


def _bytes(size: str) -> int:
    s = size.strip().lower().rstrip("b")
    units = {"k": 1 << 10, "m": 1 << 20, "g": 1 << 30}
    return int(float(s[:-1]) * units[s[-1]]) if s[-1] in units else int(s)


class BwrapContainer:
    """Plays the docker container's part for DockerSandbox, so its sync logic is reused as is.
    Every file operation, archive extraction included, runs inside bwrap: a symlink the sandboxed
    code planted in /workspace can't redirect a write onto the host."""

    def __init__(self, root: Path, limits):
        self.root = root
        self.limits = limits

    def _run(self, argv, data=None):
        # shortcut: memory is capped per process (ulimit -d); there is no CPU or process-count cap
        # as with Docker's cgroups. Use the Docker sandbox for untrusted repos on shared machines.
        kb = _bytes(self.limits.memory) // 1024
        full = [*bwrap_argv(self.root / "workspace", self.root / "env", self.limits.network != "none"),
                "bash", "-c", f'ulimit -d {kb} && exec "$@"', "_", *argv]
        p = subprocess.run(full, input=data, stdin=None if data is not None else subprocess.DEVNULL,
                           capture_output=True)
        return p.returncode, p.stdout + p.stderr

    def exec_run(self, argv, workdir=None):
        code, out = self._run(argv)
        return SimpleNamespace(exit_code=code, output=out)

    def put_archive(self, path, data):
        code, out = self._run(["tar", "-xf", "-", "-C", path], data)
        if code != 0:
            raise RuntimeError(f"copying edits into the sandbox failed: {out[-300:]!r}")
        return True

    def remove(self, force=False):
        shutil.rmtree(self.root, ignore_errors=True)


class BwrapSandbox(DockerSandbox):
    """DockerSandbox with bwrap in place of a container. `image` is the env dir from build_env."""

    def start(self):
        root = Path(tempfile.mkdtemp(prefix="sisyphus-sandbox-"))
        subprocess.run(["cp", "-a", "--reflink=auto", f"{self.image}/.", str(root)], check=True)
        self.container = BwrapContainer(root, self.limits)
        self._image_untracked = self._container_untracked()


def build_env(repo_path, cfg) -> str:
    """Build (or reuse) a copy of the repo with its dependencies installed in a virtualenv, the
    bwrap counterpart of env_builder.build_image. Installing runs inside bwrap with network on."""
    missing = [t for t in HOST_TOOLS if not shutil.which(t)]
    if missing:
        raise RuntimeError(f"--sandbox bwrap needs {', '.join(missing)} installed "
                           "(packages: bubblewrap, git, ripgrep, coreutils, tar)")
    repo_path = Path(repo_path).resolve()
    detect_language(repo_path)   # raises for unsupported repos
    # Same install steps as the Docker image, so both sandboxes see the same environment.
    steps = [line[4:] for line in render_dockerfile(repo_path, "-").splitlines() if line.startswith("RUN ")]
    script = "\n".join(["set -e", f"{_python()} -m venv {ENV}", *steps])

    sha = run_git("rev-parse", "HEAD", repo=repo_path).stdout.strip()
    key = hashlib.sha1(f"{repo_path}{sha}{script}".encode()).hexdigest()[:12]
    final = Path(cfg.envs_dir) / key
    if final.is_dir():
        return str(final)

    partial = final.with_name(key + ".partial")
    shutil.rmtree(partial, ignore_errors=True)
    (partial / "env").mkdir(parents=True)
    subprocess.run(["cp", "-a", f"{repo_path}/.", str(partial / "workspace")], check=True)
    p = subprocess.run([*bwrap_argv(partial / "workspace", partial / "env", network=True),
                        "bash", "-c", script], stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if p.returncode != 0:
        shutil.rmtree(partial, ignore_errors=True)
        raise RuntimeError(f"building the bwrap sandbox failed:\n{(p.stdout + p.stderr)[-2000:]}")
    partial.rename(final)
    return str(final)
