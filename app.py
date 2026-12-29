import os
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

import mysql.connector
from flask import (Flask, abort, flash, redirect, render_template,
                   render_template_string, request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

import db

# ---------------------------------------------------------------------------
# 1. Settings
# ---------------------------------------------------------------------------

app = Flask(__name__)

# Passwords are not written in the code. They are read from environment variables:
# on a personal computer from the PyCharm run configuration, in Azure from the app settings.
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-key")
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["DB_CONFIG"] = {
    "host": os.environ.get("DB_HOST", "localhost"),
    "user": os.environ.get("DB_USER", "root"),
    "password": os.environ.get("DB_PASSWORD", ""),
    "database": os.environ.get("DB_NAME", "fittau"),
    "time_zone": "+02:00",      # Israel time, also when the server is in the cloud
}
db.init_app(app)

WORKOUT_LENGTH = timedelta(minutes=60)
REGULAR_CAPACITY = 20           # participants in a regular workout
WINDOW_DAYS = 14                # the registration window
WEEKLY_REGULAR_LIMIT = 3        # active regular registrations, Sunday to Saturday
MONTHLY_FREE_SPECIAL = 2        # active free registrations to special workouts, per month
MIN_PASSWORD_LENGTH = 6

DAY_NAMES = ["", "ראשון", "שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת"]    # 1 = Sunday
MONTH_NAMES = ["", "ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני", "יולי",
               "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר"]

# The drawings of each special workout type, in static/img: (picture for a list, picture for a tile).
ILLUSTRATIONS = {
    "אשטנגה": ("pose-warrior.svg", "tile-ashtanga.svg"),
    "ויניאסה פלואו": ("pose-dog.svg", "tile-vinyasa.svg"),
    "יוגה אווירית": ("pose-aerial.svg", "tile-aerial.svg"),
    "יוגה נידרה": ("pose-nidra.svg", "tile-nidra.svg"),
    "יין יוגה": ("pose-child.svg", "tile-yin.svg"),
    "עמידות ידיים": ("pose-handstand.svg", "tile-handstand.svg"),
    "קונדליני": ("pose-lotus.svg", "tile-kundalini.svg"),
}

# Every purchase with the last day that it covers. Used inside other queries.
PURCHASES_SQL = """
    SELECT mp.Trainee_ID, mp.Purchase_DateTime, mp.Plan_Name, mp.Amount_Paid, mp.Start_Date,
           DATE_SUB(DATE_ADD(mp.Start_Date, INTERVAL pl.Duration_Months MONTH), INTERVAL 1 DAY) AS End_Date
    FROM Membership_Purchases mp
    JOIN Membership_Plans pl ON pl.Plan_Name = mp.Plan_Name
"""

# Every workout with its slot, trainer, manager, type and number of active registrations.
WORKOUTS_SQL = """
    SELECT w.Slot_ID, w.Workout_Date, w.Trainer_ID, w.Type_Name,
           fs.Start_Time, fs.Workout_Kind,
           CONCAT(t.F_Name, ' ', t.L_Name) AS Trainer_Name,
           CONCAT(m.F_Name, ' ', m.L_Name) AS Manager_Name,
           st.Difficulty_Level, st.Price,
           IFNULL(st.Max_Participants, %(regular_capacity)s) AS Capacity,
           (SELECT COUNT(*) FROM Registrations r
            WHERE r.Slot_ID = w.Slot_ID AND r.Workout_Date = w.Workout_Date
              AND r.Is_Cancelled = FALSE) AS Registered
    FROM Workouts w
    JOIN Fixed_Slots fs ON fs.Slot_ID = w.Slot_ID
    JOIN Trainers t ON t.Trainer_ID = w.Trainer_ID
    JOIN Managers m ON m.Manager_ID = w.Manager_ID
    LEFT JOIN Special_Workout_Types st ON st.Type_Name = w.Type_Name
"""


# ---------------------------------------------------------------------------
# 2. Helper functions
# ---------------------------------------------------------------------------

class InputError(Exception):
    """A rule that the user broke. The text is shown on the page."""


def get_now():
    """Return the current date and time in Israel. The database clock is used everywhere."""
    return db.query_one("SELECT NOW() AS now")["now"]


def date_text(value):
    return value.strftime("%d/%m/%Y") if value else None


def week_day(value):
    """Return the day of the week as in the database: 1 = Sunday ... 7 = Saturday."""
    return value.isoweekday() % 7 + 1


def week_start(value):
    """Return the Sunday of the week."""
    return value - timedelta(days=week_day(value) - 1)


def month_start(value):
    return value.replace(day=1)


def next_month(value):
    """Return the first day of the next month."""
    return (value.replace(day=1) + timedelta(days=32)).replace(day=1)


def start_of(workout_date, start_time):
    """Join a DATE and a TIME (MySQL returns TIME as a timedelta)."""
    return datetime.combine(workout_date, datetime.min.time()) + start_time


def hours(workout_date, start_time):
    """Return the start and end hours as text, ready for the page."""
    start = start_of(workout_date, start_time)
    return {"start_time": start.strftime("%H:%M"), "end_time": (start + WORKOUT_LENGTH).strftime("%H:%M")}


def read_text(field, label, max_length):
    """Return a required text field of the form."""
    value = request.form.get(field, "").strip()
    if not value:
        raise InputError(f"חסר ערך בשדה {label}.")
    if len(value) > max_length:
        raise InputError(f"הערך בשדה {label} ארוך מדי.")
    return value


def read_id(field):
    value = request.form.get(field, "").strip()
    if len(value) != 9 or not (value.isascii() and value.isdigit()):
        raise InputError("תעודת זהות צריכה לכלול 9 ספרות.")
    return value


def read_phone():
    value = request.form.get("phone", "").strip()
    digits = value.replace("-", "")
    if not (digits.isascii() and digits.isdigit() and digits.startswith("0") and 9 <= len(digits) <= 10):
        raise InputError("מספר הטלפון לא תקין.")
    return digits


def parse_date(value):
    """Return a date from 'YYYY-MM-DD' text, or None if it is not a reasonable date."""
    try:
        result = date.fromisoformat(value or "")
    except ValueError:
        return None
    return result if 1900 <= result.year <= 2200 else None


def read_birth_date():
    value = parse_date(request.form.get("birth_date"))
    if value is None or value >= get_now().date():
        raise InputError("תאריך הלידה לא תקין.")
    return value


def read_int(field, label, low, high):
    try:
        value = int(request.form.get(field, ""))
    except ValueError:
        value = None
    if value is None or not low <= value <= high:
        raise InputError(f"{label}: צריך מספר שלם בין {low} ל־{high}.")
    return value


def read_price():
    try:
        value = Decimal(request.form.get("price", ""))
    except InvalidOperation:
        value = None
    if value is None or not value.is_finite() or not 0 < value < 1000000 or value != round(value, 2):
        raise InputError("המחיר צריך להיות מספר חיובי, עם עד 2 ספרות אחרי הנקודה.")
    return value


def read_workout_key():
    """Return the slot and the date that identify a workout."""
    slot_id = request.form.get("slot_id", type=int)
    workout_date = parse_date(request.form.get("workout_date"))
    if slot_id is None or workout_date is None:
        raise InputError("האימון לא נמצא.")
    return slot_id, workout_date


@app.template_global()
def illustration(type_name, tile=False):
    """Return the drawing of a workout. A type that a manager adds gets a general drawing."""
    if type_name is None:
        pictures = ("pose-tree.svg", "tile-regular.svg")
    else:
        pictures = ILLUSTRATIONS.get(type_name, ("pose-lunge.svg", "tile-kundalini.svg"))
    return url_for("static", filename="img/" + pictures[1 if tile else 0])


def login_required(user_type):
    """Allow a page only for one user type: 'trainee' or 'manager'."""
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if "user_type" not in session:
                flash("צריך להתחבר כדי להיכנס לעמוד הזה.", "info")
                return redirect(url_for("login"))
            if session["user_type"] != user_type:
                abort(403)
            return view(*args, **kwargs)
        return wrapper
    return decorator


def confirm_page(title, text, button, back, approved="1"):
    """Ask the user before an important action. The action runs only when the form returns with the approval."""
    return render_template("confirm.html", title=title, text=text, button=button, back=back, approved=approved)


def user_home():
    """Go to the main page of the user who is logged in."""
    return redirect(url_for("dashboard" if session["user_type"] == "manager" else "my_area"))


# ---------------------------------------------------------------------------
# 3. Home page, sign-up and login
# ---------------------------------------------------------------------------

def get_plans():
    return db.query("""
        SELECT Plan_Name AS plan_name, Duration_Months AS duration_months, Price AS price
        FROM Membership_Plans
        ORDER BY Duration_Months""")


def get_special_types(search=""):
    """Return the special workout types whose name contains the search text (all of them by default),
    with the names of their active certified trainers."""
    return db.query("""
        SELECT st.Type_Name AS type_name, st.Difficulty_Level AS difficulty_level,
               st.Max_Participants AS max_participants, st.Price AS price,
               GROUP_CONCAT(CONCAT(t.F_Name, ' ', t.L_Name) ORDER BY t.F_Name SEPARATOR ', ') AS certified_trainers
        FROM Special_Workout_Types st
        LEFT JOIN Certifications c ON c.Type_Name = st.Type_Name
        LEFT JOIN Trainers t ON t.Trainer_ID = c.Trainer_ID AND t.Removal_Date IS NULL
        WHERE st.Type_Name LIKE %s
        GROUP BY st.Type_Name
        ORDER BY st.Type_Name""", (f"%{search}%",))


@app.route("/")
def homepage():
    trainers_list = db.query("""
        SELECT CONCAT(t.F_Name, ' ', t.L_Name) AS full_name,
               GROUP_CONCAT(c.Type_Name ORDER BY c.Type_Name SEPARATOR ', ') AS certifications
        FROM Trainers t
        LEFT JOIN Certifications c ON c.Trainer_ID = t.Trainer_ID
        WHERE t.Removal_Date IS NULL
        GROUP BY t.Trainer_ID
        ORDER BY t.F_Name""")
    return render_template("homepage.html", plans=get_plans(), special_types=get_special_types(),
                           trainers=trainers_list)


def user_exists(user_id, email):
    """A user is a trainee or a manager, so both tables are checked."""
    row = db.query_one("""
        SELECT 1 FROM Trainees WHERE Trainee_ID = %(id)s OR Email = %(email)s
        UNION ALL
        SELECT 1 FROM Managers WHERE Manager_ID = %(id)s OR Email = %(email)s
        LIMIT 1""", {"id": user_id, "email": email})
    return row is not None


def create_trainee():
    """Check the sign-up form and save a new trainee, who waits for a manager's approval."""
    trainee = {
        "id": read_id("trainee_id"),
        "f_name": read_text("f_name", "שם פרטי", 45),
        "l_name": read_text("l_name", "שם משפחה", 45),
        "phone": read_phone(),
        "birth_date": read_birth_date(),
        "city": read_text("city", "עיר", 45),
        "street": read_text("street", "רחוב", 45),
        "house_number": read_text("house_number", "מספר בית", 10),
        "email": read_text("email", "דוא\"ל", 100),
        "signed": request.form.get("health_declaration") == "1",
    }
    if "@" not in trainee["email"]:
        raise InputError("כתובת הדוא\"ל לא תקינה.")
    password = request.form.get("password", "")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise InputError(f"הסיסמה צריכה לכלול לפחות {MIN_PASSWORD_LENGTH} תווים.")
    if password != request.form.get("password_confirm"):
        raise InputError("שתי הסיסמאות לא זהות.")
    trainee["password"] = generate_password_hash(password)

    # An existing user is never overwritten.
    exists_text = "כבר קיים משתמש עם תעודת הזהות או הדוא\"ל האלה."
    if user_exists(trainee["id"], trainee["email"]):
        raise InputError(exists_text)
    try:
        db.execute("""
            INSERT INTO Trainees (Trainee_ID, F_Name, L_Name, Phone, Birth_Date, Email, User_Password,
                                  City, Street, House_Number, Registration_Date, Health_Declaration)
            VALUES (%(id)s, %(f_name)s, %(l_name)s, %(phone)s, %(birth_date)s, %(email)s, %(password)s,
                    %(city)s, %(street)s, %(house_number)s, CURDATE(), %(signed)s)""", trainee)
    except mysql.connector.IntegrityError:
        raise InputError(exists_text)


@app.route("/register", methods=["GET", "POST"])
def register():
    if "user_type" in session:
        return user_home()
    if request.method == "POST":
        try:
            create_trainee()
            flash("ההרשמה התקבלה. אחרי שמנהל הסטודיו יאשר אותה, אפשר יהיה להתחבר.", "success")
            return redirect(url_for("login"))
        except InputError as error:
            flash(str(error), "error")
    return render_template("register.html", form=request.form.to_dict(), today=get_now().date().isoformat())


def password_matches(saved, typed):
    """New passwords are saved encrypted (hash). The starting data has plain passwords."""
    if saved.startswith(("scrypt:", "pbkdf2:")):
        return check_password_hash(saved, typed)
    return saved == typed


@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_type" in session:
        return user_home()
    email, pending = "", False
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        user = db.query_one("""
            SELECT Manager_ID AS user_id, F_Name, User_Password, 'manager' AS user_type, TRUE AS approved
            FROM Managers WHERE Email = %(email)s
            UNION ALL
            SELECT Trainee_ID, F_Name, User_Password, 'trainee', Approval_Date IS NOT NULL
            FROM Trainees WHERE Email = %(email)s""", {"email": email})
        if user is None or not password_matches(user["User_Password"], password):
            flash("הדוא\"ל או הסיסמה לא נכונים.", "error")
        elif not user["approved"]:
            pending = True
        else:
            session.clear()
            session["user_id"] = user["user_id"]
            session["user_type"] = user["user_type"]
            session["user_name"] = user["F_Name"]
            return user_home()
    return render_template("login.html", email=email, pending=pending)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("homepage"))


