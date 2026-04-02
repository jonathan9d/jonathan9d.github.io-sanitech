# ╔══════════════════════════════════════════════════════════════════╗
# ║  SANITECH v11 — server.py                                       ║
# ║  Serveur FastAPI : gère l'interface admin, le WebSocket         ║
# ║  temps réel, la base de données et l'API pour scanner.py        ║
# ╚══════════════════════════════════════════════════════════════════╝
#!/usr/bin/env python3
"""
SANITECH v11 — Serveur Python (FastAPI)
========================================
Remplace XAMPP + PHP + ws_server.php entièrement.

Démarrage :
    python server.py

Ou si le port 80 est refusé (lancer CMD en administrateur) :
    python server.py
    → Sinon changer SERVER_PORT=8080 dans config.py

URL admin  : http://localhost/
API scanner: http://localhost/api/log
WebSocket  : ws://localhost/ws
"""

# --- IMPORTS : bibliothèques standard Python ----------------------

import asyncio   # Gère l'exécution asynchrone (plusieurs tâches "en même temps" sans bloquer)
import json      # Convertit les données Python en texte JSON et inversement
import sys       # Accès aux arguments système (ex: quitter le programme avec sys.exit)
from datetime import datetime  # Manipuler les dates et heures
from typing import List, Optional  # Annotations de type pour rendre le code plus lisible

# --- IMPORTS : bibliothèques tierces installées avec pip ----------

import mysql.connector  # Se connecter et interagir avec une base de données MySQL
import uvicorn          # Serveur ASGI qui fait tourner l'application FastAPI (comme Apache pour PHP)
import shutil           # Copier des fichiers (utilisé pour sauvegarder les photos uploadées)

# --- IMPORTS : FastAPI et ses composants --------------------------

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect, Form, UploadFile, File
# FastAPI         : le framework qui crée notre serveur web
# Request         : représente une requête HTTP reçue (GET, POST...)
# WebSocket       : gère les connexions WebSocket temps réel
# WebSocketDisconnect : exception levée quand un client WebSocket se déconnecte
# Form            : récupère les données envoyées par un formulaire HTML
# UploadFile, File: récupère les fichiers uploadés (ex: photos de profil)

from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
# HTMLResponse    : réponse contenant du HTML (page web)
# JSONResponse    : réponse contenant du JSON (données pour le navigateur)
# RedirectResponse: redirige le navigateur vers une autre URL

from fastapi.staticfiles import StaticFiles   # Sert les fichiers statiques (images, CSS...) directement
from fastapi.templating import Jinja2Templates  # Moteur de templates : génère du HTML dynamiquement

import bcrypt as _bcrypt  # Hachage sécurisé des mots de passe (on l'importe sous le nom _bcrypt)

# --- FONCTIONS DE GESTION DES MOTS DE PASSE ----------------------

def pwd_hash(plain: str) -> str:
    """Hash un mot de passe en bcrypt $2y$ (compatible PHP)."""
    h = _bcrypt.hashpw(plain.encode("utf-8"), _bcrypt.gensalt(12))   # Hache le mot de passe avec un "sel" aléatoire, coût=12 (plus lent = plus sécurisé)
    return h.decode("utf-8").replace("$2b$", "$2y$")                 # Convertit en texte et remplace $2b$ par $2y$ (compatibilité avec l'ancien code PHP)

def pwd_verify(plain: str, stored: str) -> bool:
    """Vérifie un mot de passe bcrypt ($2y$ ou $2b$) ou en clair."""
    if not stored:                                                    # Si aucun mot de passe n'est stocké
        return False                                                  # La vérification échoue automatiquement
    if stored.startswith("$2"):                                       # Si le mot de passe est stocké en bcrypt (commence par $2y$ ou $2b$)
        hb = stored.replace("$2y$", "$2b$").encode("utf-8")          # Convertit $2y$ en $2b$ (format attendu par la bibliothèque Python)
        try:
            return _bcrypt.checkpw(plain.encode("utf-8"), hb)        # Compare le mot de passe saisi avec le hash stocké
        except Exception:
            return False                                              # En cas d'erreur (hash corrompu...), on refuse l'accès
    # Mot de passe en clair (migration)
    return stored == plain                                            # Pour les anciens comptes sans bcrypt, comparaison directe

from starlette.middleware.sessions import SessionMiddleware           # Middleware qui gère les sessions utilisateur (cookies)

import config  # Notre fichier de configuration (DB_HOST, SERVER_PORT, etc.)

# =================================================================
# INITIALISATION DE L'APPLICATION
# =================================================================

app = FastAPI(docs_url=None, redoc_url=None)  # Crée l'application FastAPI (docs_url=None cache la documentation automatique)

app.add_middleware(
    SessionMiddleware,                 # Active la gestion des sessions (connexion admin)
    secret_key=config.SESSION_SECRET,  # Clé secrète pour chiffrer les cookies de session
    max_age=config.SESSION_LIFETIME,   # Durée de vie de la session en secondes (900 = 15 min)
    https_only=False,                  # False = accepte les connexions HTTP (pas seulement HTTPS)
)

app.mount("/assets", StaticFiles(directory="assets"), name="assets")  # Rend le dossier "assets/" accessible via http://localhost/assets/

# Dossier photos profil
PHOTOS_DIR = "assets/photos"                       # Chemin du dossier où les photos seront stockées
import os as _os                                   # Module de gestion des fichiers/dossiers
_os.makedirs(PHOTOS_DIR, exist_ok=True)            # Crée le dossier assets/photos/ s'il n'existe pas (exist_ok=True = pas d'erreur si déjà existant)
app.mount("/photos", StaticFiles(directory=PHOTOS_DIR), name="photos")  # Rend les photos accessibles via http://localhost/photos/

templates = Jinja2Templates(directory="templates")  # Indique à FastAPI où trouver les fichiers HTML (dossier "templates/")

# =================================================================
# BASE DE DONNÉES : fonctions de connexion et de requêtes
# =================================================================

