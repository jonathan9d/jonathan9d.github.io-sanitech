# ╔══════════════════════════════════════════════════════════════════╗
# ║  SANITECH — scanner.py                                          ║
# ║  Ce fichier lit la caméra ESP32, détecte les QR codes et        ║
# ║  envoie les scans au serveur Python (server.py)                 ║
# ╚══════════════════════════════════════════════════════════════════╝

# --- IMPORTS : on charge les bibliothèques dont on a besoin -------

import cv2                        # OpenCV : traitement d'image et affichage fenêtre
import numpy as np                # NumPy : manipulation des tableaux de pixels
import requests                   # Requests : envoyer des requêtes HTTP (vers ESP32 et server.py)
import time                       # Time : gérer les délais et l'horloge
import threading                  # Threading : lancer des tâches en parallèle (ex: flash LED)
from pyzbar.pyzbar import decode  # Pyzbar : détecter et décoder les QR codes dans une image

# --- CONFIGURATION : adresses IP et URLs -------------------------

ESP_IP        = "192.168.4.1"                    # Adresse IP de la caméra ESP32 sur le réseau WiFi SANITECH
CAPTURE_URL   = f"http://{ESP_IP}/capture"       # URL pour télécharger une photo JPEG de la caméra
ESP_QR_URL    = f"http://{ESP_IP}/qr"            # URL pour signaler un scan à l'ESP32 (bascule entrée/sortie)
ESP_FLASH_URL = f"http://{ESP_IP}/flash"         # URL pour allumer ou éteindre le flash LED de l'ESP32
PHP_LOG_URL   = "http://localhost/api/log"        # URL du serveur Python pour enregistrer le scan en base de données

# --- RÉGLAGES du scanner ------------------------------------------

COOLDOWN_SEC   = 3     # Délai minimum en secondes entre deux scans du même ID (évite les doublons)
TARGET_FPS     = 15    # Nombre maximum d'images par seconde (évite de surcharger l'ESP32)
FLASH_DURATION = 0.6   # Durée du flash LED en secondes (0.6s si utilisateur connu, 0.2s si inconnu)

# --- MÉMOIRE des derniers scans ----------------------------------

last_scan: dict[int, float] = {}  # Dictionnaire qui mémorise l'heure du dernier scan pour chaque ID

# =================================================================
# FONCTION : fetch_frame
# Télécharge une image JPEG depuis la caméra ESP32
# Retourne l'image sous forme de tableau NumPy, ou None si erreur
# =================================================================
def fetch_frame() -> np.ndarray | None:
    try:                                                              # On essaie de télécharger l'image
        r = requests.get(CAPTURE_URL, timeout=3)                     # Requête HTTP GET vers l'ESP32, timeout 3 secondes
        if r.status_code != 200:                                     # Si la réponse n'est pas "200 OK"
            return None                                              # On retourne None (échec)
        buf = np.frombuffer(r.content, dtype=np.uint8)               # On convertit les octets reçus en tableau NumPy
        return cv2.imdecode(buf, cv2.IMREAD_COLOR)                   # On décode le JPEG en image couleur exploitable par OpenCV
    except requests.RequestException:                                # Si une erreur réseau se produit (timeout, connexion refusée...)
        return None                                                  # On retourne None sans planter le programme

# =================================================================
# FONCTION : trigger_flash
# Allume le flash LED de l'ESP32 pendant une durée donnée
# S'exécute dans un thread séparé pour ne pas bloquer le scanner
# =================================================================
def trigger_flash(duration: float = FLASH_DURATION) -> None:
    def _run():                                                       # Fonction interne qui sera exécutée dans le thread
        try:
            requests.get(ESP_FLASH_URL, params={"state": "on"},  timeout=2)  # Envoie "allume le flash" à l'ESP32
            time.sleep(duration)                                              # Attend la durée voulue (ex: 0.6 secondes)
            requests.get(ESP_FLASH_URL, params={"state": "off"}, timeout=2)  # Envoie "éteins le flash" à l'ESP32
        except requests.RequestException as e:                                # Si l'ESP32 ne répond pas
            print(f"[FLASH] Erreur : {e}")                                   # On affiche l'erreur dans le terminal
    threading.Thread(target=_run, daemon=True).start()               # On lance _run() dans un thread séparé (daemon=True = s'arrête avec le programme)