@app.route("/health")
def health():
    """Temporary page that checks the connection to the database."""
    row = db.query_one("SELECT COUNT(*) AS n FROM Trainees")
    return f"DB OK: {row['n']} trainees"


# ---------------------------------------------------------------------------
# 4. Trainee pages
# ---------------------------------------------------------------------------

def get_purchases(trainee_id):
    """Return the purchases of a trainee, the newest first."""
    return db.query(PURCHASES_SQL + " WHERE mp.Trainee_ID = %s ORDER BY mp.Start_Date DESC", (trainee_id,))


def purchases_for_page(purchases):
    return [{
        "purchase_date": date_text(p["Purchase_DateTime"]),
        "plan_name": p["Plan_Name"],
        "amount_paid": p["Amount_Paid"],
        "start_date": date_text(p["Start_Date"]),
        "end_date": date_text(p["End_Date"]),
    } for p in purchases]


def purchase_that_covers(purchases, day):
    """Return the purchase whose period includes the day, or None."""
    for p in purchases:
        if p["Start_Date"] <= day <= p["End_Date"]:
            return p
    return None


def next_purchase_start(purchases, today):
    """A new membership starts today, or the day after the last period that has not ended."""
    last_end = max((p["End_Date"] for p in purchases), default=None)
    if last_end is None or last_end < today:
        return today
    return last_end + timedelta(days=1)


def is_signed(trainee_id):
    row = db.query_one("SELECT Health_Declaration FROM Trainees WHERE Trainee_ID = %s", (trainee_id,))
    return bool(row and row["Health_Declaration"])


