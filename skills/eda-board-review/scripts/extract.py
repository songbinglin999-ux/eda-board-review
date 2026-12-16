#!/usr/bin/env python3
"""Read a single-board, single-sheet EasyEDA Pro project with its desktop CLI."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

from footprint_marks import attach_marks


SCRIPT_DIR = Path(__file__).resolve().parent


def project_file(path):
    if path.is_dir():
        entries = list(path.glob("*.eprj3"))
        if len(entries) != 1:
            raise ValueError("The project directory must contain exactly one .eprj3 index")
        path = entries[0]
    if path.suffix.lower() != ".eprj3" or not path.is_file():
        raise ValueError("Expected a folder-format .eprj3 project index")
    if path.is_symlink():
        raise ValueError("Symlinks are not supported in the input project")
    return path.resolve()


def run_cli(binary, *args):
    run = subprocess.run([binary, *args], capture_output=True, text=True,
                         encoding="utf-8", timeout=130)
    try:
        reply = json.loads(run.stdout)
    except ValueError:
        raise RuntimeError(f"{args[0]} returned no CLI JSON. {run.stderr[:400]}") from None
    if run.returncode or not reply.get("ok"):
        raise RuntimeError(f"{args[0]} failed: {reply.get('error', run.stderr[:400])}")
    return reply.get("value")


def validate_project(index):
    profile = json.loads(index.read_text(encoding="utf-8")).get("profile", {})
    if any(len(profile.get(key, {})) != 1 for key in ("boards", "schematics", "sheets", "pcbs")):
        raise ValueError("Only one board with one schematic sheet and one PCB is supported")
    board_id = next(iter(profile["boards"]))
    schematic_id, schematic = next(iter(profile["schematics"].items()))
    pcb = next(iter(profile["pcbs"].values()))
    page = next(iter(profile["sheets"].values()))
    if (schematic.get("board") != board_id or pcb.get("board") != board_id
            or page.get("schematic_uuid") != schematic_id):
        raise ValueError("The schematic page and PCB must belong to the same board")
    if any(item.is_symlink() for item in index.parent.rglob("*")):
        raise ValueError("Copy the project without symbolic links before extraction")


def invoke_project_copy(binary, index, script):
    """Run a native script on a caller-owned working copy, in a fresh session."""
    session = run_cli(binary, "open", "--headless", "--path", str(index))["sessionId"]
    try:
        # Opening a window and loading its project tree are separate operations.
        deadline = time.monotonic() + 50
        query = ("return {pages: await eda.dmt_Schematic.getAllSchematicPagesInfo(), "
                 "pcbs: await eda.dmt_Pcb.getAllPcbsInfo(), "
                 "boards: await eda.dmt_Board.getAllBoardsInfo()};")
        while True:
            tree = run_cli(binary, "invoke", "--session", session, "--code", query)
            if tree and all(tree.get(key) for key in ("pages", "pcbs", "boards")):
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("The editor did not load the project tree")
            time.sleep(0.5)
        if any(len(tree[key]) != 1 for key in ("pages", "pcbs", "boards")):
            raise ValueError("The live editor reports more than one board, page or PCB")
        return run_cli(binary, "invoke", "--session", session, "--code-file",
                       str(script), "--timeout", "100000")
    finally:
        run_cli(binary, "session", "close", "--session", session, "--destroy")


def design_digest(folder):
    """Identify saved design files on the disposable copy before the editor opens it."""
    extensions = {".eprj3", ".esch2", ".epcb2", ".ecfg", ".evar"}
    files = sorted(p for p in folder.rglob("*") if p.suffix.lower() in extensions and p.is_file())
    if not {".eprj3", ".esch2", ".epcb2"} <= {p.suffix.lower() for p in files}:
        return None
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(folder).as_posix().encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def extract(binary, index):
    validate_project(index)
    with tempfile.TemporaryDirectory(prefix="eda-board-review-") as temp:
        copy = Path(temp) / "project"
        if copy.resolve().is_relative_to(index.parent):
            raise ValueError("Use a dedicated input project directory outside the temporary directory root")
        shutil.copytree(index.parent, copy)
        digest = design_digest(copy)
        result = invoke_project_copy(binary, copy / index.name, SCRIPT_DIR / "read_board.js")
        if isinstance(result, dict):
            attach_marks(copy, result)
            result["capture"] = {"id": uuid.uuid4().hex, "design_sha256": digest}
        return result


def cli_binary(choice):
    choice = choice or os.environ.get("EDA_CLI")
    binary = shutil.which(choice) if choice else shutil.which("lceda-pro") or shutil.which("easyeda-pro")
    if not binary:
        raise ValueError("Set --cli or EDA_CLI to the EasyEDA Pro desktop CLI executable")
    return binary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cli", help="Desktop CLI executable (otherwise EDA_CLI or PATH)")
    args = parser.parse_args()
    index = project_file(args.project)
    output = args.output.resolve()
    if output.is_relative_to(index.parent):
        raise ValueError("Write the snapshot outside the input project directory")
    binary = cli_binary(args.cli)
    snapshot = extract(binary, index)
    if not isinstance(snapshot, dict) or snapshot.get("schema") != 1:
        raise RuntimeError("The editor returned an incomplete snapshot")
    output.parent.mkdir(parents=True, exist_ok=True)
    # A failed extraction never overwrites an existing snapshot.
    with tempfile.NamedTemporaryFile("w", dir=output.parent, delete=False, encoding="utf-8") as out:
        temp = Path(out.name)
        try:
            json.dump(snapshot, out, ensure_ascii=False, indent=2, allow_nan=False)
            out.write("\n")
            out.close()
            os.replace(temp, output)
        finally:
            temp.unlink(missing_ok=True)
    print(output)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired) as error:
        sys.exit(f"extract: {error}")
