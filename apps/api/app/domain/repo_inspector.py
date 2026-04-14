from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path
from urllib.parse import urlparse

from .models import RepoContext, RepoInput


FRAMEWORK_HINTS = {
    "react": "React",
    "next": "Next.js",
    "nextjs": "Next.js",
    "vite": "Vite",
    "express": "Express",
    "fastify": "Fastify",
    "nestjs": "NestJS",
    "@nestjs/core": "NestJS",
    "koa": "Koa",
    "vue": "Vue",
    "nuxt": "Nuxt",
    "svelte": "Svelte",
    "sveltekit": "SvelteKit",
    "angular": "Angular",
    "@angular/core": "Angular",
    "prisma": "Prisma",
    "typeorm": "TypeORM",
    "sequelize": "Sequelize",
    "django": "Django",
    "fastapi": "FastAPI",
    "flask": "Flask",
    "starlette": "Starlette",
    "sqlalchemy": "SQLAlchemy",
    "celery": "Celery",
    "redis": "Redis",
    "websockets": "WebSockets",
    "socket.io": "Socket.IO",
}


def _normalize_dependency(name: str) -> str:
    return name.strip().lower()


def _extract_frameworks(dependencies: list[str]) -> list[str]:
    frameworks: list[str] = []
    for dependency in dependencies:
        key = _normalize_dependency(dependency)
        for hint, framework in FRAMEWORK_HINTS.items():
            if key == hint or hint in key:
                if framework not in frameworks:
                    frameworks.append(framework)
    return frameworks[:12]


def _discover_entrypoints(base_path: Path) -> list[str]:
    patterns = [
        "src/main.*",
        "src/index.*",
        "src/app.*",
        "src/server.*",
        "app.*",
        "main.*",
        "server.*",
        "api/index.*",
        "pages/index.*",
        "manage.py",
    ]
    entrypoints: list[str] = []
    for pattern in patterns:
        for item in base_path.glob(pattern):
            if item.is_file():
                relative = str(item.relative_to(base_path)).replace("\\", "/")
                if relative not in entrypoints:
                    entrypoints.append(relative)
    return entrypoints[:12]


def _requirements_dependencies(path: Path) -> list[str]:
    deps: list[str] = []
    for raw_line in path.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        token = line.split("==")[0].split(">=")[0].split("~=")[0].split("[")[0].strip()
        if token and token not in deps:
            deps.append(token)
    return deps


