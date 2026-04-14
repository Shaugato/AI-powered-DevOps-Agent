from pathlib import Path
import unittest
from unittest.mock import patch

from app.domain.models import RepoInput
from app.domain.repo_inspector import inspect_repo


FIXTURES = Path(__file__).parent / "fixtures"


class RepoInspectorTests(unittest.TestCase):
    def test_inspects_node_repo(self) -> None:
        context = inspect_repo(RepoInput(local_path=str(FIXTURES / "node-sample")))
        self.assertEqual(context.runtime_family, "node")
        self.assertEqual(context.packaging_strategy, "docker")
        self.assertIn("package.json", context.manifests)
        self.assertEqual(context.analysis_depth, "manifest")
        self.assertIn("Detected Node project", " ".join(context.notes))
        self.assertTrue(context.notes)

    def test_inspects_python_repo(self) -> None:
        context = inspect_repo(RepoInput(local_path=str(FIXTURES / "python-sample")))
        self.assertEqual(context.runtime_family, "python")
        self.assertEqual(context.ci_provider, "github-actions")
        self.assertIn("requirements.txt", context.manifests)


    def test_remote_repo_reports_missing_git_clearly(self) -> None:
        with patch("app.domain.repo_inspector.shutil.which", return_value=None):
            context = inspect_repo(RepoInput(repo_url="https://github.com/example/project", branch="main"), allow_remote_clone=True)
        self.assertEqual(context.packaging_strategy, "metadata-only")
        self.assertTrue(any("Install Git" in note for note in context.notes))
if __name__ == "__main__":
    unittest.main()


