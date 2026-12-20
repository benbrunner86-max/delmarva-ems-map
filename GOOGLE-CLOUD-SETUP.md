# Running the Delmarva EMS map on Google Cloud's free tier

**What's free:**
- **The server:** Google Cloud's Always Free tier includes one small **e2-micro** server running all
  month in **us-east1 (South Carolina)**, us-central1 or us-west1, with up to 30 GB of standard disk.
- **Speech-to-text and call reading:** these run on **Groq's free tier** (console.groq.com, no card).
  The e2-micro is too small to run Whisper itself.

Google asks for a card to set up a billing account. Usage within the free limits isn't charged.

## 1. Accounts

1. **Google Cloud:** go to console.cloud.google.com and sign in with your Google account. Start the
   free trial or set up billing, then create a project, for example `delmarva-ems`.
2. **Groq:** go to console.groq.com, sign in with Google, then **API Keys → Create API Key**. Keep
   it handy; the installer asks for it.

## 2. Create the free server

**Compute Engine → VM instances → Create instance** (enable the Compute Engine API if asked):
- **Region:** `us-east1` (any zone)
- **Machine type:** E2 → **e2-micro**
- **Boot disk → Change:** Ubuntu **24.04 LTS** (x86/64), disk type **Standard persistent disk**, size **30 GB**.
  The default "Balanced" disk is not free.
- **Firewall:** tick **Allow HTTP traffic** and **Allow HTTPS traffic**
- Click **Create**.

## 3. Install

Click **SSH** next to the server. A terminal opens in your browser. Then run:

```
git clone https://github.com/<your-github-name>/delmarva-ems-map.git
cd delmarva-ems-map
sudo bash install-server.sh
```

Answer the questions:
- **Map username and password:** you'll use these to open the map.
- **Groq key:** paste the key from step 1.
- **Anthropic and TomTom keys:** optional; press Enter to skip.
- **Your own domain:** optional; press Enter for a free address.
- **Audio source:** start with `demo`.

The installer prints your map's address, like `https://34-75-12-34.sslip.io`.

## Good to know

- **Groq's free limits:** Groq allows up to 2,000 transcriptions and 8 hours of audio a day. If a
  busy night goes over, the bot automatically switches to a small backup speech model on the
  server until Groq's limit resets. That model is slower and less accurate, but it keeps working.
- **Call reading:** with a Groq key and no Anthropic key, calls are read by Groq's free
  `llama-3.1-8b-instant` model.
- **Staying free:** keep it to one e2-micro in us-east1, us-central1 or us-west1, with a standard
  disk of 30 GB or less. Larger machines, other regions or "Balanced" disks are billed.
- **Everyday commands:** see ORACLE-SETUP.md. They're the same on Google Cloud.