def db_connect():
    # Ouvre une nouvelle connexion à MySQL et la retourne
    # On ouvre et ferme la connexion à chaque requête pour éviter les timeouts
    return mysql.connector.connect(
        host=config.DB_HOST,          # Adresse du serveur MySQL (127.0.0.1 = ce même ordinateur)
        port=config.DB_PORT,          # Port MySQL (3306 par défaut)
        database=config.DB_NAME,      # Nom de la base de données ("sanitech")
        user=config.DB_USER,          # Utilisateur MySQL (souvent "root" avec XAMPP)
        password=config.DB_PASS,      # Mot de passe MySQL (vide par défaut avec XAMPP)
        charset="utf8mb4",            # Encodage qui supporte tous les caractères (accents, emojis...)
        use_unicode=True,             # Utilise les chaînes Unicode Python
        connection_timeout=5,         # Si MySQL ne répond pas en 5 secondes, on abandonne
    )


def db_payload(db) -> dict:
    """Construit le JSON complet envoyé au navigateur (WS + polling)."""
    # Cette fonction est appelée à chaque mise à jour WebSocket et à chaque polling
    cur = db.cursor(dictionary=True)  # Crée un curseur qui retourne les résultats sous forme de dictionnaire {colonne: valeur}

    def one(sql, params=()):
        # Fonction locale : exécute une requête SQL et retourne le nombre trouvé
        cur.execute(sql, params)      # Exécute la requête SQL avec les paramètres
        r = cur.fetchone()            # Récupère la première (et unique) ligne du résultat
        return r["n"] if r else 0     # Retourne la valeur de la colonne "n", ou 0 si pas de résultat

    nb_presents = one("""
        SELECT COUNT(*) AS n FROM users u
        JOIN logs l ON l.id=(
            SELECT id FROM logs WHERE user_id=u.id ORDER BY date_time DESC LIMIT 1
        ) WHERE l.type='entree'
    """)
    # Compte les utilisateurs dont le DERNIER log est de type "entree" (donc actuellement présents)

    stats = {
        "presents": nb_presents,       # Nombre de personnes actuellement dans le bâtiment
        "entrees":  one("SELECT COUNT(*) AS n FROM logs WHERE type='entree' AND DATE(date_time)=CURDATE()"),   # Entrées d'aujourd'hui
        "sorties":  one("SELECT COUNT(*) AS n FROM logs WHERE type='sortie' AND DATE(date_time)=CURDATE()"),   # Sorties d'aujourd'hui
        "users":    one("SELECT COUNT(*) AS n FROM users WHERE role='user'"),    # Nombre total d'utilisateurs simples
        "admins":   one("SELECT COUNT(*) AS n FROM users WHERE role='admin'"),   # Nombre total d'administrateurs
        "logs":     one("SELECT COUNT(*) AS n FROM logs"),                       # Nombre total de logs en base
    }

    cur.execute("""
        SELECT u.id, u.nom, u.prenom, u.photo, l.date_time AS entree
        FROM users u
        JOIN logs l ON l.id=(
            SELECT id FROM logs WHERE user_id=u.id ORDER BY date_time DESC LIMIT 1
        ) WHERE l.type='entree' ORDER BY l.date_time DESC
    """)
    # Récupère la liste des personnes actuellement présentes (leur dernier log est "entree")
    presents = []                     # Liste vide qui va accueillir les présents
    for p in cur.fetchall():          # Pour chaque personne présente
        ts = int(p["entree"].timestamp())  # Convertit l'heure d'entrée en timestamp Unix (nombre de secondes depuis 1970)
        presents.append({
            "id": p["id"], "nom": p["nom"], "prenom": p["prenom"],
            "photo": p["photo"] or "",          # Nom du fichier photo, ou chaîne vide si pas de photo
            "entree": p["entree"].strftime("%H:%M:%S"),  # Heure d'entrée formatée (ex: "08:30:00")
            "entree_ts": ts,                    # Timestamp Unix (utilisé par le JS pour calculer la durée)
        })

    cur.execute("""
        SELECT l.id, l.type, l.date_time, u.id AS user_id, u.nom, u.prenom, u.photo
        FROM logs l JOIN users u ON u.id=l.user_id
        ORDER BY l.date_time DESC LIMIT 50
    """)
    # Récupère les 50 derniers logs (entrées et sorties) avec les infos de l'utilisateur
    logs = []                         # Liste vide pour les logs
    for l in cur.fetchall():          # Pour chaque log récupéré
        logs.append({
            "id": l["id"], "type": l["type"],             # ID du log et type ("entree" ou "sortie")
            "user_id": l["user_id"], "nom": l["nom"], "prenom": l["prenom"],  # Infos de l'utilisateur
            "photo": l["photo"] or "",                    # Photo de l'utilisateur
            "datetime": l["date_time"].strftime("%d/%m/%Y %H:%M:%S"),  # Date/heure formatée (ex: "22/03/2026 08:30:00")
        })

    chart = []                        # Liste pour les données du graphique horaire
    for h in range(24):               # Pour chaque heure de la journée (0 à 23)
        e = one("SELECT COUNT(*) AS n FROM logs WHERE type='entree' AND HOUR(date_time)=%s AND DATE(date_time)=CURDATE()", (h,))  # Entrées à cette heure
        s = one("SELECT COUNT(*) AS n FROM logs WHERE type='sortie'  AND HOUR(date_time)=%s AND DATE(date_time)=CURDATE()", (h,))  # Sorties à cette heure
        chart.append({"label": f"{h:02d}h", "entrees": e, "sorties": s})  # Ex: {"label":"08h", "entrees":3, "sorties":1}

    cur.close()                       # Ferme le curseur (libère les ressources)
    return {
        "stats": stats, "presents": presents, "logs": logs,
        "chart": chart, "time": datetime.now().strftime("%H:%M:%S"),  # Heure actuelle pour l'affichage dans l'admin
    }


