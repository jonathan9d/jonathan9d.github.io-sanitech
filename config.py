# ================================================================
#  SANITECH — Configuration Python
# ================================================================

# ── Base de données MySQL ─────────────────────────────────────────
DB_HOST = "127.0.0.1"
DB_PORT = 3306
DB_NAME = "sanitech"   # CONFIGURER : nom de votre base
DB_USER = "root"       # CONFIGURER : XAMPP = root
DB_PASS = ""           # CONFIGURER : XAMPP = vide par défaut

# ── Serveur ───────────────────────────────────────────────────────
SERVER_HOST = "0.0.0.0"
SERVER_PORT = 80        # Port 80 = http://localhost/ sans numéro de port
                        # Si erreur "accès refusé", changez en 8080
                        # et mettez PHP_LOG_URL = "http://localhost:8080/..."
                        # dans scanner.py

# ── Session ───────────────────────────────────────────────────────
SESSION_LIFETIME = 900          # secondes avant déconnexion (900 = 15 min)
SESSION_SECRET   = "sanitech_secret_key_change_me_2024"

# ── WebSocket ─────────────────────────────────────────────────────
WS_CHECK_INTERVAL = 0.5        # secondes entre chaque vérification BD
