# Supply Chain Disruption Agent

## Local Development
```bash
pip install -r requirements.txt
python main.py
# Open http://localhost:8000
```

## Deploy to Back4App

### Step 1: Push to GitHub
```bash
git init
git add .
git commit -m "Initial commit"
git remote add origin https://github.com/YOUR_USERNAME/supply-chain-agent.git
git push -u origin main
```

### Step 2: Back4App Setup
1. Go to https://www.back4app.com
2. Sign up / Log in
3. Click **"Containers"** in the sidebar
4. Click **"Create New App"**
5. Select **"GitHub"** as source
6. Connect your GitHub account
7. Select the `supply-chain-agent` repository
8. Click **"Deploy"**

### Step 3: Add Persistent Volume (IMPORTANT)
SQLite data needs to persist across restarts:
1. In Back4App dashboard → your app → **"Volumes"**
2. Click **"Add Volume"**
3. Mount path: `/app/data`
4. Save

### Step 4: Environment Variables
In Back4App dashboard → your app → **"Environment Variables"**:
```
PORT=8080
```

### Step 5: Access Your App
After deployment, Back4App gives you a URL like:
```
https://supply-chain-agent-xxxx.back4app.io
```

Open it in browser. The dashboard loads automatically.

## Architecture
- **Single container** running FastAPI + SQLite
- **Dual mode**: Demo (mock data) / Real (live APIs)
- **Dashboard controlled**: No .env editing needed
- **Auto-scheduled**: Agent runs every 24h
- **One port**: Everything on port 8080

## Data Persistence
- Demo DB: `/app/data/demo_supply_chain.db`
- Real DB: `/app/data/real_supply_chain.db`
- Both stored on persistent volume
