# GitHub Publishing Notes

The project is prepared for a GitHub-only release; it is not published yet.

## Before creating a remote repository

- Choose **private** or **public** visibility. Private is the safer default until you decide otherwise.
- This project currently has no `LICENSE` file. If you want others to reuse or modify a public copy, choose and add a license before publishing. Without a license, default copyright applies.
- The root `.env` is ignored by Git. Keep real passwords and access tokens in local environment settings; `.env.example` contains local placeholders only.
- Generated model weights and evaluation output under `ml/artifacts/` are ignored. The repository contains training/evaluation code and documentation, not those generated files.
- The repository has no configured Git remote. There is no hosting or cloud deployment in this route.

## Publish after choosing visibility

The `.git` metadata is read-only in this editing session, so the initial local commit could not be created here. Before committing, run the checks from the project root in your activated `.venv`, then build the frontend:

```powershell
python -m ruff check .
python -m ruff format --check .
python -m pytest
Push-Location frontend
npm run build
Pop-Location
```

After choosing visibility, stage and review the files in PowerShell before committing:

```powershell
git add -A
git status --short
git diff --cached --check
git diff --cached --stat
git commit -m "chore: prepare SettleSense project"
```

Then create an empty repository on GitHub with the chosen visibility. Do not ask GitHub to create a README, `.gitignore`, or license because those files already exist locally. Add its URL and push:

```powershell
git remote add origin https://github.com/<your-account>/<repository-name>.git
git push -u origin main
```

Use the SSH URL instead if SSH authentication is already configured. Verify the GitHub repository's visibility and review its file list after the push. Keep `.env` and generated model artifacts out of the upload.
