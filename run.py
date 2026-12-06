import os

from app import create_app

app = create_app()

if __name__ == "__main__":
    # Debug mode stays off unless you explicitly set FLASK_DEBUG=1 for local work.
    debug = os.environ.get("FLASK_DEBUG", "0") == "1" and app.config["APP_ENV"] != "production"
    app.run(host="127.0.0.1", port=5000, debug=debug)
