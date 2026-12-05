import subprocess


def stop_process(proc: subprocess.Popen | None):
    """Let an owned child finalize its output, then reap it."""
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=4)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
