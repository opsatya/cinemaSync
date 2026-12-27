# CinemaSync — Deployment Guide (AWS + MongoDB Atlas)

> Simple English + Hindi mein step-by-step guide. Upar se neeche follow karo — har step ke end mein ek **✅ Check** hai, usko pass karke hi aage badho.

**Total time:** ~1 to 1.5 ghanta (pehli baar). Updates ke liye baad mein sirf 1 command.

---

## 0. Architecture — kya kahan chalega

```
 Browser ──HTTPS──▶ EC2 server
                    ├─ Nginx (host)      : HTTPS / SSL certificate (Let's Encrypt)
                    └─ Docker Compose
                        ├─ frontend      : Nginx + React build   (127.0.0.1:8080)
                        │     └─ /api, /socket.io  ──▶ backend
                        └─ backend       : Flask + Socket.IO (gunicorn, 1 worker)
                                ├──▶ MongoDB Atlas  (rooms, users, encrypted Drive tokens)
                                ├──▶ Firebase       (login verify)
                                └──▶ Google Drive   (host ki video stream hoti hai)
```

Important baatein:
- **Login** Firebase se hota hai (Email/Password + Google).
- **Videos** host ke apne Google Drive se aati hain. Viewers ko Google connect karne ki zaroorat **nahi** — backend host ke permission se video stream karta hai.
- Video ke saare bytes EC2 se hokar jaate hain → **AWS data transfer ka bill** isi se banega (Section 12 dekho).
- Backend **sirf 1 worker** pe chalta hai (Socket.IO ke liye zaroori). Ek t3.small aaram se chhote groups handle kar leta hai.

---

## 1. Pehle se kya chahiye (Prerequisites)

| Cheez | Kyun |
|---|---|
| AWS account | EC2 server ke liye |
| Ek domain (jaise `cinemasync.example.com`) | HTTPS ke bina Google login/Drive production mein theek se kaam nahi karta |
| Google account | Firebase + Google Cloud console ke liye |
| MongoDB Atlas account (free) | Database |
| Apne laptop pe `ssh` | Server mein login karne ke liye |

Neeche har jagah `your-domain.com` ko apne real domain se replace karna.

---

## 2. Firebase setup (Login)

1. https://console.firebase.google.com → apna project kholo (ya naya banao).
2. **Authentication → Sign-in method** → **Email/Password** aur **Google** dono *Enable* karo.
3. **Authentication → Settings → Authorized domains** → **Add domain** → `your-domain.com` daalo.
   *(Yeh bhool gaye toh login pe error aayega: "This website domain is not authorised for sign-in yet")*
4. **Project settings (⚙️) → General → Your apps → Web app** → config values copy karo (`apiKey`, `authDomain`, `projectId`, `storageBucket`, `messagingSenderId`, `appId`, `measurementId`). Yeh Section 7 mein `.env` mein jayenge. *(Yeh public values hain, secret nahi.)*
5. **Project settings → Service accounts → Generate new private key** → ek JSON file download hogi. Isko **safe** rakho — yeh secret hai. Section 7 mein server pe `server/credentials/firebase-service-account.json` naam se rakhni hai.

✅ **Check:** Email/Password + Google enabled, domain authorized, JSON file downloaded.

---

## 3. Google Cloud setup (Google Drive)

Same Google Cloud project use karo jo Firebase ka hai (Firebase project = Google Cloud project).

1. https://console.cloud.google.com → upar se sahi project select karo.
2. **APIs & Services → Library** → "Google Drive API" search karo → **Enable**.
3. **APIs & Services → OAuth consent screen** (naye UI mein "Google Auth Platform"):
   - User type: **External**
   - App name, support email, developer email bharo.
   - **Authorized domains** mein `your-domain.com` daalo.
   - Scopes mein `.../auth/drive.readonly` add karo.
   - **Test users** mein un sab logon ki Gmail IDs daalo jo **host** banenge (jo Drive connect karenge).
