# hmg-car-hub

A small self-hosted page and Grafana dashboards for Hyundai, Kia and Genesis vehicles,
built on [hyundai_kia_connect_api](https://github.com/Hyundai-Kia-Connect/hyundai_kia_connect_api).
Not affiliated with Hyundai, Kia or Genesis. Use at your own risk.

## What it does
- Start/stop climate, lock/unlock, horn and lights, charging (EV/PHEV), location, surround photo with saved history (Hyundai/Genesis)
- Command history, plus a log of car warnings and failed commands
- Trip history for electric vehicles on Hyundai/Genesis
- Scheduled climate starts from a weekly routine and your own calendars, with settings chosen from the forecast

## Supported vehicles and markets
Hyundai, Kia and Genesis: electric, plug-in hybrid, hybrid and gas. Pick your market on the Setup page.

| Market | Brands |
|---|---|
| United States, Canada, Europe (both app platforms), Australia | Hyundai, Kia, Genesis |
| India, China | Hyundai, Kia |
| New Zealand | Kia |
| Brazil | Hyundai |

**Support outside the United States has not been validated.** It was built from public information about the
manufacturers' APIs, through hyundai_kia_connect_api, and has not been tried with a real account or car.
Not every command works in every market.

| Feature | Available for |
|---|---|
| Climate, lock and unlock, horn and lights, location | All, where the market's service offers it |
| Charging controls and charge limits | Electric, plug-in hybrid |
| Fuel readings | Gas, hybrid, plug-in hybrid |
| Surround photos, equipment list | Hyundai and Genesis in the USA |
| Trip history | Hyundai and Genesis electric in the USA |

Temperatures are in Fahrenheit for the USA and Celsius elsewhere. The Grafana odometer and range graphs are
labeled in miles whatever the car reports.

## Install
    git clone https://github.com/crypticedge/hmg-car-hub && cd hmg-car-hub
    cp .env.example .env

### Add to a Grafana you already run
Nothing else on your Grafana is touched: you get a "Car" folder with two dashboards and one data source.

1. Start the car service: `docker compose up -d --build`
2. Install the plugin `yesoreyeram-infinity-datasource` on your Grafana and restart it. For a packaged Grafana:
   `sudo grafana cli plugins install yesoreyeram-infinity-datasource && sudo systemctl restart grafana-server`
3. Create a service account token with the Admin role in Grafana, then:

       GRAFANA_TOKEN=... python3 grafana/add-to-grafana.py --grafana http://GRAFANA:3000 \
           --car-url http://CARHOST:8082 --feed-url http://CARHOST:8083

- `--feed-url` is how Grafana reaches the trip data. That port has no sign-in and only listens on the car
  host itself; if Grafana runs elsewhere (including in a container), set `FEED_BIND` in `.env` to an address
  it can reach on your own network.
- The car page is shown inside the dashboard only if your Grafana has `disable_sanitize_html = true` under
  `[panels]`. That loosens a protection for every dashboard on the server. Add `--link` to get a link instead.
- `--prometheus UID` adds the battery, range and odometer graphs if your Prometheus scrapes `CARHOST:8083`.

### Or with its own Grafana (Docker)
In `.env`, set `GRAFANA_ADMIN_PASSWORD` and `COMPOSE_FILE=docker-compose.yml:docker-compose.grafana.yml`, then
`docker compose up -d --build`.

Car page password (user `admin`), unless you set `HUB_PASSWORD`:

    docker compose exec hub cat /data/pass

### Without Docker (Debian 13 or Ubuntu 25.04 and newer)
Tested on a clean Debian 13. Python 3.13 or newer is required.

    sudo apt install -y git curl python3-venv
    sudo git clone https://github.com/crypticedge/hmg-car-hub /opt/hmg-car-hub
    cd /opt/hmg-car-hub
    sudo python3 -m venv .venv
    sudo .venv/bin/pip install -r app/requirements.txt
    sudo useradd --system --no-create-home carhub
    sudo install -d -o carhub -g carhub -m 700 /var/lib/car-hub
    sudo cp native/car-hub.service /etc/systemd/system/
    sudo systemctl daemon-reload && sudo systemctl enable --now car-hub
    sudo cat /var/lib/car-hub/pass      # car page password, user admin

Change `TZ` in the service file if you are not on US Eastern time. To show the dashboards in Grafana, follow
"Add to a Grafana you already run" from step 2; the default `--feed-url` works on the same machine.

## First run
1. Open `http://<host>:8082/setup` and enter your account. Kia may then ask for a one-time code.
2. In Grafana, open the **Car** dashboard.

## Command line
    docker compose exec hub ./carctl status
    # without Docker
    sudo -u carhub DATA_DIR=/var/lib/car-hub /opt/hmg-car-hub/app/carctl status

## Dog mode (experimental)
Repeats remote starts to keep climate running for as long as you choose (up to 8 hours), checks each one,
and sends phone alerts through [ntfy](https://ntfy.sh) if anything goes wrong. Set up alerts in **Setup** first.

- Success depends on connectivity: the car, the manufacturer's servers and your network. **Check on it frequently.**
- It cannot read the cabin temperature, and it is not a substitute for supervision. Never leave a pet relying on it alone.
- Climate briefly stops (about a minute) each time a run is renewed.
- The manufacturer's app warns about 5 minutes before each run ends, even though dog mode starts another.
  Check the manufacturer's app for the current state.
- With the 10 minute limit in place it makes many requests and may hit the manufacturer's daily limit.
- Tested on one Hyundai EV (USA) with a 1 hour run, including a restart. Not tested on other vehicles.

## Scheduled starts
The **Schedule** page (linked from the car page, and as the "Car schedule" dashboard in Grafana) starts climate
before the times you leave. It is off until you switch it on.

- **Routine:** weekly runs such as "Drop-off, leave 08:00, Mon–Thu". Each run can move with the normal day start
  or day end (for example school hours), and can ask for rear seat heat.
- **Calendars:** add any iCal (.ics) link: a school calendar, Google Calendar's secret address, an Outlook
  published calendar. They are read every 6 hours. Daily and weekly repeating events are expanded; other repeat
  patterns count only on their first date.
- **Event types:** the page lists every title found in your calendars. For each one choose what it means:
  a day off (no runs), the day starts late or ends early at the event's time (runs that follow the day start or
  end move by the same amount), or start the car a set number of minutes before the event itself.
  Rules that match part of a title cover titles that change. Nothing is scheduled from a calendar until you
  choose a meaning for its event types.
- **Weather:** the [Open-Meteo](https://open-meteo.com) forecast at leave time decides the cabin temperature,
  defrost, seat heating or cooling and the heated steering wheel. Heating follows the air temperature, cooling
  the "feels like" temperature, and defrost also turns on when windshield fog is likely. Mild weather can leave
  the car off. Temperatures use your market's unit (°F or °C) and range. Set the forecast location on the page;
  it can be filled in from the car's last saved location.
- **Checks:** it does not start the car while it is on or being driven, while dog mode or a long run is active,
  when climate is already on, or when the battery is low and unplugged. It confirms climate came on and sends a
  phone alert (set up in **Setup**) on any problem, and optionally on every start.
- Runs are limited by the climate run time below (10 minutes, or 30 with the override).
- **Gas and hybrid cars:** scheduled starts happen when you may not be near the car. They stay off until you
  confirm the car is never left in a garage or other enclosed space when starts are scheduled. Exhaust can kill.
- Tested with real starts on one Hyundai EV (USA). Not tested on other vehicles.

## Comfort button

The car page has a Comfort card that starts the climate right now with settings picked for the current weather, using the same temperature bands, seat levels and checks as the scheduled starts. The driver always counts as in the car; tick the other seats that are occupied (rear seats only ever heat). Run time is limited like any other start. It needs your location set in the schedule settings.

Under "Household comfort settings" you can name up to four adults and mark each as cooler, neutral or warmer. Pick the driver, and optionally who sits in the front passenger seat: the driver's preference sets the cabin temperature and their own seat, and the passenger's sets theirs. Cooler shifts the heating and cooling thresholds 5 F (3 C) toward cooler and the cabin temperature 2 F (1 C) lower; warmer does the opposite. Runs follow the minutes you ask for. With the longer-runs checkbox on in Setup, anything over 30 minutes (up to 240) is started in back-to-back blocks, the same as a manual climate start.

The API actions are `comfort_state`, `comfort_preview`, `comfort_start`, `comfort_driver`, `comfort_adults`, `comfort_adult_set` (form-style edit of the adults) and `comfort_passenger_next` (steps through who is in the front passenger seat).

### Comfort in Grafana
`grafana/add-to-grafana.py` also adds a "Car comfort" dashboard: a preview of what would be set, buttons to choose the driver, front passenger and rear occupants, a start button with run time steppers, and a household editor. It needs the Business Forms plugin (`volkovlabs-form-panel`) next to Infinity; without it the script skips this dashboard. Grafana sends the commands from its own server, so give `--control-url` the car page address as Grafana reaches it if that differs from `--car-url`. The car page must accept those requests without a browser sign-in from Grafana (for example on your home network).

## Car equipment
For Hyundai and Genesis, the car page reads what your car is equipped with, shows only the seat and heating
controls it has, and lists other features. Items marked "Manufacturer app only" (such as the front trunk,
charge port door, V2L and valet mode) cannot be controlled here. They appear as colored labels: green when
active, white when off, red when the state reduces security, and dashed gray when the car does not report it.
Kia equipment is not read yet.

## Climate run time
Runs are capped at 10 minutes. **Setup** has a checkbox to allow longer ones: up to 30 minutes per start,
and up to 240 in total. Over 30, the web app restarts climate in back-to-back blocks until the time is up.
It stops doing so if you press Stop, drive the car, the climate ends early, or the service restarts.
The 30 minute figure was measured on one Hyundai EV; longer single requests ran about 15 minutes.
`carctl` runs a single block only. Running past 30 minutes in blocks is covered by the 1 hour dog mode test on a Hyundai EV (USA).

The override has not been tested on gas vehicles, and any issues from enabling it are the user's responsibility.
The car or manufacturer may stop sooner.

The manufacturer's app warns about 5 minutes before each run actually ends.

## Access from outside your home (HTTPS + MFA)
The default install is plain HTTP for your home network, and the car page refuses public addresses.
Outside access always goes through HTTPS and a second factor. You need a host name (not an IP address),
for example `car.example.com`, and Docker Compose 2.24 or newer.

    deploy/setup-mfa.sh car.example.com

Then set this in `.env` and run `docker compose up -d --build`:

    COMPOSE_FILE=docker-compose.yml:docker-compose.https.yml
    # or, with the bundled Grafana:
    COMPOSE_FILE=docker-compose.yml:docker-compose.grafana.yml:docker-compose.https.yml:docker-compose.https-grafana.yml

Open `https://car.example.com` and sign in as `admin`. The first time, choose to register an authenticator
app. Authelia asks for a one-time code to allow that: read it with
`docker compose exec authelia cat /config/notification.txt`.
A bundled Grafana is at `https://car.example.com:3000` with the same sign-in; set the car dashboard's `hub_url`
box to `https://car.example.com`. Forward only ports 80 and 443 (and 3000 for the bundled Grafana). Your own
Grafana keeps its own sign-in; use `--link`, or embed only if it shares the car page's domain.

**New phone or authenticator:** when signed in, open Setup, then Sign-in security. It asks for your password,
shows a new QR code, and switches over once you confirm a code. Two-step sign-in cannot be turned off.

**Lost the old device and signed out:** on the server, clear the old authenticator, then register a new one
as on first sign-in:
`docker compose exec authelia authelia storage user totp delete admin --config /config/configuration.yml`

This works the same on a cloud server with a domain name pointing at it. 

For a name ending in `.home.arpa` or `.internal`, browsers warn until you trust Caddy's root certificate:
`docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt .`

### HTTPS + MFA without Docker
Install the car service first, then Caddy and [Authelia](https://www.authelia.com/integration/deployment/bare-metal/):

    # Caddy from its own repository: the version Debian and Ubuntu package is too old
    sudo apt install -y curl gnupg
    curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt | sudo tee /etc/apt/sources.list.d/caddy-stable.list
    sudo apt update && sudo apt install -y caddy
    sudo curl -fsSL https://www.authelia.com/keys/authelia-security.gpg -o /usr/share/keyrings/authelia-security.gpg
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/authelia-security.gpg] https://apt.authelia.com stable main" | sudo tee /etc/apt/sources.list.d/authelia.list
    sudo apt update && sudo apt install -y authelia
    cd /opt/hmg-car-hub
    sudo native/setup-https.sh car.example.com      # add --grafana to put this machine's Grafana behind it too

This sets up its own services and replaces Caddy's default site, so use a machine whose Caddy is not serving
anything else. In the notes above, use these instead of the `docker compose` commands:

    sudo cat /opt/hmg-car-hub/deploy/authelia/notification.txt      # one-time code
    sudo authelia storage user totp delete admin --config /opt/hmg-car-hub/deploy/authelia/configuration.yml
    # certificate for .internal / .home.arpa names
    sudo cat /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt

Authelia takes ownership of `deploy/authelia`; to start over, delete it with `sudo rm -rf deploy/authelia`.

## Trip history
Manufacturers only list the last few trips, so the service saves new ones every 3 hours. Change or turn off the
schedule on the Setup page. Trips from before you installed this cannot be fetched.

## Photos
Each surround photo run can be deleted from Photo history. The Setup page sets how long they are kept (by default,
until you delete them). This removes the copies here, not anything the manufacturer keeps.

## Security
Never forward the plain ports (8082, 3000 of the default install, 8083) to the internet. Some Docker setups
(rootless, Docker Desktop) hide visitors' addresses, so do not rely on the address check alone. A VPN is
still the most cautious choice, since this can unlock your car. The Grafana dashboard needs HTML sanitizing
turned off, so give Grafana logins only to people you would give the car to.
Your account password and PIN are stored in the data volume, readable only by the service user.
In the home-network install, a Grafana admin login also opens the car controls (including unlock), but not Setup.
After a PIN or sign-in error the service stops contacting the server until you save Setup again,
to avoid locking the account. Manufacturers limit how many requests you can make per day.

## Tests
    pip install -r app/requirements.txt && python -m unittest discover tests

## License
[PolyForm Noncommercial 1.0.0](LICENSE.md): free to use, change and share for noncommercial purposes.
Dependencies keep their own licenses.
