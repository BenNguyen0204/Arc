# Arc

A web app to track the anime, manga and light novels you watch and read. Everything is grouped by series, with your own ratings, progress, notes and news about new seasons, episodes and chapters.

![Library](docs/screenshots/library.png)

| Releases | Series | Profile |
| --- | --- | --- |
| ![Releases](docs/screenshots/releases.png) | ![Series](docs/screenshots/series.png) | ![Profile](docs/screenshots/profile.png) |

## Stack

- Python, Flask, Jinja templates
- PostgreSQL with SQLAlchemy
- Plain CSS and JavaScript
- Data from AniList and MangaDex

## Run it locally

You need Python 3.14 and a PostgreSQL database. In Windows PowerShell:

```powershell
git clone https://github.com/BenNguyen0204/Arc.git
cd Arc
py -m venv venv
venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Fill in `DATABASE_URL` and `SECRET_KEY` in `.env`, then:

```powershell
venv\Scripts\python create_tables.py
venv\Scripts\python -m flask run --debug
```

Open http://127.0.0.1:5000.

## Speed

Measured on 29 Dec 2026, from my computer to a cloud database. Middle value of 3 to 5 runs.

| What | Before | After | Change |
| --- | --- | --- | --- |
| Save 100 titles: one by one, then all at once | 6.09 s | 0.25 s | 24× faster |
| Open Discover: from AniList, then from the saved copy | 1.47 s | 0.59 s | 2.5× faster |
| Search: from AniList, then from the saved copy | 0.94 s | 0.47 s | 2× faster |

Typing "frieren" at normal speed makes 1 AniList request, not one per letter.

## Use of AI

- **Me:** the idea, the requirements, choosing the features and the design, trying the app and asking for fixes.
- **Claude Code (AI):** wrote the code, the tests and this README from my instructions.
