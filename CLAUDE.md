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

## Writing docs (README, docs/, comments)
- Keep it as simple as possible. Plain English, short sentences, no jargon.
- README only has: what it is (1–2 lines), a screenshot, how to run it, and the stack. Nothing else unless I ask.
- Use short bullet lists, not long paragraphs.
- Don't list every file or script. Only mention what someone needs to run the app.
- Put extra detail in docs/ only if it's really needed.
- When code changes, update the docs in the same commit, but don't make them longer than they need to be.