def db_initial_data(db) -> dict:
    """Données pour le rendu initial de la page (Jinja2)."""
    # Appelée une seule fois au chargement de la page admin
    cur = db.cursor(dictionary=True)   # Curseur avec résultats en dictionnaire
    payload = db_payload(db)           # On réutilise db_payload pour avoir les stats de base

    init_logs = [{"id": l["id"], "type": l["type"]} for l in payload["logs"]]  # Liste simplifiée pour initialiser le JS (savoir quels logs existent déjà)

    chart7 = []                        # Données pour le graphique des 7 derniers jours
    for d in range(6, -1, -1):         # De 6 jours en arrière jusqu'à aujourd'hui (ordre chronologique)
        cur.execute(
            "SELECT DATE_FORMAT(CURDATE() - INTERVAL %s DAY, '%%d/%%m') AS lbl, "
            "DATE_FORMAT(CURDATE() - INTERVAL %s DAY, '%%Y-%%m-%%d') AS dt", (d, d)
        )
        # Récupère la date de "il y a d jours" dans deux formats : affichage (dd/mm) et requête (yyyy-mm-dd)
        row = cur.fetchone()
        lbl, dt = row["lbl"], row["dt"]   # Ex: lbl="16/03", dt="2026-03-16"
        cur.execute("SELECT COUNT(*) AS n FROM logs WHERE type='entree' AND DATE(date_time)=%s", (dt,))
        e = cur.fetchone()["n"]            # Nombre d'entrées ce jour-là
        cur.execute("SELECT COUNT(*) AS n FROM logs WHERE type='sortie' AND DATE(date_time)=%s", (dt,))
        s = cur.fetchone()["n"]            # Nombre de sorties ce jour-là
        chart7.append({"label": lbl, "entrees": e, "sorties": s})  # Ajoute le point au graphique

    cur.execute("""
        SELECT u.nom, u.prenom, COUNT(*) AS cnt
        FROM logs l JOIN users u ON u.id=l.user_id
        WHERE l.type='entree' AND DATE(l.date_time) >= DATE_SUB(CURDATE(),INTERVAL 7 DAY)
        GROUP BY u.id ORDER BY cnt DESC LIMIT 5
    """)
    # Récupère les 5 utilisateurs avec le plus d'entrées sur les 7 derniers jours
    top_users = cur.fetchall()

    cur.execute("SELECT * FROM users ORDER BY role DESC, nom ASC")  # Tous les utilisateurs (admins en premier, puis par ordre alphabétique)
    all_users_raw = cur.fetchall()
    all_users = []
    for u in all_users_raw:                       # Pour chaque utilisateur
        user_dict = dict(u)                       # Convertit la ligne MySQL en dictionnaire Python
        if 'created_at' in user_dict and user_dict['created_at']:
            user_dict['created_at'] = user_dict['created_at'].strftime('%d/%m/%Y')  # Formate la date de création (Jinja2 ne peut pas sérialiser datetime directement)
        all_users.append(user_dict)               # Ajoute l'utilisateur formaté à la liste

    cur.execute("""
        SELECT u.id, u.nom, u.prenom, u.photo, l.date_time AS entree
        FROM users u
        JOIN logs l ON l.id=(
            SELECT id FROM logs WHERE user_id=u.id ORDER BY date_time DESC LIMIT 1
        ) WHERE l.type='entree' ORDER BY l.date_time DESC
    """)
    # Récupère les présents avec leur durée (même requête que db_payload mais on calcule la durée ici pour le rendu HTML initial)
    presents_raw = cur.fetchall()
    presents = []
    for p in presents_raw:
        ts = int(p["entree"].timestamp())                          # Timestamp Unix de l'heure d'entrée
        diff_sec = int((datetime.now() - p["entree"]).total_seconds())  # Nombre de secondes depuis l'entrée
        h, rem = divmod(max(0, diff_sec), 3600)                    # Divise par 3600 pour avoir les heures
        m = rem // 60                                              # Le reste divisé par 60 donne les minutes
        presents.append({
            "id": p["id"], "nom": p["nom"], "prenom": p["prenom"],
            "photo": p["photo"] or "",
            "entree": p["entree"].strftime("%H:%M:%S"),            # Heure d'entrée formatée
            "entree_ts": ts,                                       # Timestamp pour le JS
            "duree": f"{h}h {m:02d}min",                          # Durée formatée (ex: "2h 15min")
        })

    def one(sql):                                                  # Fonction locale pour compter
        cur.execute(sql)
        return cur.fetchone()["n"]

    stats = {
        "presents": len(presents),  # Nombre de présents = longueur de la liste
        "entrees":  one("SELECT COUNT(*) AS n FROM logs WHERE type='entree' AND DATE(date_time)=CURDATE()"),
        "sorties":  one("SELECT COUNT(*) AS n FROM logs WHERE type='sortie' AND DATE(date_time)=CURDATE()"),
        "users":    one("SELECT COUNT(*) AS n FROM users WHERE role='user'"),
        "admins":   one("SELECT COUNT(*) AS n FROM users WHERE role='admin'"),
        "logs":     one("SELECT COUNT(*) AS n FROM logs"),
    }

    archived = 0                          # Valeur par défaut si la table n'existe pas encore
    try:
        cur.execute("SELECT COUNT(*) AS n FROM logs_archive")
        archived = cur.fetchone()["n"]    # Nombre de logs archivés
    except Exception:
        pass                              # La table n'existe peut-être pas encore, on ignore l'erreur

    db_size = "—"                         # Valeur par défaut
    try:
        cur.execute("SELECT ROUND(SUM(data_length+index_length)/1024,1) AS s FROM information_schema.TABLES WHERE table_schema=%s", (config.DB_NAME,))
        r = cur.fetchone()
        db_size = f"{r['s']} Ko" if r and r["s"] else "—"  # Taille totale de la base en Ko
    except Exception:
        pass                              # Erreur d'accès à information_schema, on ignore

    cur.close()                           # Ferme le curseur
    return {
        "stats": stats, "presents": presents, "all_users": all_users,
        "top_users": top_users, "chart_hours": payload["chart"],
        "chart_7days": chart7, "init_logs": init_logs,
        "archived": archived, "db_size": db_size,
        "logs": payload["logs"],
    }