def get_registrations(trainee_id, now):
    """Return all the registrations of a trainee, ready for the page, by date."""
    rows = db.query("""
        SELECT r.Slot_ID, r.Workout_Date, r.Amount_Paid, r.Is_Cancelled,
               fs.Start_Time, w.Type_Name, CONCAT(t.F_Name, ' ', t.L_Name) AS Trainer_Name
        FROM Registrations r
        JOIN Workouts w ON w.Slot_ID = r.Slot_ID AND w.Workout_Date = r.Workout_Date
        JOIN Fixed_Slots fs ON fs.Slot_ID = r.Slot_ID
        JOIN Trainers t ON t.Trainer_ID = w.Trainer_ID
        WHERE r.Trainee_ID = %s
        ORDER BY r.Workout_Date, fs.Start_Time""", (trainee_id,))
    result = []
    for r in rows:
        if r["Is_Cancelled"]:
            state = "cancelled"
        elif start_of(r["Workout_Date"], r["Start_Time"]) > now:
            state = "future"
        else:
            state = "done"
        result.append({
            "slot_id": r["Slot_ID"],
            "workout_date": r["Workout_Date"].isoformat(),
            "date_text": date_text(r["Workout_Date"]),
            "day_name": DAY_NAMES[week_day(r["Workout_Date"])],
            "type_name": r["Type_Name"],
            "trainer_name": r["Trainer_Name"],
            "amount_paid": r["Amount_Paid"],
            "is_cancelled": r["Is_Cancelled"],
            "state": state,
            **hours(r["Workout_Date"], r["Start_Time"]),
        })
    return result


@app.route("/trainee")
@login_required("trainee")
def my_area():
    trainee_id, now = session["user_id"], get_now()
    signed = is_signed(trainee_id)
    purchases = get_purchases(trainee_id)
    current = purchase_that_covers(purchases, now.date())
    registrations = get_registrations(trainee_id, now)
    history = [r for r in registrations if r["state"] != "future"]
    history.reverse()
    return render_template(
        "trainee/my_area.html",
        trainee={"f_name": session["user_name"], "health_declaration": signed},
        membership={
            "is_valid": signed and current is not None,
            "covers_today": current is not None,
            "plan_name": current["Plan_Name"] if current else None,
            "end_date": date_text(current["End_Date"]) if current else None,
        },
        next_start=date_text(next_purchase_start(purchases, now.date())),
        plans=get_plans(),
        purchases=purchases_for_page(purchases),
        upcoming=[r for r in registrations if r["state"] == "future"],
        history=history)


@app.route("/trainee/health-declaration", methods=["POST"])
@login_required("trainee")
def sign_health_declaration():
    if request.form.get("health_declaration") == "1":
        db.execute("UPDATE Trainees SET Health_Declaration = TRUE WHERE Trainee_ID = %s", (session["user_id"],))
        flash("הצהרת הבריאות נחתמה.", "success")
    else:
        flash("כדי לחתום צריך לסמן את ההצהרה.", "error")
    return redirect(url_for("my_area"))


@app.route("/trainee/purchase", methods=["POST"])
@login_required("trainee")
def purchase_membership():
    trainee_id = session["user_id"]
    try:
        plan = db.query_one("SELECT Plan_Name, Price FROM Membership_Plans WHERE Plan_Name = %s",
                            (request.form.get("plan_name", ""),))
        if plan is None:
            raise InputError("המסלול לא נמצא.")
        # The trainee must approve the current price. If it has changed, ask again.
        if request.form.get("approved") != str(plan["Price"]):
            return confirm_page(f"לרכוש מנוי {plan['Plan_Name']}?", f"מחיר המנוי הוא {float(plan['Price']):g} ₪.",
                                "אישור הרכישה", url_for("my_area", _anchor="purchase"), approved=plan["Price"])
        with db.transaction():
            # Lock the trainee, so two purchases at the same moment do not overlap.
            db.query("SELECT 1 FROM Trainees WHERE Trainee_ID = %s FOR UPDATE", (trainee_id,))
            now = get_now()
            start = next_purchase_start(get_purchases(trainee_id), now.date())
            db.execute("""
                INSERT INTO Membership_Purchases (Trainee_ID, Purchase_DateTime, Plan_Name, Amount_Paid, Start_Date)
                VALUES (%s, %s, %s, %s, %s)""", (trainee_id, now, plan["Plan_Name"], plan["Price"], start))
        flash(f"נרכש מנוי {plan['Plan_Name']}. הוא מתחיל ב־{date_text(start)}.", "success")
    except InputError as error:
        flash(str(error), "error")
    except mysql.connector.IntegrityError:
        flash("הרכישה כבר נקלטה.", "info")
    return redirect(url_for("my_area"))


def count_weekly_regular(trainee_id, day):
    """Count active regular registrations in the week (Sunday to Saturday) of the day."""
    first = week_start(day)
    return db.query_one("""
        SELECT COUNT(*) AS n
        FROM Registrations r
        JOIN Fixed_Slots fs ON fs.Slot_ID = r.Slot_ID
        WHERE r.Trainee_ID = %s AND r.Is_Cancelled = FALSE AND fs.Workout_Kind = 'Regular'
          AND r.Workout_Date BETWEEN %s AND %s""", (trainee_id, first, first + timedelta(days=6)))["n"]


def count_monthly_free(trainee_id, day):
    """Count active free registrations to special workouts in the calendar month of the day."""
    return db.query_one("""
        SELECT COUNT(*) AS n
        FROM Registrations r
        JOIN Fixed_Slots fs ON fs.Slot_ID = r.Slot_ID
        WHERE r.Trainee_ID = %s AND r.Is_Cancelled = FALSE AND r.Amount_Paid = 0
          AND fs.Workout_Kind = 'Special'
          AND r.Workout_Date >= %s AND r.Workout_Date < %s""",
        (trainee_id, month_start(day), next_month(day)))["n"]


def day_for_page(day):
    """Prepare one day of the day strip, before its workouts are added."""
    return {
        "iso": day.isoformat(),
        "number": day.day,
        "day_name": DAY_NAMES[week_day(day)],
        "date_text": date_text(day),
        "month_name": MONTH_NAMES[day.month],
    }


def workout_for_page(w):
    """Prepare the fields that both schedules show."""
    return {
        "slot_id": w["Slot_ID"],
        "workout_date": w["Workout_Date"].isoformat(),
        "date_text": date_text(w["Workout_Date"]),
        "day_name": DAY_NAMES[week_day(w["Workout_Date"])],
        "kind": w["Workout_Kind"],
        "type_name": w["Type_Name"],
        "difficulty_level": w["Difficulty_Level"],
        "trainer_name": w["Trainer_Name"],
        "free_places": max(w["Capacity"] - w["Registered"], 0),
        **hours(w["Workout_Date"], w["Start_Time"]),
    }


def show_schedule(confirm=None):
    """Show one day of the registration window. The day and the kind of workouts come from the address.
    confirm = a workout that waits for payment approval."""
    trainee_id, now = session["user_id"], get_now()
    today = now.date()
    purchases = get_purchases(trainee_id)
    if not is_signed(trainee_id) or purchase_that_covers(purchases, today) is None:
        return render_template("trainee/schedule.html", membership_valid=False)

    workouts_list = db.query(WORKOUTS_SQL + """
        WHERE TIMESTAMP(w.Workout_Date, fs.Start_Time) > %(now)s
          AND TIMESTAMP(w.Workout_Date, fs.Start_Time) <= %(end)s
        ORDER BY w.Workout_Date, fs.Start_Time""",
        {"now": now, "end": now + timedelta(days=WINDOW_DAYS), "regular_capacity": REGULAR_CAPACITY})
    mine = {(r["Slot_ID"], r["Workout_Date"]): r["Is_Cancelled"] for r in db.query(
        "SELECT Slot_ID, Workout_Date, Is_Cancelled FROM Registrations WHERE Trainee_ID = %s AND Workout_Date >= %s",
        (trainee_id, today))}

    # The quotas of every week and month that the window touches.
    window = [today + timedelta(days=i) for i in range(WINDOW_DAYS + 1)]
    weekly = {first: count_weekly_regular(trainee_id, first) for first in sorted({week_start(d) for d in window})}
    monthly = {first: count_monthly_free(trainee_id, first) for first in sorted({month_start(d) for d in window})}

    days = {day: {**day_for_page(day), "workouts": []} for day in window}
    for w in workouts_list:
        day, special = w["Workout_Date"], w["Workout_Kind"] == "Special"
        item = workout_for_page(w)
        key = (w["Slot_ID"], day)
        if key in mine:
            item["status"] = "cancelled" if mine[key] else "registered"
        elif purchase_that_covers(purchases, day) is None:
            item["status"] = "membership_ends"
        elif item["free_places"] == 0:
            item["status"] = "full"
        elif not special and weekly[week_start(day)] >= WEEKLY_REGULAR_LIMIT:
            item["status"] = "weekly_limit"
        else:
            item["status"] = "open"
        must_pay = special and monthly[month_start(day)] >= MONTHLY_FREE_SPECIAL
        item["price"] = w["Price"] if must_pay else None
        days[day]["workouts"].append(item)
    if not days[window[-1]]["workouts"]:
        del days[window[-1]]        # the window usually ends before the first workout of its last day

    # The day that the user chose, or today.
    chosen = parse_date(confirm["workout_date"] if confirm else request.args.get("day"))
    if chosen not in days:
        chosen = today
    kind = request.args.get("kind", "")
    if kind not in ("Regular", "Special"):
        kind = ""       # show all the workouts
    shown = [w for w in days[chosen]["workouts"] if kind in ("", w["kind"])]

    # The day strip shows the week of the chosen day. Days outside the window cannot be chosen.
    first, last_day = week_start(chosen), max(days)
    strip = [days.get(day) or {**day_for_page(day), "outside": True}
             for day in (first + timedelta(days=i) for i in range(7))]
    # The arrows move one week, to the same day of the week if it is inside the window.
    prev_day = max(chosen - timedelta(days=7), today).isoformat() if first > today else None
    next_day = min(chosen + timedelta(days=7), last_day).isoformat() if first + timedelta(days=6) < last_day else None

    return render_template(
        "trainee/schedule.html", membership_valid=True, day=days[chosen], shown=shown, kind=kind,
        strip=strip, prev_day=prev_day, next_day=next_day,
        today=today.isoformat(), confirm=confirm,
        has_workouts=bool(workouts_list),
        weekly_quota=[{"week_text": f"{first:%d/%m} עד {first + timedelta(days=6):%d/%m}", "used": used}
                      for first, used in weekly.items()],
        monthly_quota=[{"month_text": MONTH_NAMES[first.month], "used": used} for first, used in monthly.items()])