def _parse_manifest_tree(base_path: Path) -> RepoContext:
    manifests: dict[str, str] = {}
    runtime_family = "unknown"
    packaging_strategy = "source"
    ci_provider = None
    notes: list[str] = []
    dependencies: list[str] = []

    package_json = base_path / "package.json"
    pyproject = base_path / "pyproject.toml"
    requirements = base_path / "requirements.txt"
    dockerfile = base_path / "Dockerfile"
    github_ci = base_path / ".github" / "workflows"

    if package_json.exists():
        manifests["package.json"] = package_json.name
        payload = json.loads(package_json.read_text(encoding="utf-8-sig"))
        runtime_family = "node"
        package_name = payload.get("name", "unknown")
        notes.append(f"Detected Node project: {package_name}.")
        dependency_keys = list((payload.get("dependencies") or {}).keys()) + list((payload.get("devDependencies") or {}).keys())
        for dependency in dependency_keys:
            normalized = dependency.strip()
            if normalized and normalized not in dependencies:
                dependencies.append(normalized)

    if pyproject.exists():
        manifests["pyproject.toml"] = pyproject.name
        payload = tomllib.loads(pyproject.read_text(encoding="utf-8-sig"))
        runtime_family = "python"
        project = payload.get("project", {})
        notes.append(f"Detected Python project: {project.get('name', 'unknown')}.")
        for dependency in project.get("dependencies", []):
            token = str(dependency).split(" ")[0].split(">=")[0].split("==")[0].strip()
            if token and token not in dependencies:
                dependencies.append(token)
        optional_dependencies = project.get("optional-dependencies", {})
        for dependency_group in optional_dependencies.values():
            for dependency in dependency_group:
                token = str(dependency).split(" ")[0].split(">=")[0].split("==")[0].strip()
                if token and token not in dependencies:
                    dependencies.append(token)

    if requirements.exists():
        manifests["requirements.txt"] = requirements.name
        runtime_family = "python"
        notes.append("Detected Python dependency lock file.")
        for dependency in _requirements_dependencies(requirements):
            if dependency not in dependencies:
                dependencies.append(dependency)

    if dockerfile.exists():
        manifests["Dockerfile"] = dockerfile.name
        packaging_strategy = "docker"
        notes.append("Docker packaging detected.")

    if github_ci.exists():
        workflows = list(github_ci.glob("*.yml")) + list(github_ci.glob("*.yaml"))
        if workflows:
            manifests["ci"] = workflows[0].name
            ci_provider = "github-actions"
            notes.append("GitHub Actions workflow detected.")

    frameworks = _extract_frameworks(dependencies)
    if frameworks:
        notes.append("Frameworks detected: " + ", ".join(frameworks[:5]) + ".")
    entrypoints = _discover_entrypoints(base_path)
    if entrypoints:
        notes.append("Entrypoints detected: " + ", ".join(entrypoints[:4]) + ".")

    return RepoContext(
        repository=str(base_path),
        branch="local",
        runtime_family=runtime_family,
        packaging_strategy=packaging_strategy,
        manifests=manifests,
        ci_provider=ci_provider,
        notes=notes or ["No recognized manifests found."],
        frameworks=frameworks,
        dependencies=dependencies[:30],
        entrypoints=entrypoints,
        analysis_depth="manifest",
    )


def _clone_remote_repo(repo_url: str, branch: str, sub_path: str) -> RepoContext:
    git_binary = shutil.which("git")
    if not git_binary:
        raise FileNotFoundError("Git is not installed on the platform host. Install Git to enable deep GitHub repository analysis.")
    parsed = urlparse(repo_url)
    repo_name = Path(parsed.path).stem or repo_url
    with tempfile.TemporaryDirectory(prefix="autocloud-repo-") as temp_dir:
        clone_path = Path(temp_dir) / repo_name
        subprocess.run(
            [git_binary, "clone", "--depth", "1", "--branch", branch, repo_url, str(clone_path)],
            check=True,
            capture_output=True,
            text=True,
        )
        target = clone_path / sub_path if sub_path else clone_path
        context = _parse_manifest_tree(target)
        context.repository = repo_url
        context.branch = branch
        context.analysis_depth = "cloned-manifest"
        return context


def inspect_repo(repo_input: RepoInput, allow_remote_clone: bool = False) -> RepoContext:
    if repo_input.local_path:
        return _parse_manifest_tree(Path(repo_input.local_path))

    if repo_input.repo_url and allow_remote_clone:
        try:
            return _clone_remote_repo(repo_input.repo_url, repo_input.branch, repo_input.sub_path)
        except (subprocess.CalledProcessError, FileNotFoundError) as exc:
            return RepoContext(
                repository=repo_input.repo_url,
                branch=repo_input.branch,
                runtime_family="unknown",
                packaging_strategy="metadata-only",
                manifests={},
                notes=[f"Remote clone failed: {exc}"],
                analysis_depth="metadata-only",
            )

    repository = repo_input.repo_url or "unspecified"
    parsed = urlparse(repository)
    notes = ["Remote repository metadata captured without clone."]
    if parsed.netloc:
        notes.append(f"Repository host: {parsed.netloc}.")
    return RepoContext(
        repository=repository,
        branch=repo_input.branch,
        runtime_family="unknown",
        packaging_strategy="metadata-only",
        manifests={},
        notes=notes,
        analysis_depth="metadata-only",
    )
