"""Run one unchanged benchmark prompt on the pinned Qwen model over a local Unix socket."""
import argparse
from datetime import datetime, timezone
import hashlib
import http.client
import json
from pathlib import Path
import platform
import socket
import subprocess
import tempfile
import time

MODELS = {
    "4B": ("Qwen3-4B-Q4_K_M", "Qwen/Qwen3-4B-GGUF", "bc640142c66e1fdd12af0bd68f40445458f3869b",
           "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5"),
    "8B": ("Qwen3-8B-Q4_K_M", "Qwen/Qwen3-8B-GGUF", "7c41481f57cb95916b40956ab2f0b139b296d974",
           "d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785"),
    "9B": ("Qwen3.5-9B-Q8_0", "unsloth/Qwen3.5-9B-GGUF", "3885219b6810b007914f3a7950a8d1b469d598a5",
           "809626574d0cb43d4becfa56169980da2bb448f2299270f7be443cb89d0a6ae4"),
}
PROMPT_SHA256 = {
    "cedf0b91ea09d3839e8bef692f39c53989e14d013edf2fbd0ab098f7222c585f",
    "4ba53ecc85e42522b7b4205b4fb9e19b85654d74c2ff41d1e859054d8f1c5e9e",
    "d2b8bc075e062a3f00511dda417fffdf66442400fcb2c85fe7edace53e4f49eb",
    "dfa8e32c5dadd9011e578b9a639c8c8f34fbd3d3e303800f73e41e5b7afe5337",
    "f3af9a0f929b69f05e9cc666c85dec4fb416b33af9a341216bb998c4322b9a3d",
}


class LocalConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.host)


def query(sock_path, path, payload=None):
    conn = LocalConnection(str(sock_path), timeout=1800)
    try:
        body = json.dumps(payload).encode() if payload is not None else None
        conn.request("POST" if body else "GET", path, body=body,
                     headers={"Content-Type": "application/json", "Host": "localhost"})
        response = conn.getresponse()
        return response.status, json.load(response) if body and response.status == 200 else None
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", type=Path)
    parser.add_argument("gguf", type=Path)
    parser.add_argument("prompt", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--reasoning", choices=("on", "off"), default="off")
    parser.add_argument("--size", choices=MODELS, default="4B")
    args = parser.parse_args()
    model, model_repo, revision, weights_sha256 = MODELS[args.size]
    text = args.prompt.read_bytes()
    prompt_sha256 = hashlib.sha256(text).hexdigest()
    if prompt_sha256 not in PROMPT_SHA256:
        parser.error("Unexpected prompt SHA-256")
    with args.gguf.open("rb") as source:
        digest = hashlib.sha256()
        for chunk in iter(lambda: source.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
        if digest.hexdigest() != weights_sha256:
            parser.error("Unexpected weights SHA-256")
    args.output.mkdir(parents=True, exist_ok=False)
    options = ["--offline", "--no-ui", "--host", "<local-unix-socket>", "--parallel", "1",
               "--ctx-size", "8192", "--jinja", "--reasoning", args.reasoning, "--reasoning-format", "deepseek"]
    payload = {"model": model, "messages": [{"role": "user", "content": text.decode("utf-8")}],
               "temperature": 0, "seed": 42, "max_tokens": 6144 if args.reasoning == "on" else 3072}
    if args.size == "9B":
        if args.reasoning != "on":
            parser.error("The recorded 9B setting uses the model's native thinking mode")
        payload.update(temperature=0.6, top_p=0.95, top_k=20, min_p=0.0, presence_penalty=0.0, repeat_penalty=1.0)
    version = subprocess.run([args.server, "--version"], capture_output=True, check=True)
    build = (version.stdout + version.stderr).decode("utf-8").strip()
    if "build 13095, commit de96f03cd" not in build:
        parser.error("Use the pinned llama.cpp release b13095")
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        sock_path = Path(tmp) / "q.sock"
        command = [str(args.server), "--model", str(args.gguf), "--alias", model,
                   *(str(sock_path) if option == "<local-unix-socket>" else option for option in options)]
        with open(Path(tmp) / "server.log", "wb") as log:
            server = subprocess.Popen(command, stdout=log, stderr=log)
            try:
                for _ in range(120):
                    if server.poll() is not None:
                        log.flush()
                        raise RuntimeError("Server did not start: " + (Path(tmp) / "server.log").read_text()[-1800:])
                    try:
                        if query(sock_path, "/health")[0] == 200:
                            break
                    except (FileNotFoundError, ConnectionRefusedError):
                        pass
                    time.sleep(0.5)
                else:
                    raise RuntimeError("Local server readiness timed out")
                code, result = query(sock_path, "/v1/chat/completions", payload)
                if code != 200:
                    raise RuntimeError(f"Inference HTTP status {code}")
            finally:
                server.terminate()
                try:
                    server.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()
    choice = result["choices"][0]
    answer = choice["message"].get("content") or ""
    if "<think>" in answer or "</think>" in answer:
        raise ValueError("Expected reasoning to stay separate from the answer")
    (args.output / "answer.txt").write_bytes(answer.encode("utf-8"))
    metadata = {"provider": "Alibaba / Qwen", "model_repo": model_repo,
                "model_revision": revision, "model_file": model + ".gguf",
                "model_file_sha256": weights_sha256, "prompt_sha256": prompt_sha256,
                "llama_cpp_release": "b13095", "llama_cpp_build": build, "server_options": options,
                "request_options": {k: v for k, v in payload.items() if k != "messages"},
                "response": {k: result[k] for k in ("id", "model", "usage", "created", "system_fingerprint") if k in result},
                "finish_reason": choice.get("finish_reason"), "answer_sha256": hashlib.sha256(answer.encode()).hexdigest(),
                "platform": platform.system() + " " + platform.machine(),
                "recorded_at_utc": datetime.now(timezone.utc).isoformat()}
    if args.size == "9B":
        metadata["base_model"] = "Qwen/Qwen3.5-9B"
        metadata["quantized_by"] = "Unsloth"
    (args.output / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print("Recorded reply:", metadata["answer_sha256"], choice.get("finish_reason"), result.get("usage"))


if __name__ == "__main__":
    main()