@app.route("/trainee/schedule")
@login_required("trainee")
def schedule():
    return show_schedule()


def register_trainee(trainee_id, slot_id, workout_date, approved_price):
    """Check all the rules and save the registration.

    Return None when it was saved, or the workout details when the trainee must
    first approve a payment. Raise InputError when a rule is broken.
    """
    # Lock the trainee and the workout, so two registrations at the same moment
    # cannot pass the quota or take the same last place.
    trainee = db.query_one("SELECT Approval_Date, Health_Declaration FROM Trainees WHERE Trainee_ID = %s FOR UPDATE",
                           (trainee_id,))
    db.query("SELECT 1 FROM Workouts WHERE Slot_ID = %s AND Workout_Date = %s FOR UPDATE", (slot_id, workout_date))
    workout = db.query_one(WORKOUTS_SQL + " WHERE w.Slot_ID = %(slot)s AND w.Workout_Date = %(date)s",
                           {"slot": slot_id, "date": workout_date, "regular_capacity": REGULAR_CAPACITY})
    if workout is None:
        raise InputError("האימון לא נמצא.")

    now = get_now()
    start = start_of(workout_date, workout["Start_Time"])
    if start <= now:
        raise InputError("האימון כבר התחיל, ואי אפשר להירשם אליו.")
    if start > now + timedelta(days=WINDOW_DAYS):
        raise InputError(f"אפשר להירשם רק לאימונים ב־{WINDOW_DAYS} הימים הקרובים.")

    purchases = get_purchases(trainee_id)
    if trainee is None or not trainee["Approval_Date"] or not trainee["Health_Declaration"] \
            or purchase_that_covers(purchases, now.date()) is None:
        raise InputError("רק מנוי בתוקף יכול להירשם לאימונים.")
    if purchase_that_covers(purchases, workout_date) is None:
        raise InputError("המנוי שלך מסתיים לפני תאריך האימון.")

    earlier = db.query_one("""
        SELECT Is_Cancelled FROM Registrations
        WHERE Trainee_ID = %s AND Slot_ID = %s AND Workout_Date = %s""", (trainee_id, slot_id, workout_date))
    if earlier:
        raise InputError("ביטלת את ההרשמה לאימון הזה, ואי אפשר להירשם אליו שוב." if earlier["Is_Cancelled"]
                         else "כבר נרשמת לאימון הזה.")
    if workout["Registered"] >= workout["Capacity"]:
        raise InputError("האימון מלא.")

    amount = Decimal(0)
    if workout["Workout_Kind"] == "Regular":
        if count_weekly_regular(trainee_id, workout_date) >= WEEKLY_REGULAR_LIMIT:
            raise InputError(f"יש לך כבר {WEEKLY_REGULAR_LIMIT} אימונים רגילים בשבוע הזה.")
    elif count_monthly_free(trainee_id, workout_date) >= MONTHLY_FREE_SPECIAL:
        amount = workout["Price"]
        # The trainee must approve the current price. If it has changed, ask again.
        if approved_price != str(amount):
            return {**workout_for_page(workout), "price": amount}

    db.execute("""
        INSERT INTO Registrations (Trainee_ID, Slot_ID, Workout_Date, Amount_Paid, Is_Cancelled)
        VALUES (%s, %s, %s, %s, FALSE)""", (trainee_id, slot_id, workout_date, amount))
    return None


@app.route("/trainee/register", methods=["POST"])
@login_required("trainee")
def register_workout():
    try:
        slot_id, workout_date = read_workout_key()
        with db.transaction():
            confirm = register_trainee(session["user_id"], slot_id, workout_date, request.form.get("approved_price"))
        if confirm:
            return show_schedule(confirm)
        flash("ההרשמה לאימון נקלטה.", "success")
    except InputError as error:
        flash(str(error), "error")
    return redirect(url_for("schedule", day=request.form.get("workout_date")))      # back to the same day


@app.route("/trainee/cancel", methods=["POST"])
@login_required("trainee")
def cancel_registration():
    """Mark the registration as cancelled. It is not deleted and the payment is not returned."""
    try:
        slot_id, workout_date = read_workout_key()
        registration = db.query_one("""
            SELECT r.Amount_Paid, fs.Start_Time
            FROM Registrations r
            JOIN Fixed_Slots fs ON fs.Slot_ID = r.Slot_ID
            WHERE r.Trainee_ID = %s AND r.Slot_ID = %s AND r.Workout_Date = %s AND r.Is_Cancelled = FALSE""",
            (session["user_id"], slot_id, workout_date))
        if registration and request.form.get("approved") != "1":
            text = "אי אפשר להירשם שוב לאותו אימון."
            if registration["Amount_Paid"]:
                text += f" התשלום על האימון, {float(registration['Amount_Paid']):g} ₪, לא יוחזר."
            start_time = hours(workout_date, registration["Start_Time"])["start_time"]
            return confirm_page(f"לבטל את ההרשמה לאימון ב־{date_text(workout_date)} בשעה {start_time}?", text,
                                "ביטול ההרשמה", url_for("my_area", _anchor="workouts"))
        changed = db.execute("""
            UPDATE Registrations r
            JOIN Fixed_Slots fs ON fs.Slot_ID = r.Slot_ID
            SET r.Is_Cancelled = TRUE
            WHERE r.Trainee_ID = %s AND r.Slot_ID = %s AND r.Workout_Date = %s
              AND r.Is_Cancelled = FALSE
              AND TIMESTAMP(r.Workout_Date, fs.Start_Time) > NOW()""",
            (session["user_id"], slot_id, workout_date))
        if not changed:
            raise InputError("אי אפשר לבטל את ההרשמה הזו. אפשר לבטל רק הרשמה פעילה, לפני תחילת האימון.")
        flash("ההרשמה בוטלה.", "success")
    except InputError as error:
        flash(str(error), "error")
    return redirect(url_for("my_area"))


# ---------------------------------------------------------------------------
# 5. Manager pages
# ---------------------------------------------------------------------------

# Every trainee with the membership that covers today and the status.
MEMBERS_SQL = f"""
    SELECT * FROM (
        SELECT t.*, CONCAT(t.F_Name, ' ', t.L_Name) AS Full_Name, p.Plan_Name, p.End_Date,
               CASE WHEN t.Approval_Date IS NULL THEN 'pending'
                    WHEN t.Health_Declaration AND p.End_Date IS NOT NULL THEN 'active'
                    ELSE 'inactive' END AS Status
        FROM Trainees t
        LEFT JOIN ({PURCHASES_SQL}) AS p
               ON p.Trainee_ID = t.Trainee_ID AND CURDATE() BETWEEN p.Start_Date AND p.End_Date
    ) AS Members
"""


