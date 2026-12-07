from flask import Flask, render_template, request, redirect, url_for, session, flash, make_response
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps
import sqlite3, csv, io
from datetime import date

app = Flask(__name__)
app.secret_key = "change-this-secret-key-before-deployment"
DB = "finora.db"

def get_db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with get_db() as con:
        con.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )""")
        con.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('income','expense')),
            amount REAL NOT NULL CHECK(amount > 0),
            tx_date TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )""")
        con.execute("""
        CREATE TABLE IF NOT EXISTS budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            month TEXT NOT NULL,
            amount REAL NOT NULL CHECK(amount >= 0),
            UNIQUE(user_id, month),
            FOREIGN KEY(user_id) REFERENCES users(id)
        )""")

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in to continue.", "info")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped

@app.route("/")
def home():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))

@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        if not name or not email or not password:
            flash("Please fill in all required fields.", "error")
        elif len(password) < 8:
            flash("Password must contain at least 8 characters.", "error")
        elif password != confirm:
            flash("Passwords do not match.", "error")
        else:
            try:
                with get_db() as con:
                    cur = con.execute(
                        "INSERT INTO users(name,email,password_hash) VALUES(?,?,?)",
                        (name, email, generate_password_hash(password))
                    )
                    user_id = cur.lastrowid
                session.clear()
                session["user_id"] = user_id
                session["user_name"] = name
                flash("Your account has been created successfully.", "success")
                return redirect(url_for("dashboard"))
            except sqlite3.IntegrityError:
                flash("An account with this email already exists.", "error")
    return render_template("signup.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        with get_db() as con:
            user = con.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            return redirect(url_for("dashboard"))
        flash("Invalid email or password.", "error")
    return render_template("login.html")

@app.route("/logout", methods=["POST"])
@login_required
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))

@app.route("/dashboard")
@login_required
def dashboard():
    month = request.args.get("month", date.today().strftime("%Y-%m"))
    uid = session["user_id"]
    with get_db() as con:
        rows = con.execute("""SELECT * FROM transactions
            WHERE user_id=? AND substr(tx_date,1,7)=?
            ORDER BY tx_date DESC,id DESC""", (uid, month)).fetchall()
        income = con.execute("""SELECT COALESCE(SUM(amount),0) FROM transactions
            WHERE user_id=? AND kind='income' AND substr(tx_date,1,7)=?""",
            (uid, month)).fetchone()[0]
        expense = con.execute("""SELECT COALESCE(SUM(amount),0) FROM transactions
            WHERE user_id=? AND kind='expense' AND substr(tx_date,1,7)=?""",
            (uid, month)).fetchone()[0]
        budget_row = con.execute("SELECT amount FROM budgets WHERE user_id=? AND month=?",
                                 (uid, month)).fetchone()
        budget = budget_row["amount"] if budget_row else 0
        chart_rows = con.execute("""SELECT substr(tx_date,1,7) month,
            SUM(CASE WHEN kind='income' THEN amount ELSE 0 END) income,
            SUM(CASE WHEN kind='expense' THEN amount ELSE 0 END) expense
            FROM transactions WHERE user_id=?
            GROUP BY substr(tx_date,1,7) ORDER BY month DESC LIMIT 6""",
            (uid,)).fetchall()
    return render_template("dashboard.html", rows=rows, month=month, income=income,
                           expense=expense, balance=income-expense, budget=budget,
                           chart_rows=list(reversed(chart_rows)),
                           user_name=session.get("user_name", "User"))

@app.route("/add", methods=["POST"])
@login_required
def add():
    title = request.form.get("title", "").strip()
    category = request.form.get("category", "Other")
    kind = request.form.get("kind", "expense")
    amount = request.form.get("amount", type=float)
    tx_date = request.form.get("tx_date", date.today().isoformat())
    if title and amount is not None and amount > 0 and kind in ("income", "expense"):
        with get_db() as con:
            con.execute("""INSERT INTO transactions
                (user_id,title,category,kind,amount,tx_date) VALUES(?,?,?,?,?,?)""",
                (session["user_id"], title, category, kind, amount, tx_date))
    else:
        flash("Enter a valid title and an amount greater than zero.", "error")
    return redirect(url_for("dashboard", month=tx_date[:7]))

@app.route("/delete/<int:tx_id>", methods=["POST"])
@login_required
def delete(tx_id):
    with get_db() as con:
        con.execute("DELETE FROM transactions WHERE id=? AND user_id=?",
                    (tx_id, session["user_id"]))
    return redirect(url_for("dashboard"))

@app.route("/budget", methods=["POST"])
@login_required
def save_budget():
    month = request.form.get("month")
    amount = request.form.get("amount", type=float)
    if month and amount is not None and amount >= 0:
        with get_db() as con:
            con.execute("""INSERT INTO budgets(user_id,month,amount) VALUES(?,?,?)
                ON CONFLICT(user_id,month) DO UPDATE SET amount=excluded.amount""",
                (session["user_id"], month, amount))
    return redirect(url_for("dashboard", month=month))

@app.route("/export")
@login_required
def export():
    month = request.args.get("month", date.today().strftime("%Y-%m"))
    with get_db() as con:
        rows = con.execute("""SELECT title,category,kind,amount,tx_date FROM transactions
            WHERE user_id=? AND substr(tx_date,1,7)=? ORDER BY tx_date DESC""",
            (session["user_id"], month)).fetchall()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Title", "Category", "Type", "Amount (INR)", "Date"])
    writer.writerows([tuple(row) for row in rows])
    response = make_response(output.getvalue())
    response.headers["Content-Disposition"] = f"attachment; filename=finora-{month}-report.csv"
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    return response

if __name__ == "__main__":
    init_db()
    app.run(debug=True)