4. **APIs & Services → Credentials → Create credentials → OAuth client ID**:
   - Application type: **Web application**
   - **Authorized redirect URIs** mein yeh add karo (bilkul exact, `https` ke saath):
     - `https://your-domain.com/api/google/auth/callback`
     - `http://localhost:8080/api/google/auth/callback` *(local Docker testing ke liye)*
     - `http://localhost:5173/api/google/auth/callback` *(local dev ke liye, optional)*
   - **Create** → **Client ID** aur **Client Secret** copy karo.

> ⚠️ **BAHUT ZAROORI — "Testing" mode ka 7-din wala rule**
> Jab tak OAuth consent screen **"Testing"** status mein hai:
> - Sirf *Test users* list wale log hi Drive connect kar sakte hain (max 100).
> - Google har **7 din** mein Drive connection expire kar deta hai. Host ko app mein "Connect Google Drive" dobara dabana padega. App clear message dikhata hai: *"Your Google Drive connection has expired. Please reconnect Google Drive."*
>
> Isko permanently hatane ke liye app ko **"In production"** publish karke Google verification karwana padta hai. `drive.readonly` ek *restricted* scope hai, toh verification mein time lagta hai (aur security assessment bhi ho sakta hai). Exact requirements ke liye Google ki official docs check karo ("OAuth app verification" / "restricted scopes"). Shuruaat ke liye Testing mode theek hai.

✅ **Check:** Drive API enabled, test users added, redirect URI exactly `https://your-domain.com/api/google/auth/callback`, Client ID + Secret copy kar liye.

---

## 4. MongoDB Atlas setup (Database)

1. https://cloud.mongodb.com → **Create** cluster. Shuruaat ke liye **M0 (Free)** chalega; real users ke liye **M10** lo (backups milte hain). Region wahi chuno jo EC2 ka hai (jaise Mumbai `ap-south-1`).
2. **Database Access → Add New Database User**:
   - Username/password banao (password mein sirf letters+numbers rakho, toh URL encoding ka jhanjhat nahi hoga).
   - Role: **Read and write to any database**.
3. **Network Access → Add IP Address** → EC2 ka **Elastic IP** daalo (Section 5 ke baad milega) `/32` ke saath. *(Testing ke liye temporarily `0.0.0.0/0` daal sakte ho, par baad mein hata dena.)*
4. **Database → Connect → Drivers** → connection string copy karo:
   ```
   mongodb+srv://<user>:<password>@<cluster>.mongodb.net/?retryWrites=true&w=majority
   ```
   `<user>` aur `<password>` replace karo. Agar password mein `@ : / ? #` jaise characters hain toh unhe URL-encode karna padega (jaise `@` → `%40`).

> Tables/collections khud banane ki zaroorat nahi — app pehli baar start hote hi indexes bana deta hai.

✅ **Check:** User bana, IP allow kiya, connection string ready.

---

## 5. AWS EC2 server banao

1. AWS Console → **EC2 → Launch instance**:
   - **Name:** `cinemasync`
   - **AMI:** Ubuntu Server 24.04 LTS
   - **Instance type:** `t3.small` (2 GB RAM) — recommended. *(t3.micro ke 1 GB mein build ke time memory kam pad sakti hai.)*
   - **Key pair:** naya banao, `.pem` file download karke safe rakho.
   - **Storage:** 20 GB gp3
   - **Security group** (firewall) — sirf yeh 3 rules:
     | Type | Port | Source |
     |---|---|---|
     | SSH | 22 | **My IP** (sirf aapka IP) |
     | HTTP | 80 | Anywhere (0.0.0.0/0) |
     | HTTPS | 443 | Anywhere (0.0.0.0/0) |
     *(Port 8080, 5000, 27017 kabhi bhi public mat kholna.)*
2. **Elastic IP:** EC2 → Elastic IPs → **Allocate** → **Associate** with your instance. Isse server ka IP restart pe bhi change nahi hoga. Yeh IP Atlas Network Access mein daalo (Section 4.3).

✅ **Check:** Instance running, Elastic IP attached.

---

## 6. Domain ko server se jodo (DNS)

- **Route 53** use kar rahe ho: Hosted zone → **Create record** → Type **A** → value = Elastic IP.
- Kisi aur registrar (GoDaddy, Namecheap…) pe: wahan DNS settings mein **A record** → Elastic IP.

