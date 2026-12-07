# BCS Daily News RSS bot

## Setup (10 minutes)
1. Create a new GitHub repo (e.g. `bcs-news-bot`), upload all these files.
2. Repo > Settings > Secrets and variables > Actions > New secret: `GEMINI_API_KEY`.
3. Repo > Settings > Pages > Source: "Deploy from a branch", branch `main`, folder `/docs`.
4. Actions tab > "Daily BCS feed" > Run workflow (first manual run).
5. Subscribe in your RSS reader to: https://YOUR-USERNAME.github.io/bcs-news-bot/bcs-daily.xml

## Local test
    pip install -r requirements.txt
    export GEMINI_API_KEY=your_key
    python main.py

## Tweaks (env vars or top of main.py)
- MIN_SCORE (default 4), WHY_LANGUAGE ("Bangla" or "English"), GEMINI_MODEL
- Add or remove newspapers in the FEEDS dict. Check the console for "[warn]" lines to spot dead feeds.
