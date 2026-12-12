# GitHub Publishing Notes

The initial project commit is already pushed to `origin/main`. This guide covers checks to run before publishing later changes.

## Repository notes

- Review the repository's visibility on GitHub. The intended starting choice was private; change it only if you want the source public.
- This project currently has no `LICENSE` file. If you want others to reuse or modify a public copy, choose and add a license before publishing. Without a license, default copyright applies.
- The root `.env` is ignored by Git. Keep real passwords and access tokens in local environment settings; `.env.example` contains local placeholders only.
- Generated model weights and evaluation output under `ml/artifacts/` are ignored. The repository contains training/evaluation code and documentation, not those generated files.
- The `origin` remote is configured. There is no hosting or cloud deployment in this route.

## Validate and publish later changes

Before committing later changes, run the checks from the project root in your activated `.venv`, then build the frontend:

```powershell
python -m ruff check .
python -m ruff format --check .
python -m pytest
Push-Location frontend
npm run build
Pop-Location
```

Stage and review changes in PowerShell before committing and pushing:

```powershell
git add -A
git status --short
git diff --cached --check
git diff --cached --stat
git commit -m "chore: describe your change"
git push
```

Keep `.env` and generated model artifacts out of uploads. The repository does not yet include a license; without one, default copyright applies.