# =================================================================
# WEBSOCKET MANAGER : gère les connexions temps réel
# Un WebSocket est une connexion persistante entre le navigateur
# et le serveur (contrairement au HTTP qui est fermé après chaque requête)
# =================================================================
class WSManager:
    def __init__(self):
        self.clients: List[WebSocket] = []   # Liste de toutes les connexions WebSocket actives (un par onglet navigateur ouvert)

    async def connect(self, ws: WebSocket):
        await ws.accept()                    # Accepte la connexion WebSocket (poignée de main)
        self.clients.append(ws)              # Ajoute cette connexion à la liste
        print(f"[WS] Connexion ({len(self.clients)} client(s))")  # Log dans le terminal

    def disconnect(self, ws: WebSocket):
        if ws in self.clients:              # Si cette connexion est bien dans la liste
            self.clients.remove(ws)        # On la retire
        print(f"[WS] Déconnexion ({len(self.clients)} restant(s))")  # Log dans le terminal

    async def broadcast(self, data: dict):
        # Envoie les données à TOUS les navigateurs connectés simultanément
        msg = json.dumps(data, ensure_ascii=False)  # Convertit le dictionnaire Python en texte JSON
        dead = []                          # Liste des connexions mortes (navigateurs fermés)
        for ws in self.clients:            # Pour chaque navigateur connecté
            try:
                await ws.send_text(msg)   # Envoie le JSON au navigateur
            except Exception:
                dead.append(ws)           # Si l'envoi échoue, on marque cette connexion comme morte
        for ws in dead:
            self.disconnect(ws)           # On retire les connexions mortes de la liste


ws_manager = WSManager()          # Instance unique du gestionnaire WebSocket (partagée par toutes les routes)
_last_log_id = 0                  # ID du dernier log connu — permet de détecter les nouveaux logs
_new_log_event: asyncio.Event | None = None  # Événement asyncio déclenché quand un nouveau log est inséré (pour push immédiat)


async def ws_broadcaster():
    """Tâche de fond : push immédiat sur asyncio.Event + fallback polling 500ms."""
    global _last_log_id, _new_log_event
    _new_log_event = asyncio.Event()      # Crée l'événement (comme un interrupteur : allumé/éteint)
    await asyncio.sleep(1)                # Attend 1 seconde pour laisser le serveur démarrer complètement
    while True:                           # Boucle infinie — tourne tant que le serveur est actif
        try:
            await asyncio.wait_for(_new_log_event.wait(), timeout=config.WS_CHECK_INTERVAL)
            # Attend que l'événement soit déclenché (nouveau scan) OU que 500ms s'écoulent (fallback)
            _new_log_event.clear()        # Remet l'événement à l'état "éteint"
        except asyncio.TimeoutError:
            pass                          # Timeout normal (500ms écoulées sans nouveau log) — on continue

        if not ws_manager.clients:        # Si aucun navigateur n'est connecté
            continue                      # Inutile de faire des requêtes SQL — on passe à l'itération suivante

        try:
            db = await asyncio.to_thread(db_connect)  # Ouvre une connexion MySQL dans un thread séparé (pour ne pas bloquer asyncio)
            cur = db.cursor()
            cur.execute("SELECT COALESCE(MAX(id),0) AS m FROM logs")  # Récupère l'ID maximum des logs (COALESCE retourne 0 si la table est vide)
            max_id = cur.fetchone()[0]    # L'ID maximum actuel
            cur.close()
            if max_id > _last_log_id:     # Si un nouveau log a été inséré depuis la dernière vérification
                _last_log_id = max_id     # On mémorise ce nouvel ID comme le dernier connu
                payload = await asyncio.to_thread(db_payload, db)  # Construit le JSON complet dans un thread séparé
                db.close()
                await ws_manager.broadcast(payload)  # Envoie le JSON à tous les navigateurs connectés
                print(f"[WS] Push log #{max_id} → {len(ws_manager.clients)} client(s)")  # Log terminal
            else:
                db.close()                # Pas de nouveau log — on ferme la connexion sans rien faire
        except Exception as e:
            print(f"[WS] Erreur BD : {e}")  # En cas d'erreur MySQL, on affiche et on continue


@app.on_event("startup")
async def startup():
    # S'exécute une seule fois au démarrage du serveur
    try:
        db = db_connect()
        cur = db.cursor()
        cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS photo VARCHAR(255) DEFAULT NULL")  # Ajoute la colonne photo si elle n'existe pas encore
        db.commit()
        cur.close()
        db.close()
        print("[DB] Colonne photo OK")     # Confirmation dans le terminal
    except Exception as e:
        print(f"[DB] Migration photo : {e}")  # Si la colonne existe déjà ou autre erreur, on continue
    asyncio.create_task(ws_broadcaster())  # Lance la tâche WebSocket en arrière-plan
    print(f"\n{'='*50}")
    print(f"  SANITECH v11 — Serveur Python")
    print(f"  Admin : http://localhost:{config.SERVER_PORT}/")
    print(f"  API   : http://localhost:{config.SERVER_PORT}/api/log")
    print(f"  WS    : ws://localhost:{config.SERVER_PORT}/ws")
    print(f"{'='*50}\n")


# =================================================================
# ROUTES : chaque @app.get / @app.post définit une URL accessible
# =================================================================

@app.get("/", response_class=RedirectResponse)
async def root():
    return RedirectResponse(url="/admin")  # Redirige http://localhost/ vers http://localhost/admin


