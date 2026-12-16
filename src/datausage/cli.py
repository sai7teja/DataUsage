"""CLI tool to validate sanitized workflow templates and render local deployment JSONs."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .workflows import render_workflow_template, validate_workflow_invariants


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip()
    return values


def cmd_validate(workflows_dir: Path) -> int:
    templates = sorted(workflows_dir.glob("*.template.json"))
    if not templates:
        print(f"No *.template.json files found in {workflows_dir}", file=sys.stderr)
        return 1

    all_errors: list[str] = []
    for tpl in templates:
        wf = json.loads(tpl.read_text(encoding="utf-8"))
        errs = validate_workflow_invariants(wf, require_templated=True)
        if errs:
            for err in errs:
                all_errors.append(f"{tpl.name}: {err}")
        else:
            print(f"OK: {tpl.name}")

    if all_errors:
        for err in all_errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    return 0


def cmd_render(workflows_dir: Path, env_file: Path, out_dir: Path) -> int:
    env = _parse_env_file(env_file)
    templates = sorted(workflows_dir.glob("*.template.json"))
    if not templates:
        print(f"No *.template.json files found in {workflows_dir}", file=sys.stderr)
        return 1

    out_dir.mkdir(parents=True, exist_ok=True)
    for tpl in templates:
        rendered = render_workflow_template(tpl.read_text(encoding="utf-8"), env)
        out_name = tpl.name.replace(".template.json", ".rendered.json")
        out_path = out_dir / out_name
        out_path.write_text(json.dumps(rendered, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Rendered -> {out_path}")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="DataUsage JioFiber n8n workflow toolkit")
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate", help="Validate sanitized n8n workflow templates")
    p_val.add_argument("--workflows-dir", type=Path, default=Path("workflows"))

    p_ren = sub.add_parser("render", help="Render templates locally with private .env values")
    p_ren.add_argument("--workflows-dir", type=Path, default=Path("workflows"))
    p_ren.add_argument("--env-file", type=Path, default=Path(".env"))
    p_ren.add_argument("--out-dir", type=Path, default=Path("dist"))

    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.command == "validate":
        return cmd_validate(args.workflows_dir)
    if args.command == "render":
        return cmd_render(args.workflows_dir, args.env_file, args.out_dir)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
