def run_shell(ctx, command):
    # The container is the security boundary (no network, no capabilities, disposable copy of the repo),
    # so the command runs as-is in bash. Its file changes are discarded before each test run.
    if not str(command).strip():
        return "ERROR: empty command"
    code, out = ctx.sandbox.exec(command, timeout=ctx.config.command_timeout)
    return f"[exit {code}]\n{out}"
