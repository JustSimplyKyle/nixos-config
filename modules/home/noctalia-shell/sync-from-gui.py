#!/usr/bin/env nix-shell
#!nix-shell -i python3 -p python3
"""
Noctalia v5 GUI Config Export Helper
Exports your merged Noctalia v5 configuration (declarative config.toml + GUI overrides
in ~/.local/state/noctalia/settings.toml) so you can fold GUI tweaks back into
modules/home/noctalia-shell/default.nix.
"""

import shutil
import subprocess
import sys
from pathlib import Path


def main() -> int:
    script_dir = Path(__file__).parent
    out_file = script_dir / "exported-gui-config.toml"
    state_file = Path.home() / ".local" / "state" / "noctalia" / "settings.toml"

    noctalia_bin = shutil.which("noctalia")
    if noctalia_bin:
        result = subprocess.run(
            [noctalia_bin, "config", "export", "--credentials", "omit"],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(f"Error running noctalia config export:\n{result.stderr}", file=sys.stderr)
            return result.returncode
        out_file.write_text(result.stdout)
        print(f"✓ Exported merged Noctalia v5 config to: {out_file}")
    elif state_file.exists():
        out_file.write_text(state_file.read_text())
        print(f"✓ Copied GUI overrides from {state_file} to: {out_file}")
    else:
        print(
            f"Error: neither 'noctalia' on PATH nor {state_file} was found.",
            file=sys.stderr,
        )
        return 1

    print("\nGUI overrides live in: ~/.local/state/noctalia/settings.toml")
    print("Declarative base lives in: modules/home/noctalia-shell/default.nix")
    print(f"Review {out_file} to fold any GUI tweaks into programs.noctalia.settings.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
