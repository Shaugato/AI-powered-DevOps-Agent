from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Iterable

from app.config import Settings
from app.domain.models import RepoContext, RepoInput
from app.domain.repo_inspector import FRAMEWORK_HINTS, inspect_repo
from app.runtime.openai_runtime import OpenAIRuntimeError, request_json_schema


def _candidate_files(base_path: Path) -> list[Path]:
    patterns = [
        "README.md",
        "README.txt",
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "pyproject.toml",
        "requirements.txt",
        "Dockerfile",
        "docker-compose.yml",
        "docker-compose.yaml",
        "tsconfig.json",
        "vite.config.*",
        "next.config.*",
        "nest-cli.json",
        ".github/workflows/*.yml",
        ".github/workflows/*.yaml",
        "src/main.*",
        "src/index.*",
        "src/app.*",
        "src/server.*",
        "src/routes/*.*",
        "src/pages/*.*",
        "src/components/*.*",
        "app.*",
        "main.*",
        "server.*",
        "api/*.*",
        "pages/*.*",
        "manage.py",
    ]
    found: list[Path] = []
    for pattern in patterns:
        for item in base_path.glob(pattern):
            if item.is_file() and item not in found:
                found.append(item)
    if not found:
        for item in base_path.rglob("*"):
            if item.is_file() and item.suffix.lower() in {".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".yml", ".yaml", ".md", ".toml"}:
                found.append(item)
            if len(found) >= 32:
                break
    return found[:32]


def _read_file_excerpt(path: Path, base_path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8-sig", errors="ignore")
    return {
        "path": str(path.relative_to(base_path)).replace("\\", "/"),
        "content": text[:3500],
    }


def _top_directories(base_path: Path) -> list[str]:
    directories: list[str] = []
    for item in sorted(base_path.iterdir(), key=lambda value: value.name.lower()):
        if item.is_dir() and not item.name.startswith("."):
            directories.append(item.name)
    return directories[:12]


def _manifest_signals(base_path: Path) -> tuple[list[str], list[str], list[str], list[str]]:
    dependencies: list[str] = []
    frameworks: list[str] = []
    entrypoints: list[str] = []
    notes: list[str] = []

    package_json = base_path / "package.json"
    if package_json.exists():
        payload = json.loads(package_json.read_text(encoding="utf-8-sig", errors="ignore"))
        dependency_keys = list((payload.get("dependencies") or {}).keys()) + list((payload.get("devDependencies") or {}).keys())
        for dependency in dependency_keys:
            normalized = dependency.strip()
            if normalized and normalized not in dependencies:
                dependencies.append(normalized)

    pyproject = base_path / "pyproject.toml"
    if pyproject.exists():
        import tomllib

        payload = tomllib.loads(pyproject.read_text(encoding="utf-8-sig", errors="ignore"))
        for dependency in payload.get("project", {}).get("dependencies", []):
            token = str(dependency).split(" ")[0].split(">=")[0].split("==")[0].strip()
            if token and token not in dependencies:
                dependencies.append(token)

    requirements = base_path / "requirements.txt"
    if requirements.exists():
        for raw_line in requirements.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            token = line.split("==")[0].split(">=")[0].split("~=")[0].split("[")[0].strip()
            if token and token not in dependencies:
                dependencies.append(token)

    for dependency in dependencies:
        key = dependency.lower()
        for hint, label in FRAMEWORK_HINTS.items():
            if key == hint or hint in key:
                if label not in frameworks:
                    frameworks.append(label)

    for path in _candidate_files(base_path):
        rel = str(path.relative_to(base_path)).replace("\\", "/")
        if rel not in entrypoints and any(part in rel.lower() for part in ["main", "server", "app", "index", "manage.py"]):
            entrypoints.append(rel)

    if frameworks:
        notes.append("Frameworks detected from manifests: " + ", ".join(frameworks[:6]) + ".")
    if dependencies:
        notes.append("Key dependencies detected: " + ", ".join(dependencies[:10]) + ".")
    if entrypoints:
        notes.append("Entrypoints and key files: " + ", ".join(entrypoints[:8]) + ".")
    return frameworks[:12], dependencies[:40], entrypoints[:12], notes


def _with_sampled_files(context: RepoContext, sampled_files: Iterable[str], analysis_summary: str | None = None) -> RepoContext:
    context.sampled_files = list(sampled_files)
    if analysis_summary:
        context.analysis_summary = analysis_summary
        if analysis_summary not in context.notes:
            context.notes.append(analysis_summary)
    return context


def _clone_repo(repo_input: RepoInput) -> tuple[Path | None, tempfile.TemporaryDirectory[str] | None, str | None]:
    if not repo_input.repo_url:
        return None, None, None
    git_binary = shutil.which("git")
    if not git_binary:
        return None, None, "Git is not installed on the platform host. Install Git to enable deep GitHub repository analysis."
    workspace = tempfile.TemporaryDirectory(prefix="autocloud-repo-")
    clone_path = Path(workspace.name) / "repo"
    try:
        args = [git_binary, "clone", "--depth", "1"]
        if repo_input.branch:
            args.extend(["--branch", repo_input.branch])
        args.extend([repo_input.repo_url, str(clone_path)])
        completed = subprocess.run(args, check=True, capture_output=True, text=True)
        target_path = clone_path / repo_input.sub_path if repo_input.sub_path else clone_path
        if not target_path.exists():
            raise FileNotFoundError(f"Missing path inside repo: {target_path}")
        return target_path, workspace, None
    except subprocess.CalledProcessError as exc:
        workspace.cleanup()
        stderr = (exc.stderr or exc.stdout or str(exc)).strip()
        if "repository not found" in stderr.lower() or "could not read username" in stderr.lower() or "authentication failed" in stderr.lower():
            return None, None, f"Remote clone failed because the repository could not be accessed. If this repo is private, grant access or use a local project path. Details: {stderr}"
        return None, None, f"Remote clone failed: {stderr}"
    except Exception as exc:
        workspace.cleanup()
        return None, None, str(exc)


def _local_summary(context: RepoContext, sampled_count: int, top_directories: list[str]) -> str:
    parts: list[str] = []
    if context.frameworks:
        parts.append("Frameworks: " + ", ".join(context.frameworks[:5]))
    if context.dependencies:
        parts.append("Key libraries: " + ", ".join(context.dependencies[:8]))
    if context.entrypoints:
        parts.append("Entrypoints: " + ", ".join(context.entrypoints[:5]))
    if top_directories:
        parts.append("Top folders: " + ", ".join(top_directories[:6]))
    parts.append(f"Inspected {sampled_count} project files in deep analysis mode.")
    return " | ".join(parts)


async def enrich_repo_context(repo_input: RepoInput, settings: Settings, allow_remote_clone: bool = False) -> RepoContext:
    context = inspect_repo(repo_input, allow_remote_clone=allow_remote_clone)
    target_path: Path | None = None
    cleanup: tempfile.TemporaryDirectory[str] | None = None

    if repo_input.local_path:
        target_path = Path(repo_input.local_path)
    elif repo_input.repo_url and allow_remote_clone:
        target_path, cleanup, clone_error = _clone_repo(repo_input)
        if clone_error:
            context.notes.append(f"Deep remote analysis could not clone the repo: {clone_error}")

    try:
        if not target_path or not target_path.exists():
            return context

        candidate_files = _candidate_files(target_path)
        sampled = [_read_file_excerpt(path, target_path) for path in candidate_files]
        frameworks, dependencies, entrypoints, manifest_notes = _manifest_signals(target_path)
        top_directories = _top_directories(target_path)
        context.frameworks = list(dict.fromkeys([*context.frameworks, *frameworks]))[:12]
        context.dependencies = list(dict.fromkeys([*context.dependencies, *dependencies]))[:40]
        context.entrypoints = list(dict.fromkeys([*context.entrypoints, *entrypoints]))[:12]
        context.analysis_depth = "deep-local" if repo_input.local_path else "deep-remote"
        for note in manifest_notes:
            if note not in context.notes:
                context.notes.append(note)
        context = _with_sampled_files(context, [item["path"] for item in sampled])
        structure_summary = {
            "root": str(target_path),
            "top_directories": top_directories,
            "sampled_files": [item["path"] for item in sampled],
            "sampled_count": len(sampled),
            "frameworks": context.frameworks,
            "dependencies": context.dependencies[:20],
            "entrypoints": context.entrypoints,
        }

        if not settings.openai_api_key or settings.ai_provider != "openai":
            summary = _local_summary(context, len(sampled), top_directories)
            context.analysis_summary = summary
            if summary not in context.notes:
                context.notes.append(summary)
            return context

        schema = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "summary": {"type": "string"},
                "runtime_family": {"type": "string"},
                "packaging_strategy": {"type": "string"},
                "frameworks": {"type": "array", "items": {"type": "string"}},
                "dependencies": {"type": "array", "items": {"type": "string"}},
                "entrypoints": {"type": "array", "items": {"type": "string"}},
                "notes": {"type": "array", "items": {"type": "string"}},
                "analysis_depth": {"type": "string"},
            },
            "required": ["summary", "runtime_family", "packaging_strategy", "frameworks", "dependencies", "entrypoints", "notes", "analysis_depth"],
        }
        response = await request_json_schema(
            settings,
            system_prompt=(
                "You are a senior deployment-focused repo analyst. Review the sampled project files, manifests, and structure. "
                "Explain what the application is, which frameworks and major libraries it uses, how it is packaged, which entrypoints matter, and what deployment hints matter for AWS planning. "
                "Return concrete framework and dependency names only when they are grounded in the provided files."
            ),
            user_payload={
                "repository": context.repository,
                "branch": context.branch,
                "existing_runtime_family": context.runtime_family,
                "existing_packaging_strategy": context.packaging_strategy,
                "structure": structure_summary,
                "files": sampled,
            },
            schema_name="repo_analysis",
            schema=schema,
            preferred_model=settings.openai_model,
        )
        payload = response.payload
        context.runtime_family = payload.get("runtime_family", context.runtime_family) or context.runtime_family
        context.packaging_strategy = payload.get("packaging_strategy", context.packaging_strategy) or context.packaging_strategy
        context.analysis_summary = payload.get("summary")
        context.frameworks = list(dict.fromkeys([*context.frameworks, *payload.get("frameworks", [])]))[:12]
        context.dependencies = list(dict.fromkeys([*context.dependencies, *payload.get("dependencies", [])]))[:40]
        context.entrypoints = list(dict.fromkeys([*context.entrypoints, *payload.get("entrypoints", [])]))[:12]
        context.analysis_depth = payload.get("analysis_depth", context.analysis_depth) or context.analysis_depth
        context.notes.extend(item for item in payload.get("notes", []) if item not in context.notes)
        context.notes.append(f"Repo analysis model: {response.model}.")
        return context
    except OpenAIRuntimeError as exc:
        context.notes.append(f"Repo analysis used local structural inspection because the model call did not complete: {exc}")
        context.analysis_summary = context.analysis_summary or _local_summary(context, len(context.sampled_files), _top_directories(target_path))
        return context
    finally:
        if cleanup is not None:
            cleanup.cleanup()
