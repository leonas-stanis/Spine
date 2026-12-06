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

Game pages use SteamGridDB for cover art. Put your API key in `.env` in the project root:
STEAMGRIDDB_API_KEY=your-key

The `.env` file is gitignored. Existing environment variables take precedence.

Game descriptions use Steam when available and fall back to Wikipedia for non-Steam titles.