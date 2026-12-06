Commands to use:

Git:
git status
git add .
git commit -m "Describe the change"
git push

Running the site:
uv run app.py
uv run --python 3.14 python -m uvicorn app:app --host 127.0.0.1 --port 3000
http://127.0.0.1:3000