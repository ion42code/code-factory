# Agent Rule-to-Check Map

| Rule Area | Automated Check | Location |
|---|---|---|
| Control-plane doc caps | `check-rulebook` | `code-factory` (`hygiene.yml`) |
| Workflow security | `check-workflow-security` | `code-factory` (`hygiene.yml`) |
| Module isolation | `gates/imports.py` | `gates/imports.py` |
| Domain AST lint | `gates/lint.py` | `gates/lint.py` |
| Route / CLI map sync | `gates/feature_map.py` | `gates/feature_map.py` |
| Offline & PID isolation | `conftest.py` | `conftest.py` |
| Bugfix regression test | `check-fix-has-test` | `code-factory` (`hygiene.yml`) |
| PR issue link, size, scope | `check-pr-hygiene` | `code-factory` (`hygiene.yml`) |
| Secret scanning | `gitleaks` | `.gitleaks.toml` / `hygiene.yml` |
| Judging overlay | `judging-overlay` | `code-factory` (`ci.yml`) |
