#!/usr/bin/env python3
"""One-command deployment helper for the Confluence MCP server.

The script builds the Docker image (unless --skip-build is provided), stops any
existing container with the chosen name, and starts a new container bound to
port 43043. Secrets are passed via --env-file (defaults to .env).
"""

from __future__ import annotations

import argparse
import os
import platform
import shlex
import subprocess
import sys
from pathlib import Path

from rich.console import Console
from rich.table import Table

console = Console()

DEFAULT_IMAGE = "confluence-mcp-server:latest"
DEFAULT_CONTAINER = "confluence-mcp-server"
DEFAULT_PORT = 43043


def run_command(command: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    console.print(f"[cyan]$ {shlex.join(command)}[/cyan]")
    return subprocess.run(command, check=check)


def detect_platform() -> str:
    machine = platform.machine().lower()
    if machine in {"arm64", "aarch64"}:
        return "linux/arm64"
    return "linux/amd64"


def build_image(dockerfile: str, image: str, platform_name: str) -> None:
    console.print("Building Docker image...")
    run_command(
        [
            "docker",
            "build",
            "-f",
            dockerfile,
            "--platform",
            platform_name,
            "--build-arg",
            f"USER_ID={os.getuid()}",
            "--build-arg",
            f"GROUP_ID={os.getgid()}",
            "-t",
            image,
            ".",
        ]
    )


def stop_container(container: str) -> None:
    result = subprocess.run(
        ["docker", "ps", "-a", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
        check=True,
    )
    if container in result.stdout.splitlines():
        console.print(f"Stopping existing container {container}...")
        subprocess.run(["docker", "stop", container], check=False)
        subprocess.run(["docker", "rm", container], check=False)


def run_container(
    *,
    container: str,
    image: str,
    host_port: int,
    env_file: Path | None,
    platform_name: str,
    cache_dir: Path,
) -> None:
    console.print(f"Starting container on http://127.0.0.1:{host_port} (platform {platform_name})")

    cmd = [
        "docker",
        "run",
        "-d",
        "--name",
        container,
        "--restart",
        "unless-stopped",
        "--platform",
        platform_name,
        "-p",
        f"{host_port}:43043",
        "--add-host=host.docker.internal:host-gateway",
        "-e",
        "CONFLUENCE_MCP_TRANSPORT=http",
        "-e",
        "CONFLUENCE_MCP_HOST=0.0.0.0",
        "-e",
        "CONFLUENCE_MCP_PORT=43043",
        "-e",
        "MCP_PORT=43043",
    ]

    cache_dir.mkdir(parents=True, exist_ok=True)
    cmd.extend(
        [
            "-v",
            f"{str(cache_dir)}:/app/.cache/confluence_mcp",
        ]
    )

    if env_file:
        cmd.extend(["--env-file", str(env_file.resolve())])
    else:
        console.print("[yellow]Warning: no env-file provided; container will rely on baked settings.[/yellow]")

    cmd.append(image)
    run_command(cmd)


def show_summary(
    *,
    image: str,
    container: str,
    port: int,
    env_file: Path | None,
    platform_name: str,
    cache_dir: Path,
) -> None:
    table = Table(title="Deployment summary")
    table.add_column("Property", style="cyan")
    table.add_column("Value", style="magenta")
    table.add_row("Image", image)
    table.add_row("Container", container)
    table.add_row("Host port", str(port))
    table.add_row("Platform", f"{platform_name} (host: {platform.machine()})")
    table.add_row("Env file", str(env_file.resolve()) if env_file else "(not provided)")
    table.add_row("Server URL", f"http://127.0.0.1:{port}/mcp")
    table.add_row("Cache dir", str(cache_dir))
    console.print(table)
    console.print(f"View logs: [cyan]docker logs -f {container}[/cyan]")
    console.print(f"Stop container: [cyan]docker stop {container} && docker rm {container}[/cyan]")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Deploy the Confluence MCP server in Docker")
    parser.add_argument("--dockerfile", default="Dockerfile", help="Dockerfile to build (default: Dockerfile)")
    parser.add_argument("--image", default=DEFAULT_IMAGE, help="Image tag to build/use")
    parser.add_argument("--container", default=DEFAULT_CONTAINER, help="Container name to run")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Host port to expose (default: 43043)")
    parser.add_argument("--env-file", default=".env", help="Environment file with Confluence secrets")
    parser.add_argument("--platform", help="Override Docker platform (auto-detected if omitted)")
    parser.add_argument("--skip-build", action="store_true", help="Use existing image instead of building")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    platform_name = args.platform or detect_platform()

    env_file_path: Path | None
    env_candidate = Path(args.env_file)
    if env_candidate.exists():
        env_file_path = env_candidate
    else:
        console.print(f"[yellow]Warning: env file not found at {env_candidate}; continuing without it.[/yellow]")
        env_file_path = None

    if not args.skip_build:
        build_image(args.dockerfile, args.image, platform_name)
    else:
        console.print("Skipping image build (per flag)")

    cache_dir = (Path.cwd() / ".cache" / "confluence_mcp").resolve()
    stop_container(args.container)
    run_container(
        container=args.container,
        image=args.image,
        host_port=args.port,
        env_file=env_file_path,
        platform_name=platform_name,
        cache_dir=cache_dir,
    )
    show_summary(
        image=args.image,
        container=args.container,
        port=args.port,
        env_file=env_file_path,
        platform_name=platform_name,
        cache_dir=cache_dir,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