@app.get("/admin", response_class=HTMLResponse)
async def admin_get(request: Request, df: str = "", dt: str = "", tab: str = ""):
    # Affiche la page admin (GET = lecture seule, pas de modification)
    # df/dt = filtres de date (date from / date to), tab = onglet actif
    session = request.session                  # Récupère les données de session (admin connecté ou non)
    logged_in = bool(session.get("admin_id"))  # True si un admin est connecté, False sinon
    error = session.pop("error", "")           # Récupère et supprime le message d'erreur de la session
    toast = session.pop("toast", "")           # Récupère et supprime le message de notification
    toast_type = session.pop("toast_type", "success")  # Type de notification ("success" ou "error")

    ctx = {
        "request": request,              # Obligatoire pour Jinja2 avec FastAPI
        "logged_in": logged_in,          # L'admin est-il connecté ?
        "error": error,                  # Message d'erreur à afficher (ex: "Identifiants incorrects")
        "toast": toast,                  # Notification à afficher (ex: "Utilisateur ajouté")
        "toast_type": toast_type,        # Couleur de la notification (vert ou rouge)
        "admin_nom": session.get("admin_nom", ""),  # Nom de l'admin connecté (pour l'affichage dans le header)
        "session_lifetime": config.SESSION_LIFETIME,  # Durée de session (pour le compte à rebours JS)
        "df": df, "dt": dt,              # Filtres de date transmis au template
        "now": datetime.now().strftime("%H:%M:%S"),  # Heure actuelle (affichée dans la barre de rafraîchissement)
        "today": datetime.now().strftime("%Y-%m-%d"),  # Date d'aujourd'hui (pour limiter le sélecteur de dates)
        # Valeurs par défaut si non connecté (évite les erreurs Jinja2)
        "init_logs": [], "chart_hours": [], "chart_7days": [], "all_users": [],
        "presents": [], "logs": [], "stats": {},
        "top_users": [], "archived": 0, "db_size": "—",
        "current_admin_id": session.get("admin_id"),  # ID de l'admin connecté (pour empêcher de se supprimer soi-même)
    }

    if logged_in:                         # On charge les données seulement si l'admin est connecté
        try:
            db = db_connect()             # Ouvre la connexion MySQL
            data = db_initial_data(db)    # Charge toutes les données initiales (stats, users, logs...)

            if df or dt:                  # Si un filtre de date est actif
                cur = db.cursor(dictionary=True)
                if df and dt:             # Filtre entre deux dates
                    cur.execute("SELECT l.id,l.type,l.date_time,u.id AS user_id,u.nom,u.prenom,u.photo FROM logs l JOIN users u ON u.id=l.user_id WHERE DATE(l.date_time) BETWEEN %s AND %s ORDER BY l.date_time DESC LIMIT 200", (df, dt))
                elif df:                  # Filtre depuis une date
                    cur.execute("SELECT l.id,l.type,l.date_time,u.id AS user_id,u.nom,u.prenom,u.photo FROM logs l JOIN users u ON u.id=l.user_id WHERE DATE(l.date_time)>=%s ORDER BY l.date_time DESC LIMIT 200", (df,))
                else:                     # Filtre jusqu'à une date
                    cur.execute("SELECT l.id,l.type,l.date_time,u.id AS user_id,u.nom,u.prenom,u.photo FROM logs l JOIN users u ON u.id=l.user_id WHERE DATE(l.date_time)<=%s ORDER BY l.date_time DESC LIMIT 200", (dt,))
                rows = cur.fetchall()
                data["logs"] = [{"id": r["id"], "type": r["type"], "user_id": r["user_id"], "nom": r["nom"], "prenom": r["prenom"], "photo": r["photo"] or "", "datetime": r["date_time"].strftime("%d/%m/%Y %H:%M:%S")} for r in rows]
                # Reformate chaque ligne en dictionnaire propre avec la date formatée
                data["init_logs"] = [{"id": l["id"], "type": l["type"]} for l in data["logs"]]  # Version simplifiée pour le JS
                cur.close()
                ctx["filter_count"] = len(data["logs"])  # Nombre de résultats filtrés (affiché dans l'UI)

            db.close()                    # Ferme la connexion MySQL
            ctx.update(data)              # Fusionne les données chargées dans le contexte du template
        except Exception as e:
            ctx["db_error"] = str(e)      # En cas d'erreur MySQL, on la transmet au template pour l'afficher

    return templates.TemplateResponse("admin.html", ctx)  # Génère et renvoie la page HTML avec toutes les données


@app.post("/login")
async def login_post(request: Request, nom: str = Form(""), pass_: str = Form("", alias="pass")):
    # Traite le formulaire de connexion (POST = envoi de données)
    # alias="pass" car "pass" est un mot réservé Python
    if not nom or not pass_:              # Si un des champs est vide
        request.session["error"] = "Remplissez tous les champs."
        return RedirectResponse(url="/admin", status_code=303)  # Redirige vers la page de login avec l'erreur
    try:
        db = db_connect()
        cur = db.cursor(dictionary=True)
        cur.execute("SELECT * FROM users WHERE nom=%s AND role='admin'", (nom,))  # Cherche l'admin par nom
        admin = cur.fetchone()            # Récupère l'enregistrement (ou None si pas trouvé)
        cur.close()
        db.close()
    except Exception as e:
        request.session["error"] = f"Erreur BD : {e}"
        return RedirectResponse(url="/admin", status_code=303)

    ok = False                            # Par défaut, l'authentification échoue
    if admin and admin["password"]:       # Si l'admin existe et a un mot de passe
        stored = admin["password"]
        if stored.startswith("$2"):       # Mot de passe hashé en bcrypt
            stored_b = stored.replace("$2y$", "$2b$")
            try:
                ok = pwd_verify(pass_, stored)  # Vérifie le mot de passe saisi contre le hash stocké
            except Exception:
                ok = False
        else:                             # Mot de passe en clair (ancien compte)
            if stored == pass_:           # Comparaison directe
                ok = True
                new_hash = pwd_hash(pass_)  # On hache immédiatement le mot de passe
                try:
                    db2 = db_connect()
                    db2.cursor().execute("UPDATE users SET password=%s WHERE id=%s", (new_hash, admin["id"]))  # Met à jour avec le hash bcrypt
                    db2.commit()
                    db2.close()
                except Exception:
                    pass                  # Si la mise à jour échoue, ce n'est pas bloquant (sera retenté à la prochaine connexion)

    if ok:                                # Authentification réussie
        request.session["admin_id"]  = admin["id"]    # Stocke l'ID de l'admin dans la session
        request.session["admin_nom"] = admin["nom"]   # Stocke le nom pour l'affichage
        return RedirectResponse(url="/admin", status_code=303)  # Redirige vers l'interface admin
    else:
        request.session["error"] = "Identifiants incorrects."
        return RedirectResponse(url="/admin", status_code=303)  # Retourne à la page de login avec erreur