def member_for_page(m):
    return {
        "trainee_id": m["Trainee_ID"],
        "full_name": m["Full_Name"],
        "phone": m["Phone"],
        "email": m["Email"],
        "birth_date": date_text(m["Birth_Date"]),
        "city": m["City"],
        "street": m["Street"],
        "house_number": m["House_Number"],
        "registration_date": date_text(m["Registration_Date"]),
        "approval_date": date_text(m["Approval_Date"]),
        "health_declaration": m["Health_Declaration"],
        "status": m["Status"],
        "plan_name": m["Plan_Name"],
        "end_date": date_text(m["End_Date"]),
    }


@app.route("/manager")
@login_required("manager")
def dashboard():
    today = get_now().date()
    users = report_users()
    month_revenue = sum(row["total_revenue"] for row in report_revenue(month_start(today), today))
    pending = db.query(MEMBERS_SQL + " WHERE Status = 'pending' ORDER BY Registration_Date")
    today_workouts = db.query(WORKOUTS_SQL + " WHERE w.Workout_Date = %(today)s ORDER BY fs.Start_Time",
                              {"today": today, "regular_capacity": REGULAR_CAPACITY})
    return render_template(
        "manager/dashboard.html",
        stats={
            "active_members": users["active"],
            "inactive_members": users["inactive"],
            "pending_users": users["pending"],
            "today_workouts": len(today_workouts),
            "month_revenue": month_revenue,
        },
        pending=[member_for_page(m) for m in pending],
        today=[{**workout_for_page(w), "registered": w["Registered"], "capacity": w["Capacity"]}
               for w in today_workouts])


@app.route("/manager/approve", methods=["POST"])
@login_required("manager")
def approve_trainee():
    changed = db.execute("UPDATE Trainees SET Approval_Date = CURDATE() WHERE Trainee_ID = %s AND Approval_Date IS NULL",
                         (request.form.get("trainee_id", ""),))
    flash("המשתמש אושר." if changed else "המשתמש כבר אושר או לא נמצא.", "success" if changed else "info")
    return redirect(url_for("dashboard"))


@app.route("/manager/members")
@login_required("manager")
def members():
    search = request.args.get("search", "").strip()
    status = request.args.get("status", "")
    rows = db.query(MEMBERS_SQL + """
        WHERE (Full_Name LIKE %(like)s OR Trainee_ID LIKE %(like)s)
          AND (%(status)s = '' OR Status = %(status)s)
        ORDER BY Full_Name""", {"like": f"%{search}%", "status": status})
    return render_template("manager/members.html", search=search, status=status,
                           members=[member_for_page(m) for m in rows])


@app.route("/manager/members/<trainee_id>")
@login_required("manager")
def member_details(trainee_id):
    member = db.query_one(MEMBERS_SQL + " WHERE Trainee_ID = %s", (trainee_id,))
    if member is None:
        abort(404)
    purchases = get_purchases(trainee_id)
    registrations = get_registrations(trainee_id, get_now())
    registrations.reverse()
    cancelled = sum(1 for r in registrations if r["is_cancelled"])
    return render_template(
        "manager/member_details.html",
        member=member_for_page(member),
        purchases=purchases_for_page(purchases),
        registrations=registrations,
        totals={
            "memberships": sum(p["Amount_Paid"] for p in purchases),
            "extra": sum(r["amount_paid"] for r in registrations),
            "active": len(registrations) - cancelled,
            "cancelled": cancelled,
        })


# ----- Trainers -----

def get_future_types(trainer_id):
    """Return the special types of the future workouts that the trainer is assigned to."""
    rows = db.query("""
        SELECT DISTINCT w.Type_Name
        FROM Workouts w
        JOIN Fixed_Slots fs ON fs.Slot_ID = w.Slot_ID
        WHERE w.Trainer_ID = %s AND w.Type_Name IS NOT NULL
          AND TIMESTAMP(w.Workout_Date, fs.Start_Time) > NOW()""", (trainer_id,))
    return {row["Type_Name"] for row in rows}


def get_certifications(trainer_id):
    return {row["Type_Name"] for row in
            db.query("SELECT Type_Name FROM Certifications WHERE Trainer_ID = %s", (trainer_id,))}


def show_trainers(form):
    search = request.args.get("search", "").strip()
    type_names = [t["type_name"] for t in get_special_types()]
    rows = db.query("""
        SELECT t.*, (SELECT COUNT(*) FROM Workouts w JOIN Fixed_Slots fs ON fs.Slot_ID = w.Slot_ID
                     WHERE w.Trainer_ID = t.Trainer_ID
                       AND TIMESTAMP(w.Workout_Date, fs.Start_Time) > NOW()) AS Future_Workouts
        FROM Trainers t
        WHERE CONCAT(t.F_Name, ' ', t.L_Name) LIKE %s
        ORDER BY t.F_Name, t.L_Name""", (f"%{search}%",))
    active, removed = [], []
    for t in rows:
        trainer = {
            "trainer_id": t["Trainer_ID"],
            "full_name": f"{t['F_Name']} {t['L_Name']}",
            "phone": t["Phone"],
            "birth_date": date_text(t["Birth_Date"]),
            "removal_date": date_text(t["Removal_Date"]),
            "future_workouts": t["Future_Workouts"],
        }
        if t["Removal_Date"]:
            removed.append(trainer)
        else:
            certified, locked = get_certifications(t["Trainer_ID"]), get_future_types(t["Trainer_ID"])
            trainer["certifications"] = [
                {"type_name": name, "certified": name in certified, "locked": name in certified and name in locked}
                for name in type_names]
            active.append(trainer)
    return render_template("manager/trainers.html", today=get_now().date().isoformat(), special_types=type_names,
                           active=active, removed=removed, form=form, search=search)


@app.route("/manager/trainers")
@login_required("manager")
def trainers():
    return show_trainers({})


def read_certifications():
    """Return the chosen special types that really exist."""
    existing = {t["type_name"] for t in get_special_types()}
    return set(request.form.getlist("certifications")) & existing


@app.route("/manager/trainers/add", methods=["POST"])
@login_required("manager")
def add_trainer():
    try:
        trainer_id = read_id("trainer_id")
        values = (trainer_id, read_text("f_name", "שם פרטי", 45), read_text("l_name", "שם משפחה", 45),
                  read_phone(), read_birth_date())
        with db.transaction():
            db.execute("INSERT INTO Trainers (Trainer_ID, F_Name, L_Name, Phone, Birth_Date) VALUES (%s, %s, %s, %s, %s)",
                       values)
            for type_name in read_certifications():
                db.execute("INSERT INTO Certifications (Trainer_ID, Type_Name) VALUES (%s, %s)", (trainer_id, type_name))
        flash("המאמן נוסף.", "success")
        return redirect(url_for("trainers"))
    except InputError as error:
        flash(str(error), "error")
    except mysql.connector.IntegrityError:
        flash("כבר קיים מאמן עם תעודת הזהות הזו.", "error")
    return show_trainers(request.form.to_dict())


@app.route("/manager/trainers/certifications", methods=["POST"])
@login_required("manager")
def update_certifications():
    trainer_id = request.form.get("trainer_id", "")
    try:
        with db.transaction():
            trainer = db.query_one("SELECT Removal_Date FROM Trainers WHERE Trainer_ID = %s FOR UPDATE", (trainer_id,))
            if trainer is None or trainer["Removal_Date"]:
                raise InputError("המאמן לא נמצא או שהוסר מהסטודיו.")
            chosen, current = read_certifications(), get_certifications(trainer_id)
            blocked = (current - chosen) & get_future_types(trainer_id)
            if blocked:
                raise InputError("אי אפשר להסיר הסמכה כל עוד המאמן משובץ לאימון עתידי מאותו סוג: "
                                 + ", ".join(sorted(blocked)) + ".")
            for type_name in current - chosen:
                db.execute("DELETE FROM Certifications WHERE Trainer_ID = %s AND Type_Name = %s", (trainer_id, type_name))
            for type_name in chosen - current:
                db.execute("INSERT INTO Certifications (Trainer_ID, Type_Name) VALUES (%s, %s)", (trainer_id, type_name))
        flash("ההסמכות עודכנו.", "success")
    except InputError as error:
        flash(str(error), "error")
    return redirect(url_for("trainers"))


