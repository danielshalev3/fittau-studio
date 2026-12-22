import os

from flask import Flask

import db

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-key")

app.config["DB_CONFIG"] = {
    "host": os.environ.get("DB_HOST", "localhost"),
    "user": os.environ.get("DB_USER", "root"),
    "password": os.environ.get("DB_PASSWORD", ""),
    "database": os.environ.get("DB_NAME", "fittau"),
}
db.init_app(app)


@app.route("/health")
def health():
    row = db.query_one("SELECT COUNT(*) AS n FROM Trainees")
    return f"DB OK: {row['n']} trainees"


if __name__ == "__main__":
    app.run(debug=True)
