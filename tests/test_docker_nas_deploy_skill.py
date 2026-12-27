"""Static and opt-in integration checks for the reusable Docker NAS skill."""
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "docker-nas-deploy"


def test_skill_documents_project_names_and_port_guard():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert "docker-nas-deploy" in text
    assert "Never hard-code `myproject`" in text
    assert "PORT" in text and "conflict" in text.lower()
    assert (SKILL / "scripts" / "deploy-nas.sh").is_file()
    assert (SKILL / "scripts" / "check-port.sh").is_file()
    assert (ROOT / "Dockerfile").is_file()
    assert (ROOT / "docker-compose.yml").is_file()
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "COMPOSE_PROJECT_NAME" in compose and "CONTAINER_NAME" in compose
    assert "myproject" not in compose


def test_deployment_scripts_are_executable_and_syntax_valid():
    for path in (ROOT / "scripts" / "deploy_nas.sh",
                 SKILL / "scripts" / "deploy-nas.sh",
                 SKILL / "scripts" / "check-port.sh",
                 SKILL / "scripts" / "validate-deploy.sh"):
        assert path.is_file()
        assert path.stat().st_mode & 0o111
    if shutil.which("bash"):
        subprocess.run(["bash", "-n", str(SKILL / "scripts" / "deploy-nas.sh")],
                       check=True)
        subprocess.run(["bash", "-n", str(SKILL / "scripts" / "check-port.sh")],
                       check=True)
        subprocess.run(["bash", "-n", str(SKILL / "scripts" / "validate-deploy.sh")],
                       check=True)


def test_port_checker_rejects_bad_port():
    if not shutil.which("bash"):
        return
    result = subprocess.run(["bash", str(SKILL / "scripts" / "check-port.sh"),
                             "example.invalid", "99999"], capture_output=True,
                            text=True)
    assert result.returncode == 2
