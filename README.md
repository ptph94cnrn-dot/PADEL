# Padel SaaS Pro

## Lokal starten

```bash
python -m pip install -r requirements.txt
python app.py
```

Dann öffnen: http://127.0.0.1:5000

## Render Start Command

```bash
gunicorn app:app
```

## Environment Variables

- SECRET_KEY=irgendein_langer_geheimer_text
- DATABASE_URL=Postgres-Verbindungsstring von Supabase/Render/Neon

Ohne DATABASE_URL nutzt die App lokal SQLite (`padel_pro.db`).
