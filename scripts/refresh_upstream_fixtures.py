#!/usr/bin/env python3
"""
Refresh the upstream fixtures from pinned commits.

Usage:
    python scripts/refresh_upstream_fixtures.py [--commit <name>=<sha> ...]

Options:
    --commit <name>=<sha>  Override a pin (repeatable; <name> is importer, doc-lineage or inv-man-intake)

This script clones the repositories at their pinned commits, runs each producer's
reference run, runs mosaic-import on the two run folders, and copies the output
folder to tests/fixtures/upstream/mosaic-output/.

If the new render-store.json has the same SHA-256 as the committed one, it prints
'unchanged mosaic-output' and leaves the folder untouched.
Otherwise it replaces the folder, updates store_sha256 in PINS.json, and prints
'updated mosaic-output <old hash> -> <new hash>'.

Any failed step exits 1 with the failing command and its output on stderr.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
PINS_FILE = REPO_ROOT / "tests" / "fixtures" / "upstream" / "PINS.json"
OUTPUT_DIR = REPO_ROOT / "tests" / "fixtures" / "upstream" / "mosaic-output"


def load_pins():
    """Load the PINS.json file."""
    if not PINS_FILE.exists():
        print(f"Error: PINS file not found: {PINS_FILE}", file=sys.stderr)
        sys.exit(1)
    with open(PINS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_pins(pins):
    """Save the PINS.json file with sorted keys and 2-space indent."""
    with open(PINS_FILE, "w", encoding="utf-8") as f:
        json.dump(pins, f, indent=2, sort_keys=True)
        f.write("\n")


def clone_repo(repo_url, commit, target_dir, extras=None):
    """Clone a repository and checkout a specific commit."""
    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    
    # Clone
    result = subprocess.run(
        ["git", "clone", "--quiet", repo_url, target_dir],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(f"Error cloning {repo_url}: {result.stderr}", file=sys.stderr)
        sys.exit(1)
    
    # Checkout commit
    result = subprocess.run(
        ["git", "checkout", "--quiet", commit],
        cwd=target_dir,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(f"Error checking out {commit} in {repo_url}: {result.stderr}", file=sys.stderr)
        sys.exit(1)
    
    # Create venv and install
    venv_dir = target_dir / ".venv"
    venv_bin = venv_dir / "bin" / "python"
    if sys.platform == "win32":
        venv_bin = venv_dir / "Scripts" / "python.exe"
    
    result = subprocess.run(
        [sys.executable, "-m", "venv", str(venv_dir)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(f"Error creating venv: {result.stderr}", file=sys.stderr)
        sys.exit(1)
    
    # Install the package with extras
    pip_cmd = [str(venv_bin), "-m", "pip", "install", "--quiet", "-e", "."]
    if extras and len(extras) > 0:
        pip_cmd.append(f"[{''.join(extras)}]")
    
    result = subprocess.run(
        pip_cmd,
        cwd=target_dir,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(f"Error installing package in {repo_url}: {result.stderr}", file=sys.stderr)
        sys.exit(1)
    
    return venv_dir


def run_command(cmd, cwd, env, replace_dict):
    """Run a command with dictionary replacements."""
    # Replace placeholders in command
    resolved_cmd = []
    for arg in cmd:
        for key, value in replace_dict.items():
            arg = arg.replace(key, value)
        resolved_cmd.append(arg)
    
    # Prepend venv bin to PATH
    new_env = os.environ.copy()
    new_env.update(env)
    venv_bin = Path(cwd) / ".venv" / "bin"
    if sys.platform == "win32":
        venv_bin = Path(cwd) / ".venv" / "Scripts"
    if venv_bin.exists():
        new_env["PATH"] = str(venv_bin) + os.pathsep + new_env.get("PATH", "")
    
    # Run the command
    result = subprocess.run(
        resolved_cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        env=new_env,
    )
    
    if result.returncode != 0:
        print(f"Error running command: {' '.join(resolved_cmd)}", file=sys.stderr)
        print(f"stdout: {result.stdout}", file=sys.stderr)
        print(f"stderr: {result.stderr}", file=sys.stderr)
        sys.exit(1)
    
    return result


def sha256_file(filepath):
    """Compute SHA-256 hash of a file."""
    with open(filepath, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description="Refresh upstream fixtures")
    parser.add_argument("--commit", action="append", dest="commits", default=[],
                        help="Override a pin (format: name=sha)")
    args = parser.parse_args()
    
    # Load pins
    pins = load_pins()
    
    # Apply overrides
    overrides = {}
    for commit_spec in args.commits:
        if "=" in commit_spec:
            name, sha = commit_spec.split("=", 1)
            overrides[name] = sha
    
    # Get pins with overrides applied
    importer = pins["importer"]
    producers = pins["producers"]
    
    if "importer" in overrides:
        importer["commit"] = overrides["importer"]
    for producer in producers:
        if producer["name"] in overrides:
            producer["commit"] = overrides[producer["name"]]
    
    # Create temporary directory
    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir = Path(tmpdir)
        
        # Clone and run producers
        producer_outputs = {}
        for producer in producers:
            print(f"Processing producer: {producer['name']}")
            repo_url = f"https://github.com/{producer['repo']}.git"
            commit = producer["commit"]
            
            # Clone to temp dir
            clone_dir = tmpdir / producer["name"]
            clone_repo(repo_url, commit, clone_dir, producer.get("extras"))
            
            # Run the command
            output_dir = tmpdir / f"{producer['name']}-run"
            output_dir.mkdir(parents=True, exist_ok=True)
            
            replace_dict = {"{output}": str(output_dir)}
            result = run_command(producer["command"], clone_dir, {}, replace_dict)
            
            producer_outputs[producer["name"]] = output_dir
            print(f"  Producer {producer['name']} output: {output_dir}")
        
        # Clone and run importer
        print(f"Processing importer: {importer['repo']}")
        importer_url = f"https://github.com/{importer['repo']}.git"
        importer_commit = importer["commit"]
        
        importer_dir = tmpdir / "importer"
        clone_repo(importer_url, importer_commit, importer_dir)
        
        # Run mosaic-import
        import_output_dir = tmpdir / "mosaic-output-new"
        import_output_dir.mkdir(parents=True, exist_ok=True)
        
        replace_dict = {
            "{output}": str(import_output_dir),
        }
        for producer in producers:
            replace_dict[f"{{run:{producer['name']}}}"] = str(producer_outputs[producer["name"]])
        
        result = run_command(importer["command"], importer_dir, {}, replace_dict)
        
        # Check the output
        render_store_file = import_output_dir / "render-store.json"
        if not render_store_file.exists():
            print(f"Error: render-store.json not found in {import_output_dir}", file=sys.stderr)
            sys.exit(1)
        
        new_hash = sha256_file(render_store_file)
        print(f"New render-store.json hash: {new_hash}")
        
        # Get current hash
        current_output_dir = REPO_ROOT / "tests" / "fixtures" / "upstream" / "mosaic-output"
        current_render_store = current_output_dir / "render-store.json"
        current_hash = None
        if current_render_store.exists():
            current_hash = sha256_file(current_render_store)
        
        # Compare
        if current_hash == new_hash:
            # No change
            print("unchanged mosaic-output")
            sys.exit(0)
        
        # Update the committed folder
        print(f"Updating mosaic-output from {current_hash or 'None'} to {new_hash}")
        
        # Remove old folder
        if current_output_dir.exists():
            shutil.rmtree(current_output_dir)
        
        # Copy new folder
        shutil.copytree(import_output_dir, current_output_dir)
        
        # Update PINS.json
        pins["store_sha256"] = new_hash
        save_pins(pins)
        
        if current_hash:
            print(f"updated mosaic-output {current_hash} -> {new_hash}")
        else:
            print(f"updated mosaic-output (new) -> {new_hash}")


if __name__ == "__main__":
    main()
