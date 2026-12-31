import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTAINMENT = ROOT / "deploy" / "containment"
COMMON = CONTAINMENT / "common.sh"


def bash(script: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", f'set -euo pipefail\nsource "{COMMON}"\n{script}'],
        capture_output=True, text=True, env=env,
    )


def test_containment_scripts_parse():
    scripts = sorted(CONTAINMENT.glob("*.sh"))
    assert scripts
    for script in scripts:
        subprocess.run(["bash", "-n", str(script)], check=True)


def test_video_id_accepts_only_pipeline_ids():
    for vid in ("kCc8FmEb1nY", "up-0123456789ab", "a_b-c_D1234"):
        assert bash(f'valid_video_id "{vid}"').returncode == 0, vid
    for vid in ("", "short", "kCc8FmEb1nY/../..", "up-0123456789AB", "../../etc/passwd"):
        assert bash(f'valid_video_id "{vid}"').returncode != 0, vid


def test_video_id_guard_stops_before_docker(monkeypatch):
    result = bash('require_video_id "../../etc"; echo reached')
    assert result.returncode == 2
    assert "reached" not in result.stdout


def test_limit_guard():
    assert bash('require_limit 12').returncode == 0
    for limit in ("0", "-1", "12; rm -rf /", "x"):
        assert bash(f'require_limit "{limit}"').returncode == 2, limit


def _fake_docker(tmp_path: Path, value: str, env: dict[str, str]) -> dict[str, str]:
    binary = tmp_path / "docker"
    binary.write_text(f'#!/bin/sh\nprintf "%s\\n" "{value}"\n')
    binary.chmod(0o755)
    return {**env, "PATH": f"{tmp_path}:{env['PATH']}"}


def test_internal_network_guard_fails_closed(tmp_path):
    base = {k: v for k, v in os.environ.items() if k != "PATH"}
    base["PATH"] = os.environ["PATH"]

    ok = bash('require_internal_network kedu-internal',
              env=_fake_docker(tmp_path, "true", base))
    assert ok.returncode == 0, ok.stderr

    for value in ("false", ""):
        refused = bash('require_internal_network kedu-internal',
                       env=_fake_docker(tmp_path, value, base))
        assert refused.returncode == 2
        assert "not internal" in refused.stderr


def test_squid_allowlist_is_exact_and_deny_by_default():
    conf = (CONTAINMENT / "squid.conf").read_text()
    for acl, host in (("openrouter", "openrouter.ai"), ("opencode", "opencode.ai"),
                      ("bf16", "api.bf16.ai")):
        assert f"acl {acl} dstdomain {host}" in conf
        assert f".{host}" not in conf
        assert conf.index(f"http_access allow CONNECT {acl} SSL_ports") < \
            conf.index("http_access deny all")
    assert "ssl_bump" not in conf
    assert "/dev/stdout" not in conf
    assert "access_log /var/log/squid/access.log ocsf" in conf


def test_contained_reasoner_accepts_opencode_go_key_and_endpoint():
    for name in ("analyze-contained.sh", "contain-analyze-cloud.sh"):
        script = (CONTAINMENT / name).read_text()
        assert "OPENCODE_API_KEY_SHARED" in script
        assert "OPENCODE_API_KEY=" in script
        assert "OPENCODE_FALLBACK_MODELS" in script
        assert "BF16_API_KEY=" in script
        assert "BF16_MODEL=" in script
    reasoner = (CONTAINMENT / "analyze-contained.sh").read_text()
    assert 'docker network connect "$NET_EXT" "$GW"' in reasoner


def test_reasoner_drops_privileges_and_never_skips_tls_checks():
    script = (CONTAINMENT / "analyze-contained.sh").read_text()
    assert "--cap-drop ALL" in script
    assert "--security-opt no-new-privileges" in script
    assert '--user "$(id -u):$(id -g)"' in script
    for path in CONTAINMENT.glob("*.sh"):
        assert "--no-check-certificates" not in path.read_text()


def test_reasoner_image_ships_every_local_import():
    dockerfile = (CONTAINMENT / "Dockerfile.analyze").read_text()
    assert "COPY analyze.py siwc.py" in dockerfile
    assert "agent/bf16.py" in dockerfile
    assert "agent/staged_pipeline.py" in dockerfile
    assert "agent/decisions.py" in dockerfile
    assert "import siwc" in (ROOT / "analyze.py").read_text()
    install = re.search(r"^RUN pip install.*$", dockerfile, re.MULTILINE)
    assert install is not None
    for dep in ("numpy", "matplotlib"):
        assert dep in install.group(0)


def test_default_demo_video_id_is_valid():
    script = (CONTAINMENT / "contain-analyze-cloud.sh").read_text()
    match = re.search(r'VID="\$\{1:-([^}]*)\}"', script)
    assert match
    vid = match.group(1)
    assert len(vid) == 11
    assert bash(f'valid_video_id "{vid}"').returncode == 0
    assert f'[ "$VID" = "{vid}" ]' in script


def test_gateway_health_and_file_logging():
    common = (CONTAINMENT / "common.sh").read_text()
    cloud = (CONTAINMENT / "contain-analyze-cloud.sh").read_text()
    reasoner = (CONTAINMENT / "analyze-contained.sh").read_text()
    assert "wait_gateway_running()" in common
    assert "build_image()" in common
    assert "record_image_build" in common
    assert "record-ops-event.sh" in common
    assert 'build_image "$SB"' in reasoner
    assert 'build_image "$GW_IMG"' in cloud
    for script in (cloud, reasoner):
        assert 'wait_gateway_running "$GW"' in script
        assert 'docker image inspect "$GW_IMG"' not in script
        assert "Dockerfile.egress" in script
    assert "/var/log/squid/access.log" in cloud
    assert 'docker logs "$GW"' not in cloud
    assert "{{.State.Status}} {{.Image}}" in reasoner


def test_gateway_health_check_fails_with_container_logs(tmp_path):
    base = {k: v for k, v in os.environ.items() if k != "PATH"}
    base["PATH"] = os.environ["PATH"]
    binary = tmp_path / "docker"
    binary.write_text(
        '#!/bin/sh\n'
        'case "$1" in\n'
        '  inspect) printf "%s\\n" "${FAKE_STATUS:-exited}" ;;\n'
        '  logs) printf "FATAL: bad squid config\\n" ;;\n'
        'esac\n'
    )
    binary.chmod(0o755)
    env = {**base, "PATH": f"{tmp_path}:{base['PATH']}", "FAKE_STATUS": "exited"}

    refused = bash('wait_gateway_running kedu-gw', env=env)
    assert refused.returncode != 0
    assert "not running" in refused.stderr
    assert "FATAL: bad squid config" in refused.stderr

    env["FAKE_STATUS"] = "running"
    ok = bash('wait_gateway_running kedu-gw', env=env)
    assert ok.returncode == 0, ok.stderr


def test_build_context_never_includes_env_secrets():
    ignored = (ROOT / ".dockerignore").read_text().splitlines()
    assert ".env" in ignored
    assert ".env.*" in ignored
