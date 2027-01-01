# Delmarva Incidents Now

A live incident map of the whole Delmarva peninsula: Maryland's nine Eastern Shore counties
(Cecil, Kent, Queen Anne's, Caroline, Talbot, Dorchester, Wicomico, Somerset, Worcester),
Delaware's three (New Castle, Kent, Sussex) and Virginia's two (Accomack, Northampton).
It uses incident reports only, never news stories: Fire/EMS radio it receives, CHART (Maryland)
and DelDOT (Delaware) road incidents, fire company run logs and call logs, TomTom crash reports,
and official NWS and missing-person alerts.

## Running it in the cloud (free, 24/7)

Follow **GOOGLE-CLOUD-SETUP.md** (Google Cloud free tier + Groq) or **ORACLE-SETUP.md** (Oracle Cloud free tier).
The setup script `install-server.sh` installs everything, puts the map
behind a password with HTTPS, and keeps the bot running.

## How it works

```
radio audio ──► split into transmissions ──► Whisper (speech → text)
     ──► AI reader (new call? update? under control? traffic impact?)
     ──► geocoder (street → map point, falls back to town center)
     ──► incident board (clearing rules) ──► live map in your browser
```

**Map rules (you can change them in `config.yaml`)**
- No calls: the map shows all of Delmarva.
- New call: the map zooms right away to a 5-mile area around it.
- 1 call: the map stays on it.
- 2–5 calls: it switches every 60 seconds.
- 6–9 calls: it switches every 45 seconds. You didn't specify this range, so I picked a middle value.
- 10 or more: it switches every 30 seconds.
- "Under control": the call is removed 30 seconds later.
- Under control, but the AI expects lingering traffic effects: the pin changes to
  *"Possible traffic impact because of (incident)"* and is removed after 3 minutes.
- Many EMS calls never get an "under control" on the air. Calls with no radio traffic
  for 90 minutes are cleared automatically.
- Fires show an alarm badge ("1st alarm", "2nd alarm"…). It goes up when dispatch
  strikes another alarm and never goes down.
- Each pin shows the town and county, the time it was first called, the nature of the call,
  and brief details.
- Fires also show the street name, without a house number.
- Crashes also show cross streets and a nearby landmark. These come from the dispatch
  wording when it's spoken. Otherwise the bot fills them in from the map: the nearest road
  and any named place right at the spot.
- Any call at a business, office, school or other named facility shows its name, like
  "Dollar General" or "Talbot County Courthouse." The bot uses the name dispatch says.
  If dispatch doesn't name the place, it looks for a business mapped at that exact spot.
- Medical calls at homes show only the town. House numbers are never shown, though the pin itself
  sits at the location.

## Quick start (demo, no radio needed)

1. Install Python 3.10+ from python.org.
2. In this folder, run:
   ```
   pip install aiohttp httpx pyyaml
   python run.py --demo
   ```
3. Open http://localhost:8080.

## Real audio — option A: your own receiver (free)

All seven counties dispatch on Maryland's statewide FiRST P25 radio system.

1. Get an RTL-SDR dongle (RTL-SDR Blog V4, about $40) and an antenna.
2. Install **Trunk Recorder** (github.com/robotastic/trunk-recorder) and set it up for the
   FiRST site nearest you. RadioReference.com lists the frequencies and talkgroups.
3. Set `capture_dir` in `config.yaml` to Trunk Recorder's capture folder, and list each
   county's dispatch talkgroups under `talkgroups:`. Talbot's are filled in already.
4. Set `source: trunk_recorder`. Then run:
   ```
   pip install -r requirements.txt
   python run.py
   ```

If a talkgroup is encrypted, nothing can decode it. The bot will just hear silence there.

## Real audio — option B: Broadcastify (license required)

Section 9 of Broadcastify's terms prohibits AI or transcription use of its audio unless you
have a license. Their Developer Program is the licensed route. It allows private
transcription and dashboards, but live audio can't be redistributed publicly. Apply at
https://bcfy.io/dev/apply/.

Once approved, paste the stream URLs they give you into `config.yaml` and set
`source: broadcastify`. Somerset has no Broadcastify feed, so you'd still need option A
for Somerset.

## Road and weather conditions

- **CHART feeds:** the bot uses CHART's official data feeds from chart.maryland.gov/DataFeeds:
  incidents, speed sensors, highway message signs, road weather stations and winter road
  conditions. All the links are already set in `config.yaml`.
- **Traffic on every road (optional TomTom key):** CHART only measures speed on the main highways.
  Paste a free TomTom API key (developer.tomtom.com) into `conditions: tomtom_api_key` and the
  map colors every road with live traffic, refreshed every 5 minutes. It also switches to a
  street map with every road and side street named and route-number shields. Without a key,
  the map shows CHART's sensor speeds, and street names appear from zoom level 11.
- **Ice:** roads turn blue only when ice is actually reported. That happens when a road weather
  station reads pavement at or below 32°F with precipitation falling or frost forming, or when
  an SHA maintenance shop reports snow/ice coverage on roads in its county.
- **Traffic colors:** with a TomTom key, every road is colored by how traffic compares with that
  road's normal speed (green moving, yellow slower, red heavy), refreshed every 10 minutes and
  hidden when zoomed all the way out. Without a key, highways near Maryland CHART speed sensors
  are colored instead: green 50+ mph, yellow 30–49 mph, red under 30 mph.
- **Rotation:** 5 minutes of weather (radar, forecast radar, wind speeds, wind gusts, then every weather alert),
  then 10 minutes of calls (public safety alerts, the 10 latest, then road closures, power outages, work zones and any other active
  call), over and over. What doesn't fit goes first the next time. New calls (for 45 seconds) and
  new warnings break in right away. A tornado warning holds the screen until it ends or is cancelled.
  It moves between the whole warned area and street level (radar and street names) along the storm's estimated path;
  add `#tornado-test` to the map's address to see a made-up one on your own screen.
- **Posts to X** (`xpost/`): new fires, crashes, rescues and public safety notices, weather alerts, road work on weekdays and
  the daily Short, with hashtags, through Buffer. Medical calls are never posted; no house numbers or names. See `xpost/xpost.sh`.
- **Forecast radar:** after every radar loop, the next 24 hours of radar expected by the
  NWS HRRR computer model (Iowa Environmental Mesonet, free, no key), one picture an hour at twice the
  speed of the radar loop. Skipped when no rain or snow is expected. A new call or warning ends it early.
- **Weather crawl:** the bar along the bottom shows the current temperature for two towns in each
  county, from Open-Meteo (free, no key). It updates every 10 minutes.
- **Watches and warnings:** these come from the National Weather Service (api.weather.gov) and are
  checked every minute. Every watch and warning for the 14 counties is shown, plus marine ones
  for the bays, sounds and ocean waters beside them. Each type has its own color (the NWS hazard
  colors: tornado red, severe thunderstorm orange, flood green, winter storm pink…). Warnings are
  solid outlines, using the storm polygon when NWS gives one; watches are dashed. The legend lists
  the ones in effect. Advisories aren't shown.
- **What the crawl shows:**
  1. If an AMBER, Silver, Blue, Purple or other public safety alert is active, the crawl
     shows only that alert until it's cleared. A Tornado Warning is the one exception and
     appears alongside it. During an alert, the crawl turns red and its label changes to "Alert."
  2. Otherwise, if any weather warning is active, the crawl shows watches and warnings
     with no temperatures.
  3. Otherwise, it shows any watches, then temperatures.
  AMBER and Blue Alerts come through the National Weather Service alert system. Maryland posts
  Silver and the other alerts on CHART's highway message signs, so the bot checks those signs
  too (`message_sign_url` in `config.yaml`).
- **Labels:** the map shows town names, rivers and bays, and the major bridges. Street names
  appear when you zoom in close.

## Other information sources

Reports from these sources get matched to calls on the map. They appear on a pin under
"Also reported." The settings are in the `feeds:` section of `config.yaml`.

| Source | What it adds | What you need |
|---|---|---|
| **MD CHART** (state traffic data) | Lane closures for crashes. Also road incidents the radio missed, tagged "via MD CHART," and a "road reopened" update when CHART closes the event. | Nothing. It's free and on by default. |
| **Facebook** | Public posts from Pages you list: fire companies, county emergency services, local news. | A Meta developer app approved for "Page Public Content Access." Groups and personal profiles can't be read through Meta's API. |
| **Nextdoor** | Posts from verified agencies. Optionally, public resident posts. | Approval at developer.nextdoor.com. |
| **Citizen** | Not supported. | Citizen has no API, and scraping the app breaks its terms. |

Safeguards:
- **Resident posts:** Nextdoor neighbor posts are only ever attached to a call already on
  the map. They never create a pin of their own, and the poster's name is never shown.
- **New pins:** only CHART and official Pages can add a pin by themselves.

## Smarter call reading (recommended)

Set an Anthropic API key and the bot uses Claude to read each transmission. It
matches updates to the right call, fixes misheard town names, and judges whether traffic
effects will linger:
```
export ANTHROPIC_API_KEY=sk-ant-...      # Mac/Linux
setx ANTHROPIC_API_KEY sk-ant-...        # Windows (then open a new terminal)
```
Without a key, a basic keyword reader is used instead. It works, but it's much rougher.
At typical Eastern Shore call volumes, the API cost should be small.

## Speed

On a computer with a decent graphics card (`whisper: device: cuda`), a pin appears about
5–20 seconds after dispatch finishes talking. A CPU-only computer is slower. Use
`model: base.en` there if it falls behind.

## Viewing it on other devices

The page is served on your home network at `http://<your-computer's-IP>:8080`.
To share it more widely, keep in mind that this shows medical calls in real time.
The Broadcastify license also doesn't allow public redistribution of their audio.

## Files

- `run.py`: starts everything
- `config.yaml`: all settings
- `scanmap/sources.py`: Broadcastify, Trunk Recorder, and demo inputs
- `scanmap/addcall.py`, `web/add-call.html`: the "Add a call" page (`/add-call`, behind the map login). Drop in one
  downloaded recording, check what was heard, then put it on the map. It never downloads calls itself.
- `scanmap/transcriber.py`: Whisper speech-to-text
- `scanmap/extractor.py`: AI or keyword reading of each transmission
- `scanmap/geocoder.py`: address to map point (OpenStreetMap)
- `scanmap/incidents.py`: open calls and clearing rules
- `scanmap/places.py`: town list for all 14 counties (plus every OSM town once `tools/build_osm.py` has run)
- `web/index.html`: the map

## Live chat moderator

`modbot/` moderates the YouTube live chat: an hourly welcome message, and rules that delete messages
(see `modbot/settings.yaml`). It uses the sign-in from `tools/set_youtube.sh`. On the map server:

```
sudo bash modbot/modbot.sh practice   # only logs what it would do
sudo bash modbot/modbot.sh review     # what it deleted (or would have), and why
sudo bash modbot/modbot.sh on         # for real
```