@app.get("/logout")
async def logout(request: Request):
    request.session.clear()               # Supprime toutes les données de session (déconnecte l'admin)
    return RedirectResponse(url="/admin", status_code=303)  # Redirige vers la page de login


@app.get("/api/user/{user_id}")
async def api_user_profile(request: Request, user_id: int):
    # Route pour récupérer les infos d'un utilisateur (utilisée pour afficher sa fiche)
    if not request.session.get("admin_id"):  # Vérifie que l'admin est connecté
        return JSONResponse({"success": False, "message": "Non autorisé"}, status_code=403)
    try:
        db = db_connect()
        cur = db.cursor(dictionary=True)
        cur.execute("SELECT id, nom, prenom, photo FROM users WHERE id=%s", (user_id,))  # Cherche l'utilisateur
        user = cur.fetchone()
        cur.close()
        db.close()
        if user:
            return JSONResponse({
                "success": True,
                "id": user["id"], "nom": user["nom"], "prenom": user["prenom"],
                "photo": user["photo"] or ""  # Chaîne vide si pas de photo
            })
        else:
            return JSONResponse({"success": False, "message": "Utilisateur non trouvé"})
    except Exception as e:
        return JSONResponse({"success": False, "message": str(e)})


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    # Endpoint WebSocket : le navigateur se connecte ici pour recevoir les mises à jour en temps réel
    await ws_manager.connect(ws)          # Accepte et enregistre la connexion
    try:
        db = await asyncio.to_thread(db_connect)         # Ouvre la BD dans un thread séparé
        payload = await asyncio.to_thread(db_payload, db)  # Construit le payload initial
        db.close()
        await ws.send_text(json.dumps(payload, ensure_ascii=False))  # Envoie l'état actuel immédiatement au navigateur
    except Exception as e:
        print(f"[WS] Erreur envoi initial : {e}")

    try:
        while True:                        # Attend les messages du navigateur
            msg = await ws.receive_text()  # Bloque jusqu'à recevoir un message (ou une déconnexion)
            if msg == "ping":              # Le navigateur envoie "ping" pour vérifier la connexion
                try:
                    db = await asyncio.to_thread(db_connect)
                    payload = await asyncio.to_thread(db_payload, db)
                    db.close()
                    await ws.send_text(json.dumps(payload, ensure_ascii=False))  # Répond avec les données actuelles
                except Exception:
                    pass
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)         # Le navigateur s'est déconnecté (onglet fermé, etc.)


@app.get("/api/dashboard")
async def api_dashboard(request: Request):
    # Fallback polling : si le WebSocket échoue, le navigateur appelle cette route toutes les secondes
    if not request.session.get("admin_id"):  # Vérifie la session
        return JSONResponse({"error": "non autorise"}, status_code=403)
    try:
        db = db_connect()
        data = db_payload(db)             # Construit le même payload que le WebSocket
        db.close()
        return JSONResponse(data)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.post("/api/log")
async def api_log(request: Request):
    # Route appelée par scanner.py après chaque scan QR
    # Insère un log (entrée ou sortie) en base de données
    try:
        body = await request.json()       # Lit le corps JSON de la requête POST
    except Exception:
        return JSONResponse({"error": "JSON invalide"}, status_code=400)

    user_id = body.get("user_id")         # ID de l'utilisateur scanné
    action  = body.get("action", "entree")  # "entree" ou "sortie"

    if not user_id:
        return JSONResponse({"error": "user_id manquant"}, status_code=400)
    if action not in ("entree", "sortie"):
        return JSONResponse({"error": "action invalide"}, status_code=400)

    try:
        db = db_connect()
        cur = db.cursor(dictionary=True)
        cur.execute("SELECT id, nom, prenom FROM users WHERE id=%s", (int(user_id),))  # Vérifie que l'ID existe en base
        user = cur.fetchone()
        if not user:                      # Si l'ID n'existe pas
            cur.close(); db.close()
            return JSONResponse({"error": f"ID {user_id} introuvable"}, status_code=404)  # 404 = non trouvé

        cur.execute("INSERT INTO logs (user_id, type) VALUES (%s, %s)", (user["id"], action))  # Insère le log
        db.commit()                       # Valide l'insertion en base (sans commit, les données seraient perdues)
        if _new_log_event:
            _new_log_event.set()          # Déclenche l'événement : le ws_broadcaster va pousser la mise à jour immédiatement

        label = "Entrée" if action == "entree" else "Sortie"
        msg   = f"{label} enregistrée pour {user['prenom']} {user['nom']}"
        print(f"[API] {msg}")             # Affiche dans le terminal du serveur

        cur.close(); db.close()
        return JSONResponse({
            "success": True, "message": msg,
            "nom": user["nom"], "prenom": user["prenom"], "action": action,
        })
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.post("/api/users/photo")
async def users_photo(
    request: Request,
    user_id: int = Form(0),       # ID de l'utilisateur dont on change la photo
    photo: UploadFile = File(...),  # Fichier image uploadé (... = obligatoire)
):
    if not request.session.get("admin_id"):
        return JSONResponse({"success": False, "message": "Non autorisé"}, status_code=403)
    if not user_id:
        return JSONResponse({"success": False, "message": "user_id manquant"})
    ext = _os.path.splitext(photo.filename)[1].lower()  # Récupère l'extension du fichier (.jpg, .png...)
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):   # Vérifie que c'est bien une image
        return JSONResponse({"success": False, "message": "Format accepté : jpg, png, webp"})
    filename = f"{user_id}.jpg"                          # Nom du fichier : ID de l'utilisateur + .jpg (simplifie la gestion)
    filepath = _os.path.join(PHOTOS_DIR, filename)       # Chemin complet : assets/photos/32.jpg par exemple
    with open(filepath, "wb") as buf:
        shutil.copyfileobj(photo.file, buf)              # Copie le fichier uploadé vers le dossier photos
    try:
        db = db_connect()
        cur = db.cursor()
        cur.execute("UPDATE users SET photo=%s WHERE id=%s", (filename, user_id))  # Enregistre le nom du fichier en base
        db.commit(); cur.close(); db.close()
        return JSONResponse({"success": True, "message": "Photo mise à jour", "photo": filename})
    except Exception as e:
        return JSONResponse({"success": False, "message": str(e)})