# =================================================================
# FONCTION : notify_esp
# Signale à l'ESP32 qu'un QR code a été détecté
# L'ESP32 bascule l'état entrée/sortie et retourne l'action choisie
# =================================================================
def notify_esp(user_id: int) -> dict | None:
    try:
        r = requests.get(ESP_QR_URL, params={"id": user_id}, timeout=3)  # GET /qr?id=XX vers l'ESP32
        if r.status_code == 200:                                          # Si l'ESP32 répond correctement
            return r.json()                                               # On retourne la réponse JSON (contient "action": "entree" ou "sortie")
    except requests.RequestException as e:                                # Si l'ESP32 ne répond pas
        print(f"[ERREUR ESP] {e}")                                        # On affiche l'erreur
    return None                                                           # Retourne None en cas d'échec

# =================================================================
# FONCTION : notify_php (nom historique, appelle maintenant server.py)
# Envoie le scan au serveur Python pour l'enregistrer en base MySQL
# Retourne : (succès, message, nom complet de l'utilisateur)
# =================================================================
def notify_php(user_id: int, action: str) -> tuple[bool, str, str]:
    try:
        r = requests.post(PHP_LOG_URL, json={"user_id": user_id, "action": action}, timeout=3)  # POST JSON vers server.py
        data = {}                                                                                 # Dictionnaire vide pour stocker la réponse
        try:
            data = r.json()                                                                      # On essaie de décoder la réponse JSON
        except Exception:
            pass                                                                                 # Si la réponse n'est pas du JSON valide, on continue avec data={}

        if r.status_code == 200:                                         # Si le serveur a bien enregistré le log
            msg      = data.get("message", "OK")                         # On récupère le message de confirmation
            nom      = data.get("nom",    "")                            # On récupère le nom de famille
            prenom   = data.get("prenom", "")                            # On récupère le prénom
            fullname = f"{prenom} {nom}".strip() if (nom or prenom) else ""  # On assemble le nom complet
            print(f"[PHP]   {msg}")                                      # On affiche la confirmation dans le terminal
            return True, msg, fullname                                   # Retourne : succès=True, message, nom complet

        elif r.status_code == 404:                                       # Si le serveur dit que l'ID n'existe pas en base
            msg = data.get("error", f"ID {user_id} inconnu en base")    # On récupère le message d'erreur
            print(f"[AVERT] {msg}")                                      # On affiche un avertissement
            return False, msg, ""                                        # Retourne : succès=False, message, pas de nom

        else:                                                            # Autre code d'erreur HTTP (500, etc.)
            msg = f"Erreur PHP {r.status_code}"                          # On construit un message d'erreur
            print(f"[ERREUR PHP] {msg}")                                 # On l'affiche
            return False, msg, ""                                        # Retourne : succès=False

    except requests.exceptions.ConnectionError:                          # Si server.py n'est pas lancé ou injoignable
        msg = "Serveur inaccessible"                                     # Message d'erreur clair
        print(f"[ERREUR] {msg}")                                         # Affichage dans le terminal
        return False, msg, ""                                            # Retourne : succès=False
    except requests.RequestException as e:                               # Toute autre erreur réseau
        print(f"[ERREUR] {e}")                                           # Affichage de l'erreur
        return False, f"Erreur reseau : {e}", ""                         # Retourne : succès=False