Laptop se check karo (5–30 min lag sakte hain):
```bash
nslookup your-domain.com
```

✅ **Check:** `nslookup` aapka Elastic IP dikha raha hai.

---

## 7. Server pe software install karo

Laptop se server mein login:
```bash
chmod 400 cinemasync-key.pem
ssh -i cinemasync-key.pem ubuntu@<ELASTIC_IP>
```

Server pe yeh commands chalao (copy-paste):
```bash
# 1) System update + 2 GB swap (build ke time memory safety)
sudo apt update && sudo apt upgrade -y
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

# 2) Docker + Docker Compose (official install script)
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu

# 3) Nginx + Certbot (HTTPS) + git
sudo apt install -y nginx certbot python3-certbot-nginx git

# 4) Docker group apply karne ke liye logout karke dobara login karo
exit
```
```bash
ssh -i cinemasync-key.pem ubuntu@<ELASTIC_IP>
docker --version && docker compose version   # dono version dikhne chahiye
```

✅ **Check:** `docker compose version` 2.20 ya usse naya hai.

---

## 8. App deploy karo

### 8.1 Code lao
```bash
cd ~
git clone <YOUR_REPO_URL> cinemasync
cd cinemasync
```

### 8.2 Firebase service-account JSON server pe bhejo
**Laptop** se (naye terminal mein):
```bash
scp -i cinemasync-key.pem firebase-service-account.json ubuntu@<ELASTIC_IP>:~/cinemasync/server/credentials/
```
Phir **server** pe:
```bash
cd ~/cinemasync
mkdir -p server/credentials
chmod 700 server/credentials
chmod 600 server/credentials/firebase-service-account.json
```
*(Container ke andar app user ka UID 1000 hai — wahi `ubuntu` user ka hai — isliye `chmod 600` ke saath bhi file read ho jayegi.)*

### 8.3 Root `.env` (Firebase web config — build ke time use hota hai)
```bash
cp .env.example .env
nano .env
```
- `COMPOSE_PROFILES=` → **khaali chhodo** (Atlas use kar rahe ho, local Mongo container nahi chahiye)
- `VITE_FIREBASE_*` → Section 2.4 wali values

### 8.4 Backend secrets — `server/.env.docker`
```bash
cp server/.env.docker.example server/.env.docker
chmod 600 server/.env.docker

# 3 random secrets generate karo (har ek alag):
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # SECRET_KEY
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # JWT_SECRET
docker run --rm python:3.11-slim sh -c "pip -q install cryptography >/dev/null 2>&1 && python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"   # TOKENS_ENC_KEY

nano server/.env.docker
```
Bharna hai:

| Variable | Value |
|---|---|
| `FRONTEND_URL` | `https://your-domain.com` (end mein `/` nahi) |
| `SECRET_KEY`, `JWT_SECRET` | upar generate kiye hue |
| `TOKENS_ENC_KEY` | upar generate kiya hua — **baad mein kabhi change mat karna** |
| `MONGODB_URI` | Atlas connection string (Section 4.4) |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_PROJECT_ID` | Section 3.4 |
| `GOOGLE_REDIRECT_URI` | `https://your-domain.com/api/google/auth/callback` |
| `OAUTH_SUCCESS_REDIRECT` | `https://your-domain.com/create-room` |
| `PROXY_HOPS` | `2` (EC2 pe host Nginx + container Nginx) |

> Backend **production mein galat config ke saath start hi nahi hota** (jaise chhota JWT_SECRET, TOKENS_ENC_KEY missing, Firebase file missing). `docker compose logs backend` mein `Config error: ...` line batayegi kya theek karna hai.

### 8.5 Start karo
```bash
docker compose up -d --build
docker compose ps
```
Teeno nahi, **2 containers** dikhne chahiye: `backend` aur `frontend`, dono `(healthy)`. (Atlas use kar rahe ho toh `mongo` container nahi chalega.)

```bash
curl -s http://127.0.0.1:8080/api/health
# {"success": true, "status": "ok", "database": "ok", "google_oauth_configured": true, ...}
```

✅ **Check:** `"database": "ok"` aur `"google_oauth_configured": true`.
Agar `database: unreachable` → Atlas Network Access mein Elastic IP check karo, aur `MONGODB_URI` ka password.

