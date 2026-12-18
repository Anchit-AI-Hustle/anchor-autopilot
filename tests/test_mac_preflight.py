"""The Mac renderer should wait for real GPU work, not an idle Ollama daemon."""
import os
import shlex
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _run(tmp_path: Path, ollama_output: str):
    bins = tmp_path / "bin"
    bins.mkdir()
    lines = ollama_output.splitlines()
    scripts = {
        "sysctl": "#!/bin/sh\n[ \"$2\" = hw.ncpu ] && echo 10 || echo '{ 0.10 0.12 0.13 }'\n",
        "pgrep": "#!/bin/sh\ncase \"$2\" in *ollama*) echo '1581 Ollama'; exit 0;; *) exit 1;; esac\n",
        "ollama": "#!/bin/sh\nprintf '%s\\n' " + " ".join(shlex.quote(x) for x in lines) + "\n",
        "memory_pressure": "#!/bin/sh\necho 'System-wide memory free percentage: 80%'\n",
        "pmset": "#!/bin/sh\ncase \"$2\" in batt) echo \"Now drawing from 'AC Power'\";; therm) echo 'CPU_Speed_Limit = 100';; esac\n",
        "sleep": "#!/bin/sh\nexit 0\n",
    }
    for name, body in scripts.items():
        p = bins / name
        p.write_text(body)
        p.chmod(0o755)
    env = {**os.environ, "PATH": f"{bins}:/usr/bin:/bin", "ANCHOR_PREFLIGHT_MAX_WAIT": "0",
           "ANCHOR_PREFLIGHT_STEP": "1"}
    return subprocess.run(["bash", str(ROOT / "tools" / "mac-preflight.sh")], env=env,
                          capture_output=True, text=True)


def test_idle_ollama_daemon_does_not_block_render(tmp_path):
    result = _run(tmp_path, "NAME ID SIZE PROCESSOR CONTEXT UNTIL")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "mac-preflight: ready to render" in result.stdout
    assert "Competing local GPU" not in result.stdout


def test_loaded_ollama_model_still_blocks_render(tmp_path):
    result = _run(tmp_path, "NAME ID SIZE PROCESSOR CONTEXT UNTIL\nqwen3:8b abc 5GB 100% GPU 4096 2m")
    assert result.returncode == 75
    assert "Ollama models: qwen3:8b" in result.stdout
    assert "protect interactive use" in result.stdout