# =================================================================
# FONCTION : process_qr
# Traite un QR code détecté : vérifie le cooldown, contacte l'ESP32
# et server.py, gère le flash et prépare le texte à afficher
# =================================================================
def process_qr(user_id: int) -> tuple[str, tuple[int, int, int]]:
    now = time.time()                                                    # Heure actuelle en secondes (timestamp Unix)
    if user_id in last_scan and (now - last_scan[user_id]) < COOLDOWN_SEC:  # Si ce même ID a été scanné il y a moins de 3 secondes
        return "", (100, 100, 100)                                       # On ignore le scan (gris, texte vide)
    last_scan[user_id] = now                                             # On mémorise l'heure de ce scan pour cet ID

    esp_result = notify_esp(user_id)                                     # On notifie l'ESP32 et on récupère l'action (entree/sortie)
    if esp_result is None:                                               # Si l'ESP32 n'a pas répondu
        msg = f"ID {user_id} - ESP sans reponse"                        # Message d'erreur
        print(f"[ERREUR] {msg}")                                         # Affichage dans le terminal
        return msg, (0, 0, 200)                                          # Texte rouge (BGR: 0,0,200) dans la fenêtre

    action = esp_result.get("action", "entree")                         # On récupère "entree" ou "sortie" depuis la réponse de l'ESP32
    label  = "ENTREE" if action == "entree" else "SORTIE"               # Version majuscules pour l'affichage

    ok, php_msg, fullname = notify_php(user_id, action)                  # On envoie le log au serveur Python

    print(f"\n{'='*44}")                                                 # Ligne de séparation dans le terminal
    print(f"[SANITECH] User ID  : {user_id}")                           # Affiche l'ID scanné
    if fullname:                                                         # Si on a récupéré le nom complet
        print(f"[SANITECH] Nom      : {fullname}")                      # On l'affiche
    print(f"[SANITECH] Action   : {label}")                             # Affiche ENTREE ou SORTIE
    print(f"[SANITECH] PHP      : {'OK' if ok else 'ECHEC - ' + php_msg}")  # Affiche le résultat de l'enregistrement
    print(f"{'='*44}\n")                                                # Ligne de séparation

    if not ok:                                                           # Si l'enregistrement a échoué (ID inconnu, serveur inaccessible...)
        trigger_flash(0.2)                                               # Flash court (0.2s) pour signaler l'échec
        return f"ID {user_id} - Utilisateur inconnu", (0, 0, 220)       # Texte rouge dans la fenêtre OpenCV

    trigger_flash(FLASH_DURATION)                                        # Flash normal (0.6s) pour signaler le succès
    display_name = fullname if fullname else f"ID {user_id}"            # Nom complet si disponible, sinon l'ID
    color = (0, 210, 0) if action == "entree" else (0, 100, 255)        # Vert pour entrée, orange pour sortie (format BGR)
    return f"{display_name} => {label}", color                          # Retourne le texte et la couleur à afficher

