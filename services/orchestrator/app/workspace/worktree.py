"""Git worktree management for multi-agent isolation."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.config import settings


@dataclass
class WorktreeInfo:
    role: str
    task_id: str
    path: Path
    branch: str


class WorktreeManager:
    def __init__(self, workspace: str | None = None, worktrees_root: str | None = None) -> None:
        self.workspace = Path(workspace or settings.hiveade_workspace)
        self.worktrees_root = Path(worktrees_root or settings.worktrees_dir)
        self.worktrees_root.mkdir(parents=True, exist_ok=True)
        self._ensure_git()

    def _ensure_git(self) -> None:
        if (self.workspace / ".git").exists():
            return
        self.workspace.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "init"],
            cwd=str(self.workspace),
            capture_output=True,
            check=False,
        )

    def _branch_name(self, role: str, task_id: str) -> str:
        safe_task = task_id.replace("/", "-").replace(" ", "-")
        return f"hive/{role}/{safe_task}"

    def create(self, role: str, task_id: str) -> WorktreeInfo:
        branch = self._branch_name(role, task_id)
        dest = self.worktrees_root / f"hive-{role}-{task_id}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            return WorktreeInfo(role=role, task_id=task_id, path=dest, branch=branch)
        cmd_add = [
            "git",
            "-C",
            str(self.workspace),
            "worktree",
            "add",
            str(dest),
            "-b",
            branch,
        ]
        proc = subprocess.run(cmd_add, capture_output=True, text=True)
        if proc.returncode != 0:
            cmd_existing = [
                "git",
                "-C",
                str(self.workspace),
                "worktree",
                "add",
                str(dest),
                branch,
            ]
            subprocess.run(cmd_existing, capture_output=True, text=True, check=False)
        return WorktreeInfo(role=role, task_id=task_id, path=dest, branch=branch)

    def remove(self, path: Path) -> bool:
        if not path.exists():
            return False
        subprocess.run(
            ["git", "-C", str(self.workspace), "worktree", "remove", "--force", str(path)],
            capture_output=True,
            check=False,
        )
        return True

    def merge_to_main(self, worktree_path: Path, target_branch: str = "main") -> tuple[bool, str]:
        branch_proc = subprocess.run(
            ["git", "-C", str(worktree_path), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
        )
        source_branch = branch_proc.stdout.strip() or "HEAD"
        merge_proc = subprocess.run(
            [
                "git",
                "-C",
                str(self.workspace),
                "merge",
                "--no-edit",
                source_branch,
            ],
            capture_output=True,
            text=True,
        )
        if merge_proc.returncode != 0:
            return False, merge_proc.stderr or merge_proc.stdout or "merge failed"
        return True, f"merged {source_branch} into workspace"


worktree_manager = WorktreeManager()