@app.post("/api/users/photo/delete")
async def users_photo_delete(request: Request, user_id: int = Form(0)):
    # Supprime la photo d'un utilisateur (fichier + entrée en base)
    if not request.session.get("admin_id"):
        return JSONResponse({"success": False, "message": "Non autorisé"}, status_code=403)
    try:
        db = db_connect()
        cur = db.cursor()
        cur.execute("UPDATE users SET photo=NULL WHERE id=%s", (user_id,))  # Met photo à NULL en base
        db.commit(); cur.close(); db.close()
        for ext in (".jpg", ".jpeg", ".png", ".webp"):   # On cherche tous les formats possibles
            p = _os.path.join(PHOTOS_DIR, f"{user_id}{ext}")
            if _os.path.exists(p):
                _os.remove(p)                            # Supprime le fichier si il existe
        return JSONResponse({"success": True, "message": "Photo supprimée"})
    except Exception as e:
        return JSONResponse({"success": False, "message": str(e)})


@app.post("/api/users/add")
async def users_add(
    request: Request,
    new_nom: str = Form(""), new_prenom: str = Form(""),
    new_role: str = Form("user"), new_password: str = Form(""),
    new_custom_id: str = Form(""),  # ID personnalisé (optionnel)
):
    if not request.session.get("admin_id"):
        return JSONResponse({"success": False, "message": "Non autorisé"}, status_code=403)
    if not new_nom or not new_prenom:
        return JSONResponse({"success": False, "message": "Nom et prénom obligatoires"})
    role = "admin" if new_role == "admin" else "user"  # Valide le rôle (évite les injections)
    try:
        db = db_connect()
        cur = db.cursor()
        cur.execute("SELECT id FROM users")               # Récupère tous les IDs existants
        existing = [r[0] for r in cur.fetchall()]         # Liste des IDs déjà pris
        cid = int(new_custom_id) if new_custom_id.isdigit() else 0  # Convertit l'ID personnalisé si valide
        if 1 <= cid <= 100 and cid not in existing:       # Si l'ID personnalisé est valide et disponible
            new_id = cid                                  # On l'utilise
        else:
            avail = [i for i in range(1, 101) if i not in existing]  # IDs disponibles entre 1 et 100
            if not avail:
                return JSONResponse({"success": False, "message": "Aucun ID dispo (1-100 pleins)"})
            import random
            new_id = random.choice(avail)                 # Choisit un ID aléatoire parmi les disponibles
        hp = None                                         # Pas de mot de passe par défaut
        if role == "admin" and new_password:
            hp = pwd_hash(new_password)                   # Hash le mot de passe seulement pour les admins
        cur.execute("INSERT INTO users (id,nom,prenom,role,password) VALUES (%s,%s,%s,%s,%s)",
                    (new_id, new_nom, new_prenom, role, hp))  # Insère le nouvel utilisateur
        db.commit()
        cur.close(); db.close()
        return JSONResponse({"success": True, "message": f"{new_prenom} {new_nom} ajouté — ID : {new_id}"})
    except Exception as e:
        return JSONResponse({"success": False, "message": str(e)})


@app.post("/api/users/edit")
async def users_edit(
    request: Request,
    edit_id: int = Form(0), edit_nom: str = Form(""), edit_prenom: str = Form(""),
):
    # Modifie uniquement le nom et prénom (pas le rôle ni le mot de passe pour des raisons de sécurité)
    if not request.session.get("admin_id"):
        return JSONResponse({"success": False, "message": "Non autorisé"}, status_code=403)
    if not edit_id or not edit_nom or not edit_prenom:
        return JSONResponse({"success": False, "message": "Données manquantes"})
    try:
        db = db_connect()
        cur = db.cursor()
        cur.execute("UPDATE users SET nom=%s, prenom=%s WHERE id=%s", (edit_nom, edit_prenom, edit_id))
        db.commit()
        cur.close(); db.close()
        return JSONResponse({"success": True, "message": f"Utilisateur #{edit_id} mis à jour"})
    except Exception as e:
        return JSONResponse({"success": False, "message": str(e)})


@app.post("/api/users/delete")
async def users_delete(request: Request, delete_id: int = Form(0)):
    if not request.session.get("admin_id"):
        return JSONResponse({"success": False, "message": "Non autorisé"}, status_code=403)
    if delete_id == request.session.get("admin_id"):  # Empêche l'admin de se supprimer lui-même
        return JSONResponse({"success": False, "message": "Impossible de supprimer votre propre compte"})
    try:
        db = db_connect()
        cur = db.cursor()
        cur.execute("DELETE FROM users WHERE id=%s", (delete_id,))  # Supprime l'utilisateur (CASCADE supprime aussi ses logs)
        db.commit()
        cur.close(); db.close()
        for ext in (".jpg", ".jpeg", ".png", ".webp"):   # Supprime aussi la photo si elle existe
            p = _os.path.join(PHOTOS_DIR, f"{delete_id}{ext}")
            if _os.path.exists(p):
                _os.remove(p)
        return JSONResponse({"success": True, "message": f"Utilisateur #{delete_id} supprimé"})
    except Exception as e:
        return JSONResponse({"success": False, "message": str(e)})