---

## 9. Nginx + HTTPS (SSL)

```bash
sudo cp ~/cinemasync/deploy/nginx/default.conf /etc/nginx/sites-available/cinemasync
sudo sed -i 's/your-domain.com/YOUR.REAL.DOMAIN/g' /etc/nginx/sites-available/cinemasync
sudo ln -sf /etc/nginx/sites-available/cinemasync /etc/nginx/sites-enabled/cinemasync
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx

# Free SSL certificate (auto-renew bhi set ho jata hai)
sudo certbot --nginx -d YOUR.REAL.DOMAIN --redirect -m you@example.com --agree-tos -n
```

✅ **Check:** Browser mein `https://your-domain.com` khulta hai, lock 🔒 icon dikh raha hai.

---

## 10. Final testing (production pe ek baar zaroor karo)

1. `https://your-domain.com` → **Register** (email) → home page aana chahiye.
2. Logout → **Sign in with Google** → kaam karna chahiye.
3. **Create Room** → *Choose video from Google Drive* → **Connect Google Drive** → Google pe **Allow** → wapas app pe "Google Drive connected" message → video choose karo → **Create Room**.
   - Tip: MP4 (H.264 + AAC) files sabse best chalti hain. MKV/AVI browser mein nahi chalti — app clear message dikhayega.
4. Theater mein **Play** dabao → video chalni chahiye. Aage-peeche seek karke dekho.
5. Room link copy karo (Share button) → **dusre browser / incognito** mein doosre account se kholo → viewer ko bhi same position pe video chalni chahiye. Host pause kare → viewer ka bhi pause.
6. Chat message + emoji reaction bhejo → dono taraf dikhe.
7. Host page refresh kare → room wapas join ho jaana chahiye (band nahi hona chahiye).
8. My Rooms → room **Delete** → viewer ko "The host has closed this room." dikhna chahiye.

---

## 11. Roz ka kaam — update, logs, restart

| Kaam | Command (server pe, `~/cinemasync` folder mein) |
|---|---|
| Naya code deploy | `./deploy/update.sh` |
| Status | `docker compose ps` |
| Backend logs | `docker compose logs -f --tail 100 backend` |
| Frontend/Nginx logs | `docker compose logs -f --tail 100 frontend` |
| Restart | `docker compose restart` |
| Band karna | `docker compose down` |
| Health | `curl -s http://127.0.0.1:8080/api/health` |
| Disk saaf karna | `docker system prune -f` |

**Rollback** (naya version kharab nikla):
```bash
git log --oneline -5           # pichla achha commit dekho
git checkout <commit-id>
docker compose up -d --build
```

**Backups:** Atlas M10+ mein automatic backups on hote hain. M0 (free) mein backup nahi hota — important data ho toh M10 lo ya `mongodump` schedule karo.

**Secrets kabhi git mein commit mat karna:** `.env`, `server/.env.docker`, `server/credentials/` — yeh sab `.gitignore` mein hain.

---

## 12. Cost ka andaza (rough)

| Item | Approx |
|---|---|
| EC2 t3.small | ~$15–20/month |
| Elastic IP (attached) | ~$3.6/month |
| Atlas M0 / M10 | Free / ~$57+/month |
| Domain | ~$10–15/year |
| **Data transfer (video)** | Har GB jo users dekhte hain ≈ $0.09 (first 100 GB/month free). Example: 2 GB movie × 5 viewers = 10 GB ≈ $0.9 |

Exact prices region ke hisaab se badalte hain — AWS Pricing Calculator pe check karo.

---

## 13. Troubleshooting — error dikhe toh kya karein

