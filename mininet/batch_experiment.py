#!/usr/bin/env python3
"""Run one Mininet experiment config across protocols and seeds."""

import argparse
import copy
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


def _coerce_yaml_scalar(value: str):
    value = value.strip()
    if value in ("", "null", "Null", "NULL", "~"):
        return None
    if value in ("true", "True", "TRUE"):
        return True
    if value in ("false", "False", "FALSE"):
        return False
    if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
        return value[1:-1]
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


def simple_yaml_load(path: Path):
    data = {}
    current_list = None
    for raw in path.read_text().splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        if line.startswith("  - ") and current_list is not None:
            data[current_list].append(_coerce_yaml_scalar(line[4:]))
            continue
        current_list = None
        if ":" not in line:
            raise SystemExit(f"unsupported YAML line in {path}: {raw}")
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if value == "":
            data[key] = []
            current_list = key
        else:
            data[key] = _coerce_yaml_scalar(value)
    return data


def load_yaml(path: Path):
    if yaml is None:
        data = simple_yaml_load(path)
    else:
        with path.open() as f:
            data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise SystemExit(f"batch config must be a mapping: {path}")
    return data


def write_yaml(path: Path, data):
    if yaml is None:
        with path.open("w") as f:
            for key, value in data.items():
                if isinstance(value, list):
                    f.write(f"{key}:\n")
                    for item in value:
                        f.write(f"  - {item}\n")
                else:
                    f.write(f"{key}: {value}\n")
    else:
        with path.open("w") as f:
            yaml.safe_dump(data, f, sort_keys=False)


def slug(value: str) -> str:
    return value.lower().replace("-", "").replace("_", "")


def main():
    parser = argparse.ArgumentParser(description="Run batch FA-DCTCP/OASIS/DCTCP/TCP Mininet experiments")
    parser.add_argument("--batch-config", default="mininet/configs/batch.yml")
    parser.add_argument("--output-root", default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    batch_path = Path(args.batch_config)
    batch = load_yaml(batch_path)
    base_config_path = Path(batch.get("config", "mininet/configs/default.yml"))
    if not base_config_path.exists():
        base_config_path = batch_path.parent / str(batch.get("config"))
    base = load_yaml(base_config_path)

    protocols = batch.get("protocols", ["FA-DCTCP", "OASIS", "DCTCP", "TCP"])
    seeds = batch.get("seeds", [base.get("seed", 42)])
    run_id = batch.get("run_id") or dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_root = Path(args.output_root or batch.get("output_root", "mininet/results/batch")) / run_id
    output_root.mkdir(parents=True, exist_ok=True)

    manifest = {
        "run_id": run_id,
        "batch_config": str(batch_path),
        "base_config": str(base_config_path),
        "runs": [],
    }

    runner = Path(__file__).resolve().parent / "fadctcp_dumbbell.py"
    failures = []
    # Seed-major order: all protocols of one seed run back to back, so slow drift of the
    # machine (thermal, background load) is not confounded with the protocol.
    for seed in seeds:
        for protocol in protocols:
            run_config = copy.deepcopy(base)
            run_config["protocol"] = protocol
            run_config["seed"] = int(seed)
            run_dir = output_root / f"protocol={slug(str(protocol))}" / f"seed={seed}"
            run_dir.mkdir(parents=True, exist_ok=True)
            run_config["output_dir"] = str(run_dir)
            run_config_path = run_dir / "config.yml"
            write_yaml(run_config_path, run_config)

            cmd = [sys.executable, str(runner), "--config", str(run_config_path)]
            entry = {"protocol": protocol, "seed": int(seed), "output_dir": str(run_dir), "config": str(run_config_path), "command": cmd}
            manifest["runs"].append(entry)
            if args.dry_run:
                print(" ".join(cmd))
                continue
            with (run_dir / "driver.log").open("w") as log:
                rc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT).returncode
            entry["returncode"] = rc
            ok = rc == 0 and (run_dir / "metrics.json").exists()
            print(f"[{'ok' if ok else 'FAILED'}] {protocol} seed={seed} -> {run_dir}", flush=True)
            if not ok:
                failures.append(entry)
    manifest["failures"] = len(failures)

    (output_root / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(f"runs: {len(manifest['runs'])}, failures: {manifest.get('failures', 0)}")
    if manifest.get("failures"):
        sys.exit(1)


if __name__ == "__main__":
    main()
