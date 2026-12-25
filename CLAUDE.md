# Arc

## Rules

- Always read `docs/arcrequirements.md` before starting a task.
- Match the look of `docs/design/arc.html` and the screenshots in `docs/design/`. If they are missing, say so instead of guessing the design.
- Rebuild the design with Flask + Jinja templates and plain CSS/JS. Never copy its canvas code (`x-dc`, `sc-for`, `DCLogic`).
- Stack: Flask + PostgreSQL (via SQLAlchemy).
- Secrets live only in `.env` (`DATABASE_URL`, `SECRET_KEY`). Never commit `.env`.
- Every query filters by the logged-in user.
- One feature per task.
- Explain changes simply.
- Commit under my name not claude