@app.route("/manager/trainers/remove", methods=["POST"])
@login_required("manager")
def remove_trainer():
    """Save the removal date. The trainer's details and workouts stay in the database."""
    if request.form.get("approved") != "1":
        trainer = db.query_one("SELECT F_Name, L_Name FROM Trainers WHERE Trainer_ID = %s AND Removal_Date IS NULL",
                               (request.form.get("trainer_id", ""),))
        if trainer:
            return confirm_page(f"להסיר את {trainer['F_Name']} {trainer['L_Name']} מהסטודיו?",
                                "אחרי ההסרה אי אפשר לשבץ את המאמן לאימונים חדשים.",
                                "הסרת המאמן", url_for("trainers", _anchor="list"))
    changed = db.execute("UPDATE Trainers SET Removal_Date = CURDATE() WHERE Trainer_ID = %s AND Removal_Date IS NULL",
                         (request.form.get("trainer_id", ""),))
    flash("המאמן הוסר. אימונים שכבר שובץ אליהם יתקיימו כמתוכנן, אלא אם מחליפים מאמן." if changed
          else "המאמן לא נמצא או שכבר הוסר.", "success" if changed else "error")
    return redirect(url_for("trainers"))


# ----- Workouts -----

@app.route("/manager/workouts")
@login_required("manager")
def workouts():
    """Show the fixed slots of one day, with or without a workout, and the week of that day."""
    now = get_now()
    chosen = parse_date(request.args.get("day")) or now.date()
    first = week_start(chosen)
    last = first + timedelta(days=6)
    scheduled = {(w["Slot_ID"], w["Workout_Date"]): w for w in db.query(
        WORKOUTS_SQL + " WHERE w.Workout_Date BETWEEN %(first)s AND %(last)s",
        {"first": first, "last": last, "regular_capacity": REGULAR_CAPACITY})}

    days = [{**day_for_page(first + timedelta(days=i)), "slots": []} for i in range(7)]
    for slot in db.query("SELECT * FROM Fixed_Slots ORDER BY Week_Day, Start_Time"):
        day = first + timedelta(days=slot["Week_Day"] - 1)
        w = scheduled.get((slot["Slot_ID"], day))
        days[slot["Week_Day"] - 1]["slots"].append({
            "slot_id": slot["Slot_ID"],
            "workout_date": day.isoformat(),
            "kind": slot["Workout_Kind"],
            "is_future": start_of(day, slot["Start_Time"]) > now,
            "workout": {
                "type_name": w["Type_Name"],
                "difficulty_level": w["Difficulty_Level"],
                "trainer_id": w["Trainer_ID"],
                "trainer_name": w["Trainer_Name"],
                "registered": w["Registered"],
                "capacity": w["Capacity"],
                "manager_name": w["Manager_Name"],
            } if w else None,
            **hours(day, slot["Start_Time"]),
        })

    active_trainers = db.query("""
        SELECT Trainer_ID AS trainer_id, CONCAT(F_Name, ' ', L_Name) AS full_name
        FROM Trainers WHERE Removal_Date IS NULL ORDER BY full_name""")
    certified = {}
    for row in db.query("""
            SELECT c.Type_Name, t.Trainer_ID AS trainer_id, CONCAT(t.F_Name, ' ', t.L_Name) AS full_name
            FROM Certifications c
            JOIN Trainers t ON t.Trainer_ID = c.Trainer_ID
            WHERE t.Removal_Date IS NULL
            ORDER BY c.Type_Name, full_name"""):
        certified.setdefault(row["Type_Name"], []).append(row)

    return render_template(
        "manager/workouts.html",
        week_text=f"{date_text(first)} עד {date_text(last)}",
        prev_week=(first - timedelta(days=7)).isoformat(),
        next_week=(first + timedelta(days=7)).isoformat(),
        today=now.date().isoformat(),
        days=days,
        day=days[(chosen - first).days],
        trainers=active_trainers,
        certified=[{"type_name": name, "trainers": people} for name, people in certified.items()])


def read_assignment(slot):
    """Return the chosen trainer and special type (None for a regular workout), after all the checks."""
    trainer_id, _, type_name = request.form.get("assignment", "").partition("|")
    # The trainer is locked, so the removal or the certification cannot change in the middle.
    trainer = db.query_one("SELECT Removal_Date FROM Trainers WHERE Trainer_ID = %s FOR UPDATE", (trainer_id,))
    if trainer is None or trainer["Removal_Date"]:
        raise InputError("צריך לבחור מאמן פעיל.")
    if slot["Workout_Kind"] == "Regular":
        return trainer_id, None
    if type_name not in get_certifications(trainer_id):
        raise InputError("באימון מיוחד צריך לבחור סוג אימון ומאמן שמוסמך אליו.")
    return trainer_id, type_name


def get_future_slot(slot_id, workout_date):
    """Return the fixed slot, after checking that the date fits it and has not passed."""
    slot = db.query_one("SELECT * FROM Fixed_Slots WHERE Slot_ID = %s", (slot_id,))
    if slot is None or slot["Week_Day"] != week_day(workout_date):
        raise InputError("התאריך לא מתאים למועד הקבוע.")
    if start_of(workout_date, slot["Start_Time"]) <= get_now():
        raise InputError("אפשר לקבוע ולעדכן אימונים עתידיים בלבד.")
    return slot


def back_to_day():
    """Return to the day that the manager was working on."""
    return redirect(url_for("workouts", day=request.form.get("workout_date")))


@app.route("/manager/workouts/add", methods=["POST"])
@login_required("manager")
def add_workout():
    try:
        slot_id, workout_date = read_workout_key()
        with db.transaction():
            trainer_id, type_name = read_assignment(get_future_slot(slot_id, workout_date))
            db.execute("""
                INSERT INTO Workouts (Slot_ID, Workout_Date, Trainer_ID, Manager_ID, Type_Name)
                VALUES (%s, %s, %s, %s, %s)""", (slot_id, workout_date, trainer_id, session["user_id"], type_name))
        flash("האימון נקבע.", "success")
    except InputError as error:
        flash(str(error), "error")
    except mysql.connector.IntegrityError:
        flash("כבר נקבע אימון במועד הזה.", "error")
    return back_to_day()


@app.route("/manager/workouts/update", methods=["POST"])
@login_required("manager")
def update_workout():
    """Replace the trainer or the special type of a future workout. Registrations are not changed."""
    try:
        slot_id, workout_date = read_workout_key()
        with db.transaction():
            workout = db.query_one("""
                SELECT Trainer_ID, Type_Name FROM Workouts
                WHERE Slot_ID = %s AND Workout_Date = %s FOR UPDATE""", (slot_id, workout_date))
            if workout is None:
                raise InputError("האימון לא נמצא.")
            trainer_id, type_name = read_assignment(get_future_slot(slot_id, workout_date))
            if type_name != workout["Type_Name"]:
                active = db.query_one("""
                    SELECT COUNT(*) AS n FROM Registrations
                    WHERE Slot_ID = %s AND Workout_Date = %s AND Is_Cancelled = FALSE""", (slot_id, workout_date))["n"]
                if active:
                    raise InputError("אי אפשר לשנות את סוג האימון, כי יש לו הרשמות פעילות.")
            changed = (trainer_id, type_name) != (workout["Trainer_ID"], workout["Type_Name"])
            if changed:
                # The manager who made the change is saved, instead of the previous one.
                db.execute("""
                    UPDATE Workouts SET Trainer_ID = %s, Type_Name = %s, Manager_ID = %s
                    WHERE Slot_ID = %s AND Workout_Date = %s""",
                    (trainer_id, type_name, session["user_id"], slot_id, workout_date))
        flash("האימון עודכן." if changed else "לא היה שינוי באימון.", "success" if changed else "info")
    except InputError as error:
        flash(str(error), "error")
    return back_to_day()


# ----- Special workout types and prices -----

