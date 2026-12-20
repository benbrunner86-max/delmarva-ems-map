# Running the Delmarva EMS map on an Oracle Cloud free server

This takes about 30 minutes. When it's done, the bot runs around the clock on Oracle's
servers, and you open the map from any phone or computer at a private web address with
a username and password.

**What's free:** Oracle's "Always Free" tier includes one Arm server with 2 processors and
12 GB of memory. That's enough for the bot, the map and the smaller Whisper speech-to-text model.
**What isn't:** the radio audio. Broadcastify needs their Developer Program license. Your own
receiver has to stay at home, within range of the radio towers.

---

## 1. Create an Oracle Cloud account

1. Go to **cloud.oracle.com/free** and sign up. Oracle asks for a credit card to verify you're
   a real person. Always Free resources aren't charged.
2. For **Home Region**, pick **US East (Ashburn)**. You can't change it later.

## 2. Create the server

1. In the Oracle Cloud console: **☰ menu → Compute → Instances → Create instance**.
2. **Name:** `delmarva-ems`
3. **Image and shape → Edit:**
   - Image: **Canonical Ubuntu 24.04**
   - Shape: **Ampere → VM.Standard.A1.Flex**, set **2 OCPUs** and **12 GB memory**.
     Don't go higher, or it stops being free.
4. **Networking:** create a new virtual cloud network and public subnet (the defaults), and make
   sure **Assign a public IPv4 address** is on.
5. **Add SSH keys:** choose **Generate a key pair for me** and click **Save private key**.
   Keep that file safe; it's how you log in to the server.
6. Click **Create**.

> **"Out of capacity" error?** This is common with the free Arm servers. Try a different
> **Availability domain** (AD-1, AD-2, AD-3) on the same page, or try again later. It usually
> works within a few tries.

When the server shows **Running**, copy its **Public IP address** (for example `129.80.12.34`).

## 3. Open the web ports in Oracle's firewall

1. On the server's page, click the **Subnet** link → **Security Lists** → **Default Security List**.
2. **Add Ingress Rules**, and add two rules:
   - Source CIDR `0.0.0.0/0`, IP Protocol **TCP**, Destination Port **80**
   - Source CIDR `0.0.0.0/0`, IP Protocol **TCP**, Destination Port **443**

(The install script opens the same ports in the server's own firewall.)

## 4. Copy the bot to the server

On **your computer**, open **Terminal** (Mac) or **PowerShell** (Windows) in the folder with
`Delmarva-EMS-Map.zip` and the private key you saved. Replace the key file name and IP with yours:

```
scp -i ssh-key-2026-12-20.key Delmarva-EMS-Map.zip ubuntu@129.80.12.34:~
```

- **Mac:** if it complains the key's permissions are "too open," run
  `chmod 400 ssh-key-2026-12-20.key` first.
- **Windows:** if it complains about permissions, right-click the key → Properties → Security →
  Advanced → Disable inheritance → remove every user except yourself.
- Type `yes` if it asks whether to trust the server.

## 5. Install

Log in to the server:

```
ssh -i ssh-key-2026-12-20.key ubuntu@129.80.12.34
```

Then run these on the server:

```
sudo apt-get install -y unzip
unzip Delmarva-EMS-Map.zip
cd delmarva-ems-map
sudo bash install-server.sh
```

The script asks for:
- **A username and password for the map.** You'll type these when you open it. The password is
  stored only as a scrambled hash.
- **Anthropic and TomTom API keys.** These are optional; press Enter to skip.
- **Your own domain.** Optional. Press Enter, and the map gets a free automatic address like
  `https://129-80-12-34.sslip.io`.
- **Audio source.** Start with `demo` to make sure everything works.

The script ends by printing your map's address.

## 6. Open the map

Go to the address it printed, for example **https://129-80-12-34.sslip.io**, and log in. The
first visit can take up to a minute while the HTTPS certificate is issued. Bookmark it, or add
it to your phone's home screen.

---

## Switching from demo to real audio (Broadcastify)

Once you have your Broadcastify Developer Program license:

```
sudo nano /opt/delmarva-ems-map/config.yaml      # paste the stream URLs under broadcastify: feeds:
sudo nano /etc/delmarva-ems.env                  # change SOURCE=demo to SOURCE=broadcastify
sudo systemctl restart delmarva-ems
```

In nano, save with **Ctrl+O, Enter**, and exit with **Ctrl+X**.

## Everyday commands

| What | Command |
|---|---|
| Is the bot running? | `sudo systemctl status delmarva-ems` |
| Watch what it's hearing | `sudo journalctl -u delmarva-ems -f` (Ctrl+C to stop) |
| Restart after changing settings | `sudo systemctl restart delmarva-ems` |
| Change password or API keys | `cd ~/delmarva-ems-map && sudo bash install-server.sh` and answer **y** |
| Install a new version | copy the new zip over (step 4), unzip it, run `sudo bash install-server.sh` again. Your `config.yaml` is kept. |

## Good to know

- **Speech-to-text model:** the server uses Whisper's `base.en` model, which fits the free server.
  It's a little less accurate than the default `small.en`. If it keeps up with your call volume,
  you can try `WHISPER_MODEL=small.en` in `/etc/delmarva-ems.env`.
- **Idle servers:** Oracle may reclaim Always Free servers that sit nearly idle for a long stretch.
  A bot transcribing live audio stays busy. If you leave it in demo mode for weeks, check the
  server is still there. Upgrading the account to Pay As You Go removes that risk, and it stays
  free as long as you remain within the Always Free limits.
- **Your own receiver:** Trunk Recorder needs the radio receiver physically near the Eastern Shore.
  It can't run on Oracle. Ask about the "split" setup if you want home radio plus the cloud map.
