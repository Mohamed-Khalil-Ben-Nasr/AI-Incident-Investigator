"""Launch the official OpenTelemetry Demo locally with a restricted Compose overlay."""

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path

VERSION = "3.2.0"
ROOT = Path(__file__).resolve().parents[1] / ".investigator"
DEMO = ROOT / "otel-demo"
CONFIG = ROOT / "demo.compose.json"
FLAGS = ROOT / "flags"
PROJECT = "investigator-test"
COMPOSE = ["docker", "compose", "-p", PROJECT]
PORTS = {"frontend-proxy": 8080, "prometheus": 9090, "opensearch": 9200}


def prepare():
    ROOT.mkdir(exist_ok=True)
    if not DEMO.exists():
        subprocess.run(
            [
                "git",
                "clone",
                "--depth",
                "1",
                "--branch",
                VERSION,
                "https://github.com/open-telemetry/opentelemetry-demo.git",
                DEMO,
            ],
            check=True,
        )
    if not FLAGS.exists():
        shutil.copytree(DEMO / "src/flagd", FLAGS)
    original = [
        *COMPOSE,
        "--env-file",
        ".env",
        "--env-file",
        ".env.override",
        "-f",
        "compose.yaml",
        "-f",
        "compose.observability.yaml",
    ]
    data = subprocess.check_output(
        [*original, "config", "--format", "json"],
        cwd=DEMO,
        env={**os.environ, "DEMO_VERSION": VERSION},
    )
    config = json.loads(data)
    config["networks"]["default"]["name"] = PROJECT + "_default"
    for name, service in config["services"].items():
        service.pop("build", None)
        service.pop("container_name", None)
        service["restart"] = "no"
        # The upstream 20 MiB limits killed Go services during the healthy load test.
        if name in {"checkout", "product-catalog", "currency", "shipping"}:
            service["deploy"]["resources"]["limits"]["memory"] = "96M"
            if "GOMEMLIMIT" in service["environment"]:
                service["environment"]["GOMEMLIMIT"] = "72MiB"
        # Keep internal service discovery but expose only the three capture endpoints.
        service.pop("ports", None)
        if name in PORTS:
            port = PORTS[name]
            service["ports"] = [f"127.0.0.1:{port}:{port}"]
        mounts = []
        for mount in service.get("volumes", []):
            if mount["type"] == "bind":
                path = Path(mount["source"]).resolve()
                if not path.is_relative_to(DEMO):
                    continue  # No access to host root or Docker socket.
                if path == DEMO / "src/flagd":
                    mount["source"] = str(FLAGS)
                if name == "otel-collector":
                    content = (
                        path.read_text().replace("docker_stats, ", "").replace("host_metrics, ", "")
                    )
                    # The collector validates even unused receiver directories during startup.
                    content = content.replace("root_path: /hostfs", "root_path: /")
                    target = ROOT / path.name
                    target.write_text(content.replace("[env, docker, system]", "[env, system]"))
                    mount["source"] = str(target)
            mounts.append(mount)
        service["volumes"] = mounts
    CONFIG.write_text(json.dumps(config, indent=2))


def payment(variant):
    path = FLAGS / "demo.flagd.json"
    flags = json.loads(path.read_text())
    flags["flags"]["paymentFailure"]["defaultVariant"] = variant
    path.write_text(json.dumps(flags, indent=2))
    print(f"Demo paymentFailure = {variant}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["up", "fail", "restore", "down", "ps"])
    action = parser.parse_args().action
    if action == "up":
        prepare()
        payment("off")
    if action in {"fail", "restore"}:
        payment("100%" if action == "fail" else "off")
    else:
        args = ["up", "-d", "--no-build"] if action == "up" else [action]
        subprocess.run([*COMPOSE, "-f", CONFIG, *args], check=True)