@app.post("/api/logs/delete")
async def logs_delete(request: Request, scope: str = Form("all")):
    # Supprime les logs : soit ceux d'aujourd'hui, soit tous
    if not request.session.get("admin_id"):
        return JSONResponse({"success": False, "message": "Non autorisé"}, status_code=403)
    try:
        db = db_connect()
        cur = db.cursor()
        if scope == "today":
            cur.execute("DELETE FROM logs WHERE DATE(date_time)=CURDATE()")  # Seulement les logs d'aujourd'hui
            msg = "Logs d'aujourd'hui supprimés"
        else:
            cur.execute("DELETE FROM logs")  # Tous les logs (irréversible !)
            msg = "Historique effacé"
        db.commit()
        cur.close(); db.close()
        return JSONResponse({"success": True, "message": msg})
    except Exception as e:
        return JSONResponse({"success": False, "message": str(e)})


@app.post("/api/logs/archive")
async def logs_archive(request: Request):
    # Archive les logs de plus de 10 jours dans la table logs_archive
    # Libère de la place dans la table logs sans perdre l'historique
    if not request.session.get("admin_id"):
        return JSONResponse({"success": False, "message": "Non autorisé"}, status_code=403)
    try:
        db = db_connect()
        cur = db.cursor()
        from datetime import timedelta
        cutoff = (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d")  # Date limite : il y a 10 jours
        cur.execute("""
            CREATE TABLE IF NOT EXISTS logs_archive (
                id INT UNSIGNED NOT NULL, user_id INT UNSIGNED NOT NULL,
                type ENUM('entree','sortie') NOT NULL, date_time DATETIME NOT NULL,
                archived_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                nom VARCHAR(100) NOT NULL DEFAULT '', prenom VARCHAR(100) NOT NULL DEFAULT '',
                PRIMARY KEY (id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)
        # Crée la table d'archive si elle n'existe pas encore
        cur.execute("""
            INSERT IGNORE INTO logs_archive (id,user_id,type,date_time,nom,prenom)
            SELECT l.id,l.user_id,l.type,l.date_time,
                   COALESCE(u.nom,'?'),COALESCE(u.prenom,'?')
            FROM logs l LEFT JOIN users u ON u.id=l.user_id
            WHERE DATE(l.date_time)<%s
        """, (cutoff,))
        # Copie les anciens logs dans la table d'archive avec les noms dénormalisés
        # (IGNORE évite les doublons si la commande est relancée plusieurs fois)
        count = cur.rowcount                               # Nombre de lignes copiées
        cur.execute("DELETE FROM logs WHERE DATE(date_time)<%s", (cutoff,))  # Supprime les originaux maintenant archivés
        db.commit()
        cur.close(); db.close()
        if count == 0:
            return JSONResponse({"success": True, "message": "Aucun log à archiver (tous < 10 jours)"})
        return JSONResponse({"success": True, "message": f"{count} log(s) archivé(s) (avant le {cutoff})"})
    except Exception as e:
        return JSONResponse({"success": False, "message": str(e)})


@app.post("/api/password/change")
async def password_change(
    request: Request,
    current_pass: str = Form(""), new_pass: str = Form(""), confirm_pass: str = Form(""),
):
    # Permet à l'admin connecté de changer son propre mot de passe
    if not request.session.get("admin_id"):
        return JSONResponse({"success": False, "message": "Non autorisé"}, status_code=403)
    try:
        db = db_connect()
        cur = db.cursor(dictionary=True)
        cur.execute("SELECT password FROM users WHERE id=%s", (request.session["admin_id"],))  # Récupère le hash actuel
        row = cur.fetchone()
        cur.close(); db.close()
    except Exception as e:
        return JSONResponse({"success": False, "message": str(e)})

    if not row:
        return JSONResponse({"success": False, "message": "Compte introuvable"})

    stored = row["password"] or ""
    c_ok = False
    if stored.startswith("$2"):            # Mot de passe hashé
        try:
            c_ok = pwd_verify(current_pass, stored)  # Vérifie l'ancien mot de passe
        except Exception:
            c_ok = False
    else:
        c_ok = (stored == current_pass)    # Ancien compte en clair

    if not c_ok:
        return JSONResponse({"success": False, "message": "Mot de passe actuel incorrect"})
    if not new_pass:
        return JSONResponse({"success": False, "message": "Nouveau mot de passe vide"})
    if new_pass != confirm_pass:           # Les deux champs "nouveau" et "confirmer" doivent être identiques
        return JSONResponse({"success": False, "message": "Les mots de passe ne correspondent pas"})

    try:
        h = pwd_hash(new_pass)             # Hache le nouveau mot de passe
        db = db_connect()
        cur = db.cursor()
        cur.execute("UPDATE users SET password=%s WHERE id=%s", (h, request.session["admin_id"]))  # Sauvegarde le nouveau hash
        db.commit()
        cur.close(); db.close()
        return JSONResponse({"success": True, "message": "Mot de passe mis à jour (bcrypt)"})
    except Exception as e:
        return JSONResponse({"success": False, "message": str(e)})


# =================================================================
# POINT D'ENTRÉE : lance le serveur quand on fait "python server.py"
# =================================================================
if __name__ == "__main__":
    print("[SANITECH] Démarrage du serveur...")
    try:
        uvicorn.run(
            app,                           # L'application FastAPI à lancer
            host=config.SERVER_HOST,       # Adresse d'écoute (0.0.0.0 = toutes les interfaces réseau)
            port=config.SERVER_PORT,       # Port d'écoute (80 par défaut)
            log_level="warning",           # Niveau de log uvicorn (warning = affiche seulement les erreurs importantes)
        )
    except PermissionError:
        print(f"\n[ERREUR] Port {config.SERVER_PORT} refusé.")
        print("Solution 1 : Lancez CMD en administrateur")  # Windows exige les droits admin pour le port 80
        print("Solution 2 : Changez SERVER_PORT=8080 dans config.py")
        sys.exit(1)                        # Quitte le programme avec le code d'erreur 1
    except Exception as e:
        print(f"\n[ERREUR] {e}")
        sys.exit(1)