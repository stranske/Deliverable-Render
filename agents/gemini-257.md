# Issue #257 summary (gemini)

Verified the #256 adversarial findings against `main` and fixed them: the upstream-patch test is now `@pytest.mark.slow`, its GitHub API/raw/clone fetches use auth and retries and skip cleanly on network or rate-limit errors, and tracked `coverage.json` / `pytest-junit.xml` are removed and git-ignored. Regression tests cover each fix.
