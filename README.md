# Airtable GED Proxy (Python / FastAPI)

Petit proxy HTTP pour contourner le blocage CORS d'Airtable Scripting :
- Airtable appelle **ce proxy** (CORS autorisé)
- Le proxy appelle ton API GED (pas besoin de CORS côté GED)

## Endpoints
- `GET /health` -> `{"status":"ok"}`
- `POST /process` -> upload PDF en GED + renvoie `GED_Id` et `docAEnvoyer`

## Lancer en local (sans Docker)
```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app:app --host 0.0.0.0 --port 10000
```

## Lancer en local (Docker)
```bash
docker build -t airtable-ged-proxy .
docker run --rm -p 10000:10000 airtable-ged-proxy
```

## Test rapide
```bash
curl -s http://localhost:10000/health
```

## Déploiement sur Render
- Build Command: `pip install -r requirements.txt`
- Start Command: `uvicorn app:app --host 0.0.0.0 --port $PORT`
ou déploie directement via Docker avec ce Dockerfile.

## Notes sécurité
Actuellement, Airtable envoie identifiant / mot de passe au proxy.
En production, préfère mettre ces secrets en variables d’environnement côté proxy.