def show_catalog(form):
    search = request.args.get("search", "").strip()
    return render_template("manager/catalog.html", special_types=get_special_types(search), plans=get_plans(),
                           form=form, search=search)


@app.route("/manager/catalog")
@login_required("manager")
def catalog():
    return show_catalog({})


def read_special_type():
    return {
        "name": read_text("type_name", "שם האימון", 45),
        "level": read_int("difficulty_level", "דרגת קושי", 1, 5),
        "max": read_int("max_participants", "מספר משתתפים מירבי", 1, 20),
        "price": read_price(),
    }


@app.route("/manager/types/add", methods=["POST"])
@login_required("manager")
def add_special_type():
    try:
        db.execute("""
            INSERT INTO Special_Workout_Types (Type_Name, Difficulty_Level, Max_Participants, Price)
            VALUES (%(name)s, %(level)s, %(max)s, %(price)s)""", read_special_type())
        flash("סוג האימון נוצר. כדי לקבוע אימון מהסוג הזה צריך להסמיך אליו מאמן.", "success")
        return redirect(url_for("catalog"))
    except InputError as error:
        flash(str(error), "error")
    except mysql.connector.IntegrityError:
        flash("כבר קיים סוג אימון בשם הזה.", "error")
    return show_catalog(request.form.to_dict())


@app.route("/manager/types/update", methods=["POST"])
@login_required("manager")
def update_special_type():
    try:
        values = {**read_special_type(), "old_name": request.form.get("old_type_name", "")}
        with db.transaction():
            if not db.query("SELECT 1 FROM Special_Workout_Types WHERE Type_Name = %(old_name)s FOR UPDATE", values):
                raise InputError("סוג האימון לא נמצא.")
            # Assumption: the maximum cannot be lower than the registrations of a future workout.
            fullest = db.query_one(f"""
                SELECT MAX(Registered) AS n FROM ({WORKOUTS_SQL}
                    WHERE w.Type_Name = %(old_name)s AND TIMESTAMP(w.Workout_Date, fs.Start_Time) > NOW()
                ) AS Future_Workouts""", {"old_name": values["old_name"], "regular_capacity": REGULAR_CAPACITY})["n"]
            if fullest and values["max"] < fullest:
                raise InputError(f"יש אימון עתידי מהסוג הזה עם {fullest} נרשמים, ולכן המקסימום לא יכול להיות נמוך מזה.")
            # A new name is updated also in the workouts and certifications (ON UPDATE CASCADE).
            db.execute("""
                UPDATE Special_Workout_Types
                SET Type_Name = %(name)s, Difficulty_Level = %(level)s, Max_Participants = %(max)s, Price = %(price)s
                WHERE Type_Name = %(old_name)s""", values)
        flash("סוג האימון עודכן.", "success")
    except InputError as error:
        flash(str(error), "error")
    except mysql.connector.IntegrityError:
        flash("כבר קיים סוג אימון בשם הזה.", "error")
    return redirect(url_for("catalog"))


@app.route("/manager/plans/update", methods=["POST"])
@login_required("manager")
def update_plan_price():
    """Change the price of a plan. Past purchases keep the amount that was paid."""
    try:
        price, plan_name = read_price(), request.form.get("plan_name", "")
        if not db.query("SELECT 1 FROM Membership_Plans WHERE Plan_Name = %s", (plan_name,)):
            raise InputError("המסלול לא נמצא.")
        db.execute("UPDATE Membership_Plans SET Price = %s WHERE Plan_Name = %s", (price, plan_name))
        flash("המחיר עודכן.", "success")
    except InputError as error:
        flash(str(error), "error")
    return redirect(url_for("catalog"))


# ---------------------------------------------------------------------------
# 6. Reports
# "Took place" means that the workout has ended (start time + 60 minutes).
# ---------------------------------------------------------------------------

def report_users():
    """Active, inactive and pending users, today."""
    return db.query_one("""
        SELECT IFNULL(SUM(Approved AND Health_Declaration AND Covered), 0)          AS active,
               IFNULL(SUM(Approved AND NOT (Health_Declaration AND Covered)), 0)    AS inactive,
               IFNULL(SUM(Approved AND NOT Covered), 0)                             AS no_membership,
               IFNULL(SUM(Approved AND Covered AND NOT Health_Declaration), 0)      AS not_signed,
               IFNULL(SUM(NOT Approved), 0)                                         AS pending,
               COUNT(*)                                                             AS total
        FROM (
            SELECT t.Health_Declaration,
                   t.Approval_Date IS NOT NULL AS Approved,
                   EXISTS (SELECT 1
                           FROM Membership_Purchases mp
                           JOIN Membership_Plans pl ON pl.Plan_Name = mp.Plan_Name
                           WHERE mp.Trainee_ID = t.Trainee_ID
                             AND mp.Start_Date <= CURDATE()
                             AND DATE_ADD(mp.Start_Date, INTERVAL pl.Duration_Months MONTH) > CURDATE()) AS Covered
            FROM Trainees t
        ) AS User_Status""")


def report_summary(period):
    """Number of registrations and cancellations."""
    return db.query_one("""
        SELECT COUNT(*)                                             AS registrations,
               IFNULL(SUM(Is_Cancelled = FALSE), 0)                 AS active,
               IFNULL(SUM(Is_Cancelled = TRUE), 0)                  AS cancelled,
               IFNULL(SUM(Amount_Paid > 0), 0)                      AS paid_extra
        FROM Registrations
        WHERE Workout_Date BETWEEN %(date_from)s AND %(date_to)s""", period)


def report_monthly(period):
    """Registrations and cancellations by the month of the workout."""
    return db.query("""
        SELECT DATE_FORMAT(r.Workout_Date, '%Y-%m')                               AS month,
               SUM(r.Is_Cancelled = FALSE AND fs.Workout_Kind = 'Regular')        AS regular_active,
               SUM(r.Is_Cancelled = FALSE AND fs.Workout_Kind = 'Special')        AS special_active,
               SUM(r.Is_Cancelled = TRUE)                                         AS cancelled,
               COUNT(*)                                                           AS total,
               100 * SUM(r.Is_Cancelled = TRUE) / COUNT(*)                        AS cancel_rate
        FROM Registrations r
        JOIN Fixed_Slots fs ON fs.Slot_ID = r.Slot_ID
        WHERE r.Workout_Date BETWEEN %(date_from)s AND %(date_to)s
        GROUP BY month
        ORDER BY month""", period)


def report_occupancy(period):
    """Average participants and occupancy of each fixed slot."""
    rows = db.query("""
        SELECT fs.Week_Day                                                        AS week_day,
               TIME_FORMAT(fs.Start_Time, '%H:%i')                                AS start_time,
               fs.Workout_Kind                                                    AS kind,
               COUNT(h.Workout_Date)                                              AS workouts,
               AVG(h.Participants)                                                AS avg_participants,
               AVG(h.Capacity)                                                    AS capacity,
               100 * SUM(h.Participants) / SUM(h.Capacity)                        AS occupancy_rate
        FROM Fixed_Slots fs
        LEFT JOIN (
            SELECT w.Slot_ID, w.Workout_Date,
                   IFNULL(st.Max_Participants, 20) AS Capacity,
                   (SELECT COUNT(*) FROM Registrations r
                    WHERE r.Slot_ID = w.Slot_ID AND r.Workout_Date = w.Workout_Date
                      AND r.Is_Cancelled = FALSE) AS Participants
            FROM Workouts w
            JOIN Fixed_Slots s ON s.Slot_ID = w.Slot_ID
            LEFT JOIN Special_Workout_Types st ON st.Type_Name = w.Type_Name
            WHERE w.Workout_Date BETWEEN %(date_from)s AND %(date_to)s
              AND ADDTIME(TIMESTAMP(w.Workout_Date, s.Start_Time), '01:00:00') <= NOW()
        ) AS h ON h.Slot_ID = fs.Slot_ID
        GROUP BY fs.Slot_ID
        ORDER BY avg_participants DESC, fs.Week_Day, fs.Start_Time""", period)
    for row in rows:
        row["day_name"] = DAY_NAMES[row["week_day"]]
    return rows