# =================================================================
# FONCTION PRINCIPALE : main
# Boucle principale du scanner : capture les images, détecte les
# QR codes et affiche le résultat dans une fenêtre OpenCV
# =================================================================
def main():
    print("[SANITECH] Demarrage du scanner QR...")                       # Message de démarrage dans le terminal
    print(f"  Frames  : {CAPTURE_URL}")                                  # Affiche l'URL de la caméra
    print(f"  QR ESP  : {ESP_QR_URL}")                                   # Affiche l'URL de notification ESP
    print(f"  API URL : {PHP_LOG_URL}")                                  # Affiche l'URL du serveur Python
    print("  Appuyez sur Echap pour quitter.\n")                        # Instruction pour quitter

    test = fetch_frame()                                                 # On essaie de télécharger une première image pour tester la connexion
    if test is None:                                                     # Si on n'a pas pu se connecter à l'ESP32
        print("[ERREUR] Impossible de joindre l'ESP32-CAM.")             # Message d'erreur clair
        print("         Verifiez que vous etes connecte au WiFi SANITECH.")  # Conseil pour résoudre
        return                                                           # On arrête le programme ici

    print("[SANITECH] Connexion ESP OK. Scan en cours...\n")            # Connexion réussie, on peut démarrer

    display_text  = "En attente d'un QR code..."                        # Texte affiché par défaut dans la fenêtre
    display_color = (100, 100, 100)                                      # Couleur grise par défaut (format BGR)
    error_streak  = 0                                                    # Compteur d'erreurs consécutives de connexion
    reconnect_wait = 1.0                                                 # Délai d'attente initial avant de réessayer (en secondes)
    frame_interval = 1.0 / TARGET_FPS                                   # Durée d'une frame en secondes (1/15 ≈ 0.066s)

    try:
        while True:                                                      # Boucle infinie : on tourne jusqu'à ce que l'utilisateur appuie sur Echap
            t_start = time.time()                                        # On note l'heure de début de cette frame

            frame = fetch_frame()                                        # On télécharge une nouvelle image depuis l'ESP32

            if frame is None:                                            # Si on n'a pas reçu d'image (ESP32 hors ligne)
                error_streak += 1                                        # On incrémente le compteur d'erreurs
                if error_streak >= 3:                                    # Si 3 erreurs consécutives ou plus
                    display_text  = f"Connexion ESP perdue... (tentative {error_streak})"  # Message d'erreur
                    display_color = (0, 0, 200)                          # Couleur rouge
                    print(f"[AVERT] ESP32 injoignable, attente {reconnect_wait:.1f}s...")  # Avertissement terminal
                    time.sleep(reconnect_wait)                           # On attend avant de réessayer
                    reconnect_wait = min(reconnect_wait * 2, 8.0)        # On double le délai à chaque échec (max 8 secondes)
                blank = np.zeros((240, 320, 3), dtype=np.uint8)          # Crée une image noire 320x240 pixels
                cv2.rectangle(blank, (0, 0), (320, 45), (30, 30, 30), -1)  # Dessine un bandeau sombre en haut
                cv2.putText(blank, display_text, (10, 26),               # Écrit le texte d'erreur sur l'image noire
                            cv2.FONT_HERSHEY_SIMPLEX, 0.48, display_color, 1)
                cv2.imshow("SANITECH QR Scanner", blank)                 # Affiche l'image noire dans la fenêtre
                if cv2.waitKey(1) & 0xFF == 27:                          # Attend 1ms et vérifie si Echap est pressé
                    break                                                # Si oui, on quitte la boucle
                continue                                                 # Sinon on recommence la boucle (sans traiter de frame)

            if error_streak > 0:                                         # Si on venait de subir des erreurs
                print("[SANITECH] Connexion ESP retablie.")              # On annonce le rétablissement
                error_streak   = 0                                       # On remet le compteur à zéro
                reconnect_wait = 1.0                                     # On remet le délai à 1 seconde

            for obj in decode(frame):                                    # Pour chaque QR code détecté dans l'image (souvent 0 ou 1)
                raw = obj.data.decode("utf-8").strip()                   # On lit les données du QR code et on les convertit en texte
                if not raw.isdigit():                                    # Si le texte n'est pas un nombre entier
                    display_text  = f"QR invalide : {raw}"              # On indique que le QR est invalide
                    display_color = (0, 0, 255)                          # Couleur rouge vif
                    continue                                             # On passe au QR code suivant (s'il y en a)

                user_id = int(raw)                                       # On convertit le texte en entier (ex: "32" → 32)
                msg, color = process_qr(user_id)                         # On traite le scan (ESP32 + server.py + flash)
                if msg:                                                  # Si on a un texte à afficher (pas ignoré par le cooldown)
                    display_text  = msg                                  # On met à jour le texte de la fenêtre
                    display_color = color                                # On met à jour la couleur

                points = obj.polygon                                     # On récupère les 4 coins du QR code dans l'image
                if len(points) == 4:                                     # Si on a bien 4 coins détectés
                    pts = [(p.x, p.y) for p in points]                  # On convertit les points en tuples (x, y)
                    for i in range(4):                                   # Pour chacun des 4 côtés du carré
                        cv2.line(frame, pts[i], pts[(i + 1) % 4], (0, 255, 0), 2)  # On trace un trait vert autour du QR

            h = frame.shape[0]                                           # Hauteur de l'image en pixels
            w = frame.shape[1]                                           # Largeur de l'image en pixels
            cv2.rectangle(frame, (0, 0), (w, 45), (30, 30, 30), -1)     # Dessine un bandeau sombre en haut de l'image
            cv2.putText(frame, display_text, (10, 26),                   # Écrit le texte du dernier scan sur le bandeau
                        cv2.FONT_HERSHEY_SIMPLEX, 0.52, display_color, 1)
            heure = time.strftime("%H:%M:%S")                            # Récupère l'heure actuelle au format HH:MM:SS
            (tw, _), _ = cv2.getTextSize(heure, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)  # Calcule la largeur du texte de l'heure
            cv2.putText(frame, heure, (w - tw - 8, 26),                  # Écrit l'heure à droite du bandeau
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, (80, 120, 80), 1)
            cv2.imshow("SANITECH QR Scanner", frame)                     # Affiche l'image avec le bandeau dans la fenêtre

            elapsed = time.time() - t_start                              # Calcule le temps passé pour cette frame
            wait_ms = max(1, int((frame_interval - elapsed) * 1000))    # Calcule combien de ms il faut attendre pour respecter TARGET_FPS
            if cv2.waitKey(wait_ms) & 0xFF == 27:                        # Attend wait_ms millisecondes et vérifie si Echap est pressé
                break                                                    # Si oui, on sort de la boucle

    except KeyboardInterrupt:                                            # Si l'utilisateur appuie sur Ctrl+C dans le terminal
        print("\n[SANITECH] Interruption clavier — arret propre.")       # Message d'arrêt propre
    finally:                                                             # Ce bloc s'exécute toujours, même en cas d'erreur
        cv2.destroyAllWindows()                                          # Ferme la fenêtre OpenCV
        print("[SANITECH] Scanner arrete.")                              # Message de fin

# =================================================================
# POINT D'ENTRÉE : ce bloc s'exécute quand on lance "python scanner.py"
# Si ce fichier est importé par un autre fichier, ce bloc est ignoré
# =================================================================
if __name__ == "__main__":
    main()                                                               # On lance la fonction principale