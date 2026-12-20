#!/usr/bin/env python3
"""Run the extraction CLI with a local JSON configuration and a fresh checkpoint."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parent.parent
TEXT = {"profile", "source_language", "target_language", "model"}
COLUMNS = {"src_col", "key_col", "gl_cn_col", "gl_en_col", "src_target_col"}
FLAGS = {"bilingual", "no_translate"}


def build_argv(config, name):
    spec = json.loads(config.read_text(encoding="utf-8"))
    if not isinstance(spec, dict) or not {"source", "profile"} <= spec.keys():
        raise ValueError("source and profile are required")
    if spec.keys() - (TEXT | COLUMNS | FLAGS | {"source", "glossary", "concurrent"}):
        raise ValueError("Unknown option. Set credentials and service URLs in the environment.")
    if not re.fullmatch(r"[\w.-]+", str(spec["profile"])):
        raise ValueError("Invalid profile name")
    if not (ROOT / "profiles" / f"{spec['profile']}.yaml").is_file():
        raise ValueError("Profile not found in profiles/")
    argv = [sys.executable, str(ROOT / "cli.py")]
    for key, value in spec.items():
        option = "--" + key.replace("_", "-")
        if key in FLAGS:
            if type(value) is not bool:
                raise ValueError(f"{key} must be true or false")
            if value:
                argv.append(option)
            continue
        if key in COLUMNS or key == "concurrent":
            if type(value) is not int or value < (1 if key == "concurrent" else 0):
                raise ValueError(f"Invalid integer for {key}")
        elif not isinstance(value, str) or not value.strip():
            raise ValueError(f"Invalid text for {key}")
        if key in {"source", "glossary"}:
            value = (config.parent / value).resolve(strict=True)
            if not value.is_file():
                raise ValueError(f"Expected a file for {key}")
        argv.extend([option, str(value)])
    output = ROOT / "output" / name
    checkpoint = ROOT / "output" / "_checkpoints" / name
    if output.exists() or checkpoint.exists():
        raise ValueError("This run already exists")
    return argv + ["--output", str(output), "--checkpoint", str(checkpoint)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path, help="Local JSON file")
    parser.add_argument("--dry-run", action="store_true", help="Print the command without running it")
    args = parser.parse_args()
    name = time.strftime("rerun_%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:10]
    try:
        argv = build_argv(args.config.resolve(), name)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(shlex.join(argv), flush=True)
    if args.dry_run:
        return 0
    if not os.getenv("OPENAI_API_KEY"):
        parser.error("Set OPENAI_API_KEY before running extraction")
    return subprocess.call(argv, cwd=ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
