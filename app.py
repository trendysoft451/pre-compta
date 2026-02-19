from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
import requests

app = FastAPI(title="Airtable GED Proxy", version="1.0.0")

# CORS: allow Airtable (browser) to call this proxy
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # tighten later if you want
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

class AirtablePayload(BaseModel):
    # Target API (GED)
    base_url: str = Field(..., description="Full GED API base URL (e.g. https://api.example.com)")
    identifiant: str
    motdepasse: str
    code_dossier: str = Field(..., description="Used for Code_cpta and CodeDossier")
    date_exercice: str = Field(..., description="YYYY-MM-DD")

    # Airtable fields
    date: str = Field(..., description="YYYY-MM-DD")
    journal: str = Field(..., description="e.g. AC")
    fournisseur: str
    charges: str
    compte_tva: str
    code_tva: str = ""
    designation: str = ""
    ordre: str | int | None = None

    # Amounts
    montant: float | None = None  # TTC
    ht: float | None = None
    tva: float | None = None

    # Attachment (PDF)
    justificatif_url: str
    justificatif_filename: str = "justificatif.pdf"

def _strip_trailing_slash(url: str) -> str:
    return url.rstrip("/")

def _round2(x: float) -> float:
    return float(f"{x:.2f}")

def _dmy(date_iso: str):
    # date_iso = "YYYY-MM-DD"
    y, m, d = date_iso.split("-")
    return int(d), int(m), int(y)

def api_connexion(base_url: str, identifiant: str, motdepasse: str) -> str:
    url = f"{base_url}/authentification"
    r = requests.post(
        url,
        json={"Identifiant": identifiant, "MotDePasse": motdepasse},
        headers={"Accept": "text/plain"},
        timeout=60,
    )
    if r.status_code < 200 or r.status_code >= 300:
        raise HTTPException(status_code=502, detail=f"Connexion API échouée ({r.status_code}): {r.text}")

    uuid = None
    try:
        j = r.json()
        uuid = j.get("UUID") or j.get("uuid") or j.get("sessionId")
    except Exception:
        pass

    if not uuid:
        import re
        m = re.search(r"\b[A-Z0-9]{32}\b", r.text or "")
        uuid = m.group(0) if m else None

    if not uuid:
        raise HTTPException(status_code=502, detail="UUID session introuvable dans la réponse /authentification")

    return str(uuid)

def api_select_dossier(base_url: str, uuid: str, code_cpta: str) -> None:
    url = f"{base_url}/sessions/dossier"
    r = requests.post(
        url,
        json=code_cpta,  # Postman: raw "\"{{Code_cpta}}\""
        headers={"Accept": "text/plain", "Content-Type": "application/json", "UUID": uuid},
        timeout=60,
    )
    if r.status_code < 200 or r.status_code >= 300:
        raise HTTPException(status_code=502, detail=f"Select dossier échoué ({r.status_code}): {r.text}")

def api_upload_ged(base_url: str, uuid: str, pdf_bytes: bytes, filename: str, code_dossier: str, date_exercice: str) -> str:
    url = f"{base_url}/ged/documents"
    files = {"file": (filename, pdf_bytes, "application/pdf")}
    data = {
        "idArboged": "945",
        "CodeDossier": code_dossier,
        "DateExercice": date_exercice,
        "CodeCollaborateurCreateur": "ADMIN",
        "Diffusable": "true",
        "Commentaire": "",
    }
    r = requests.post(
        url,
        files=files,
        data=data,
        headers={"Accept": "text/plain", "UUID": uuid},
        timeout=120,
    )
    if r.status_code not in (200, 201):
        raise HTTPException(status_code=502, detail=f"Upload GED échoué ({r.status_code}): {r.text}")

    try:
        j = r.json()
    except Exception:
        raise HTTPException(status_code=502, detail=f"Réponse GED non JSON: {r.text}")

    # requirement: take "Id" (not IdAdresse)
    ged_id = j.get("Id") or j.get("id")
    if not ged_id:
        raise HTTPException(status_code=502, detail=f"Champ 'Id' absent de la réponse GED: {j}")
    return str(ged_id)

@app.get("/health")
def health():
    return {"status": "ok"}

@app.post("/process")
def process(payload: AirtablePayload):
    base_url = _strip_trailing_slash(payload.base_url)

    # 1) Download PDF from Airtable
    if not payload.justificatif_filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Le fichier justificatif doit être un PDF (.pdf).")

    try:
        pdf_resp = requests.get(payload.justificatif_url, timeout=120)
        pdf_resp.raise_for_status()
        pdf_bytes = pdf_resp.content
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Impossible de télécharger le PDF Airtable: {e}")

    # 2) Amounts: TTC first, else HT+TVA
    montant = payload.montant
    ht = payload.ht
    tva = payload.tva

    if montant is None and (ht is None or tva is None):
        raise HTTPException(status_code=400, detail="Renseigner Montant (TTC) ou bien HT + TVA.")

    if montant is None:
        montant = ht + tva
    if ht is None:
        ht = montant - (tva or 0.0)
    if tva is None:
        tva = montant - ht

    TTC = _round2(montant)
    HT = _round2(ht)
    TVA = _round2(tva)

    # 3) Date -> Jour/Mois/Année for API
    jour, mois, annee = _dmy(payload.date)

    # 4) Auth + dossier + upload GED
    uuid = api_connexion(base_url, payload.identifiant, payload.motdepasse)
    api_select_dossier(base_url, uuid, payload.code_dossier)
    ged_id = api_upload_ged(
        base_url, uuid, pdf_bytes, payload.justificatif_filename, payload.code_dossier, payload.date_exercice
    )

    libelle = (payload.designation or "FRAIS").strip()
    journal = (payload.journal or "AC").strip()

    # 5) Build docAEnvoyer:
    #    Année -> ReferenceGED -> Journal, plus Jour/Mois/Année
    docAEnvoyer = {
        "Jour": jour,
        "Mois": mois,
        "Année": annee,
        "ReferenceGED": ged_id,
        "Journal": journal,
        "Date": payload.date,
        "Ordre": payload.ordre,
        "LignesEcriture": [
            {"Jour": jour, "Compte": payload.fournisseur, "Libelle": libelle, "Debit": 0, "Credit": TTC},
            {"Jour": jour, "Compte": payload.charges, "Libelle": libelle, "CodeTVA": payload.code_tva or "", "Debit": HT, "Credit": 0},
            {"Jour": jour, "Compte": payload.compte_tva, "Libelle": libelle, "Debit": TVA, "Credit": 0},
        ],
    }

    return {
        "GED_Id": ged_id,
        "docAEnvoyer": docAEnvoyer,
        "Montant": TTC,
        "HT": HT,
        "TVA": TVA,
    }
