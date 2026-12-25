import os

from dotenv import load_dotenv
from flask import Flask, redirect, render_template, request, url_for
from flask_login import LoginManager, current_user, login_user, logout_user
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from models import User, db

load_dotenv()

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ["SECRET_KEY"]
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ["DATABASE_URL"]
# Stops other websites from sending forms as the logged-in user.
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
db.init_app(app)

login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message = None


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


@app.before_request
def require_login():
    # Every page is private unless listed here, so a new page can't be left open by mistake.
    if request.endpoint not in ("login", "signup", "static") and not current_user.is_authenticated:
        return login_manager.unauthorized()


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if current_user.is_authenticated:
        return redirect(url_for("releases"))
    error = None
    if request.method == "POST":
        name = request.form.get("display_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or len(name) > 50:
            error = "Enter a name of up to 50 characters."
        elif "@" not in email or len(email) > 254:
            error = "Enter a valid email address."
        elif len(password) < 8:
            error = "Use a password of at least 8 characters."
        else:
            user = User(display_name=name, email=email, password_hash=generate_password_hash(password))
            db.session.add(user)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                error = "That email already has an account. Log in instead."
            else:
                login_user(user)
                return redirect(url_for("releases"))
    return render_template("signup.html", error=error), 400 if error else 200


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("releases"))
    error = None
    if request.method == "POST":
        user = User.query.filter_by(email=request.form.get("email", "").strip().lower()).first()
        if user and check_password_hash(user.password_hash, request.form.get("password", "")):
            login_user(user)
            return redirect(url_for("releases"))
        error = "Wrong email or password."
    return render_template("login.html", error=error), 401 if error else 200


@app.post("/logout")
def logout():
    logout_user()
    return redirect(url_for("login"))


@app.get("/")
def releases():
    return render_template("releases.html")


@app.get("/library")
def library():
    return render_template("library.html")


@app.get("/profile")
def profile():
    return render_template("profile.html")
