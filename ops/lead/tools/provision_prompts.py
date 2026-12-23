"""Write every shipped LLM profile prompt (PROFILE_PROMPTS) to its pinned asset file. Usage: provision_prompts.py ASSET_ROOT"""
import os
import sys
from hashlib import sha256
from pathlib import Path

from cognia.runtime.profiles import DEFAULT_PROFILES, PROFILE_PROMPTS

root = Path(sys.argv[1]).resolve(strict=True)
for profile_id, prompt in PROFILE_PROMPTS.items():
    (asset,) = [a for a in DEFAULT_PROFILES[profile_id].assets if a.role == "prompt"]
    digest = sha256(prompt).hexdigest()
    if digest != asset.sha256:
        sys.exit(f"PIN_MISMATCH {profile_id} {digest[:8]} != {asset.sha256[:8]}")
    path = root / asset.relative_path
    state = "same"
    if not path.is_file() or path.read_bytes() != prompt:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(prompt)
        os.replace(tmp, path)
        state = "written"
    print(f"PROMPT {profile_id} {path.name} {digest[:8]} {state}")