| Error / symptom | Matlab | Fix |
|---|---|---|
| Login pe *"This website domain is not authorised for sign-in yet"* | Firebase mein domain add nahi | Section 2.3 |
| Login pe *"Sign-in is not configured on the server"* | Firebase JSON server pe nahi mili | `server/credentials/firebase-service-account.json` check karo, `docker compose restart backend` |
| *"Cannot reach the server"* | Backend/Nginx band | `docker compose ps`, `docker compose logs backend` |
| *"Our database is temporarily unavailable"* | Atlas connect nahi ho raha | Atlas Network Access mein Elastic IP, `MONGODB_URI` password |
| Google pe **Error 400: redirect_uri_mismatch** | Redirect URI match nahi | Google Console mein exactly `https://your-domain.com/api/google/auth/callback`, aur `.env.docker` ka `GOOGLE_REDIRECT_URI` same ho |
| Google pe **Access blocked: app has not completed verification** | User Test users list mein nahi | Section 3.3 — uski Gmail ID Test users mein add karo |
| *"Please tick the Google Drive permission…"* | Consent screen pe Drive checkbox untick kiya | Dobara connect karo, Drive permission tick karo |
| *"Your Google Drive connection has expired"* | 7-din rule (Testing mode) ya user ne access hata diya | Host "Connect Google Drive" dobara kare |
| Viewer ko *"Ask the host to reconnect Google Drive"* | Host ka Drive token expire | Host reconnect kare, viewer **Retry** dabaye |
| *"Your browser can't play this video format"* | File MKV/AVI/HEVC hai | MP4 (H.264 + AAC) mein convert karke Drive pe daalo |
| *"Google Drive download limit reached"* | Google ne us file ka daily download quota rok diya | Kuch ghante baad try karo, ya file ki copy banao |
| Backend container baar-baar restart | Config galat | `docker compose logs backend` mein `Config error:` line padho |
| Video chalti hai par viewers sync nahi | Network slow | Viewers 2 sec se zyada peeche hone pe auto-seek karte hain; host pause/play kare toh turant sync hota hai |

---

## 14. Local pe chalana (developers ke liye)

### Option A — Docker (production jaisa, recommended)
```bash
cp .env.example .env                          # COMPOSE_PROFILES=local-db rehne do, VITE_FIREBASE_* bharo
cp server/.env.docker.example server/.env.docker
#   FRONTEND_URL=http://localhost:8080
#   MONGODB_URI=mongodb://mongo:27017
#   GOOGLE_REDIRECT_URI=http://localhost:8080/api/google/auth/callback
#   OAUTH_SUCCESS_REDIRECT=http://localhost:8080/create-room
#   PROXY_HOPS=1, baaki secrets generate karo (Section 8.4)
# Firebase JSON: server/credentials/firebase-service-account.json
docker compose up -d --build
# open http://localhost:8080
```
Firebase → Authorized domains mein `localhost` pehle se hota hai.

### Option B — Dev mode (hot reload)
```bash
# Terminal 1 — MongoDB
docker run -d --name cinemasync-dev-mongo -p 127.0.0.1:27017:27017 mongo:7

# Terminal 2 — backend (Python 3.11)
cd server
python3.11 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env      # values bharo (FLASK_ENV=development)
python run.py             # http://localhost:5000

# Terminal 3 — frontend
cd client
cp .env.example .env      # VITE_FIREBASE_* bharo
npm ci
npm run dev               # http://localhost:5173  (/api aur /socket.io backend pe proxy hote hain)
```

### Tests
```bash
cd server && pytest -q            # backend
cd client && npm test && npm run lint && npm run build   # frontend
```

---

## 15. Security notes (kya already handle hai)

- Sirf **video files** room mein set ho sakti hain, aur stream response kabhi webpage ki tarah render nahi hota (XSS protection).
- "Connect Google Drive" flow usi browser se bandha hai jisne start kiya (nonce cookie) — koi apna consent link bhej kar aapka Drive apne account se nahi jod sakta.
- Drive videos sirf **room members** stream kar sakte hain — har room ka alag short-lived (12 ghante) stream token, aur file ID room se aati hai, user se nahi.
- Google tokens MongoDB mein **encrypted** (TOKENS_ENC_KEY) store hote hain.
- Production mein weak/missing secrets ke saath backend start nahi hota.
- Errors mein internal details/stack trace user ko nahi dikhte; logs mein passwords/tokens/DB password print nahi hote.
- Room passwords hashed hain; join attempts, chat aur login exchange rate-limited hain.
- Ports 5000/8080/27017 public nahi hain; sirf 80/443 khule.