def report_occupancy_total(period):
    """Occupancy of all the workouts together."""
    return db.query_one("""
        SELECT COUNT(*)                                             AS workouts,
               IFNULL(SUM(Participants), 0)                         AS participants,
               IFNULL(SUM(Capacity), 0)                             AS capacity,
               100 * SUM(Participants) / SUM(Capacity)              AS occupancy_rate
        FROM (
            SELECT IFNULL(st.Max_Participants, 20) AS Capacity,
                   (SELECT COUNT(*) FROM Registrations r
                    WHERE r.Slot_ID = w.Slot_ID AND r.Workout_Date = w.Workout_Date
                      AND r.Is_Cancelled = FALSE) AS Participants
            FROM Workouts w
            JOIN Fixed_Slots s ON s.Slot_ID = w.Slot_ID
            LEFT JOIN Special_Workout_Types st ON st.Type_Name = w.Type_Name
            WHERE w.Workout_Date BETWEEN %(date_from)s AND %(date_to)s
              AND ADDTIME(TIMESTAMP(w.Workout_Date, s.Start_Time), '01:00:00') <= NOW()
        ) AS h""", period)


def report_revenue(date_from, date_to):
    """Income by month: memberships by purchase date, special workouts by workout date."""
    return db.query("""
        SELECT month,
               SUM(membership_amount)                               AS membership_revenue,
               SUM(extra_amount)                                    AS extra_revenue,
               SUM(membership_amount + extra_amount)                AS total_revenue
        FROM (
            SELECT DATE_FORMAT(Purchase_DateTime, '%Y-%m') AS month, Amount_Paid AS membership_amount, 0 AS extra_amount
            FROM Membership_Purchases
            WHERE DATE(Purchase_DateTime) BETWEEN %(date_from)s AND %(date_to)s
            UNION ALL
            SELECT DATE_FORMAT(Workout_Date, '%Y-%m'), 0, Amount_Paid
            FROM Registrations
            WHERE Amount_Paid > 0 AND Workout_Date BETWEEN %(date_from)s AND %(date_to)s
        ) AS All_Payments
        GROUP BY month
        ORDER BY month""", {"date_from": date_from, "date_to": date_to})


def report_plan_sales(period):
    """Purchases and income of each membership plan."""
    return db.query("""
        SELECT pl.Plan_Name                                         AS plan_name,
               COUNT(mp.Trainee_ID)                                 AS purchases,
               IFNULL(SUM(mp.Amount_Paid), 0)                       AS revenue
        FROM Membership_Plans pl
        LEFT JOIN Membership_Purchases mp ON mp.Plan_Name = pl.Plan_Name
             AND DATE(mp.Purchase_DateTime) BETWEEN %(date_from)s AND %(date_to)s
        GROUP BY pl.Plan_Name, pl.Duration_Months
        ORDER BY pl.Duration_Months""", period)


def report_types(period):
    """Demand for each special workout type."""
    return db.query("""
        SELECT st.Type_Name                                         AS type_name,
               st.Difficulty_Level                                  AS difficulty_level,
               COUNT(h.Slot_ID)                                     AS workouts,
               IFNULL(SUM(h.Participants), 0)                       AS participants,
               IFNULL(SUM(h.Cancelled), 0)                          AS cancelled,
               100 * SUM(h.Participants) / (COUNT(h.Slot_ID) * st.Max_Participants) AS occupancy_rate,
               IFNULL(SUM(h.Extra), 0)                              AS extra_revenue
        FROM Special_Workout_Types st
        LEFT JOIN (
            SELECT w.Type_Name, w.Slot_ID, w.Workout_Date,
                   IFNULL(SUM(r.Is_Cancelled = FALSE), 0)           AS Participants,
                   IFNULL(SUM(r.Is_Cancelled = TRUE), 0)            AS Cancelled,
                   IFNULL(SUM(r.Amount_Paid), 0)                    AS Extra
            FROM Workouts w
            JOIN Fixed_Slots s ON s.Slot_ID = w.Slot_ID
            LEFT JOIN Registrations r ON r.Slot_ID = w.Slot_ID AND r.Workout_Date = w.Workout_Date
            WHERE w.Type_Name IS NOT NULL
              AND w.Workout_Date BETWEEN %(date_from)s AND %(date_to)s
              AND ADDTIME(TIMESTAMP(w.Workout_Date, s.Start_Time), '01:00:00') <= NOW()
            GROUP BY w.Type_Name, w.Slot_ID, w.Workout_Date
        ) AS h ON h.Type_Name = st.Type_Name
        GROUP BY st.Type_Name
        ORDER BY participants DESC, st.Type_Name""", period)


def report_trainers(period):
    """Workouts that each trainer gave, and their active registrations."""
    return db.query("""
        SELECT CONCAT(t.F_Name, ' ', t.L_Name)                      AS full_name,
               t.Removal_Date IS NOT NULL                           AS is_removed,
               SUM(h.Type_Name IS NULL)                             AS regular_workouts,
               SUM(h.Type_Name IS NOT NULL)                         AS special_workouts,
               SUM(h.Participants)                                  AS participants,
               AVG(h.Participants)                                  AS avg_participants
        FROM Trainers t
        JOIN (
            SELECT w.Trainer_ID, w.Type_Name,
                   (SELECT COUNT(*) FROM Registrations r
                    WHERE r.Slot_ID = w.Slot_ID AND r.Workout_Date = w.Workout_Date
                      AND r.Is_Cancelled = FALSE) AS Participants
            FROM Workouts w
            JOIN Fixed_Slots s ON s.Slot_ID = w.Slot_ID
            WHERE w.Workout_Date BETWEEN %(date_from)s AND %(date_to)s
              AND ADDTIME(TIMESTAMP(w.Workout_Date, s.Start_Time), '01:00:00') <= NOW()
        ) AS h ON h.Trainer_ID = t.Trainer_ID
        GROUP BY t.Trainer_ID
        ORDER BY COUNT(*) DESC""", period)


@app.route("/manager/reports")
@login_required("manager")
def reports():
    today = get_now().date()
    date_from = parse_date(request.args.get("date_from"))
    date_to = parse_date(request.args.get("date_to")) or today
    if date_from is None:
        # By default: the current month and the five months before it.
        date_from = month_start(today)
        for _ in range(5):
            date_from = month_start(date_from - timedelta(days=1))
    if date_from > date_to:
        flash("תאריך ההתחלה מאוחר מתאריך הסיום, ולכן התאריכים הוחלפו.", "info")
        date_from, date_to = date_to, date_from
    period = {"date_from": date_from, "date_to": date_to}
    return render_template(
        "manager/reports.html",
        date_from=date_from.isoformat(),
        date_to=date_to.isoformat(),
        users=report_users(),
        summary=report_summary(period),
        monthly=report_monthly(period),
        occupancy=report_occupancy(period),
        occupancy_total=report_occupancy_total(period),
        revenue=report_revenue(date_from, date_to),
        plan_sales=report_plan_sales(period),
        types=report_types(period),
        trainer_activity=report_trainers(period))


# ---------------------------------------------------------------------------
# 7. Error pages
# ---------------------------------------------------------------------------

def error_page(title, text, code):
    """Show an error inside the regular layout of the site."""
    page = """{% extends 'base.html' %}{% block title %}{{ title }}{% endblock %}
              {% block content %}<section class="empty">
              <img src="{{ url_for('static', filename='img/mat.svg') }}" alt="" width="260" height="190">
              <h1>{{ title }}</h1><p>{{ text }}</p>
              <a class="button" href="{{ url_for('homepage') }}">לעמוד הבית</a></section>{% endblock %}"""
    return render_template_string(page, title=title, text=text), code


@app.errorhandler(403)
def forbidden(error):
    return error_page("אין הרשאה", "העמוד הזה לא פתוח לסוג המשתמש שלך.", 403)


@app.errorhandler(404)
def not_found(error):
    return error_page("העמוד לא נמצא", "הכתובת לא קיימת באתר.", 404)


@app.errorhandler(mysql.connector.Error)
def database_error(error):
    app.logger.error("Database error: %s", error)
    return error_page("משהו השתבש", "אין כרגע חיבור תקין למסד הנתונים. כדאי לנסות שוב מאוחר יותר.", 500)


if __name__ == "__main__":
    app.run(debug=True)
