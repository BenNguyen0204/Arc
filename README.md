# Arc

A web app to track the anime, manga and light novels you watch and read, with your own ratings, progress and notes. It also lists popular anime to add, and news about the series you have.

Arc only has anime for now, with the manga and light novels that go with it. I will work on other films and books in the future.

**Try it:** https://arc-itu3.onrender.com (the first visit can take about a minute while the free server wakes up)

![Arc library page](docs/screenshots/library.png)

## Stack

- Flask and PostgreSQL
- Plain HTML, CSS and JavaScript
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

Fill in `DATABASE_URL` and `SECRET_KEY` in `.env`. Then create the tables and start the app:

```powershell
venv\Scripts\python -m scripts.create_tables
venv\Scripts\python -m flask run --debug
```

Open http://127.0.0.1:5000. To run the tests:

```powershell
venv\Scripts\python -m unittest discover -s tests -t .
```

## Use of AI

- **Me:** the idea, requirements, features, design choices and trying out the app.
- **Claude Code (AI):** the code, the tests.
