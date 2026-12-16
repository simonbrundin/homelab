#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "python-socketio>=5.11",
#     "websocket-client>=1.7",
# ]
# ///
"""Skapa en Uptime Kuma-monitor för varje hostname i klustrets HTTPRoutes.

Uptime Kuma har inget REST-API för monitorer - allt går över socket.io. Skriptet
loggar in, hämtar befintliga monitorer och lägger bara till de hostnames som
saknas (jämförelse på URL), så det kan köras om hur ofta som helst.

Retry-fälten (--retries/--retry-interval) uppdateras också på monitorer som
redan finns. Utan dem larmar Kuma på *första* misslyckade kontrollen, och en
10-sekundersblipp i nätet blir två mejl per monitor (down + up). Med default
2 omförsök à 60 s måste avbrottet hålla i sig ~2 minuter för att larma.

Användning:
    scripts/uptime-kuma-sync.py --dry-run
    scripts/uptime-kuma-sync.py

Med --notification läggs också en SMTP-notis upp (default: Cloudflare Email
Sending -> gmail) och kopplas till alla monitorer. Den är idempotent: finns
notisen redan uppdateras den på id (så en roterad token slår igenom), och
kopplingen till monitorerna är en upsert i Uptime Kuma.

Lösenordet hämtas från 1Password-posten "Uptime Kuma" (flera poster med
samma titel provas i tur och ordning), eller från --username/--password, eller
från UK_USERNAME/UK_PASSWORD.

PR-preview-klustret (kind-dev) räknas inte in: dess HTTPRoutes ligger i
per-PR-namespaces som plan-clean-code, plan-pull-update, ... och en monitor på
dem vore ett falsklarm så fort previewen rivs.

I cluster1 körs skriptet automatiskt var tionde minut av CronJob
uptime-kuma-sync i homelab-repots environments/prod/uptime-kuma/sync-cronjob.yaml
(med --in-cluster) så nya HTTPRoutes - även de som skapas av Crossplane
App-XRD:n - får en monitor utan att någon behöver välja något. Håll den lokala kopian i synk med
homelab-repots environments/prod/uptime-kuma/uptime-kuma-sync.py.
"""

import argparse
import json
import os
import ssl
import subprocess
import sys
import threading
import urllib.request

# Beroendet installeras av PEP 723-metadatan högst upp; editorns LSP ser det
# inte och behöver därför tystas.
import socketio  # type: ignore[import-not-found]

# Hostnames som inte går att GET-monitorera.
# flux-webhook tar bara POST från GitHub och svarar 404 på GET.
SKIP_HOSTS = {"flux-webhook.simonbrundin.com"}

# Subdomän -> läsbart namn. Okända subdomäner får sin egen text.
NAME_OVERRIDES = {
    "agentgateway": "Agent Gateway",
    "auth": "Zitadel (auth)",
    "books": "Calibre-Web (books)",
    "booksearch": "Shelfmark (booksearch)",
    "flux": "Flux UI",
    "freellmapi": "FreeLLMAPI",
    "hitster": "Hitster",
    "hitster-dev": "Hitster (dev)",
    "kvm": "KVM",
    "mail": "Stalwart (mail)",
    "openclaw": "OpenClaw",
    "photos": "Immich (photos)",
    "picokvm": "PicoKVM",
    "qbittorrent": "qBittorrent",
    "spc": "Displayscreen (spc)",
    "stk": "STK",
    "travelagent": "Travel Agent",
    "tv": "Jellyfin (tv)",
    "uptime": "Uptime Kuma (sig själv)",
    "webmail": "Bulwark (webmail)",
}

DEFAULT_OP_ITEM = "Uptime Kuma"


def normalize(url):
    return (url or "").strip().rstrip("/")


def run_cmd(cmd, what):
    """Kör ett kommando och avsluta med ett tydligt fel om det inte går."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    except FileNotFoundError:
        sys.exit(f"{cmd[0]} finns inte i PATH")
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        sys.exit(f"{what} misslyckades: {detail}")


def load_json(raw, what):
    """Tolka JSON eller avsluta med ett tydligt fel."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        sys.exit(f"{what} gav inte giltig JSON: {exc}")


def fetch_routes(context):
    cmd = ["kubectl", "--context", context, "get", "httproutes", "-A", "-o", "json"]
    return load_json(run_cmd(cmd, f"kubectl get httproutes i {context}"), "kubectl")[
        "items"
    ]


def fetch_routes_in_cluster():
    """Läs HTTPRoutes direkt från Kubernetes-API:t med poddens ServiceAccount."""
    host = os.environ.get("KUBERNETES_SERVICE_HOST")
    port = os.environ.get("KUBERNETES_SERVICE_PORT", "443")
    if not host:
        sys.exit("--in-cluster kräver KUBERNETES_SERVICE_HOST")
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    with open("/var/run/secrets/kubernetes.io/serviceaccount/token") as f:
        token = f.read().strip()
    context = ssl.create_default_context(
        cafile="/var/run/secrets/kubernetes.io/serviceaccount/ca.crt"
    )
    url = f"https://{host}:{port}/apis/gateway.networking.k8s.io/v1/httproutes"
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(request, context=context, timeout=30) as response:
        raw = response.read().decode()
    return load_json(raw, "kubernetes-API:t")["items"]


def wanted_monitors(routes):
    """Unik hostname -> monitor-önskemål, i stabil ordning."""
    wanted = {}
    for route in sorted(
        routes, key=lambda r: (r["metadata"]["namespace"], r["metadata"]["name"])
    ):
        meta = route["metadata"]
        for hostname in route["spec"].get("hostnames", []):
            if hostname in SKIP_HOSTS or hostname in wanted:
                continue
            subdomain = hostname.split(".")[0]
            wanted[hostname] = {
                "name": NAME_OVERRIDES.get(
                    subdomain, subdomain.replace("-", " ").title()
                ),
                "url": f"https://{hostname}",
                "description": f"HTTPRoute {meta['namespace']}/{meta['name']}",
            }
    return list(wanted.values())


def monitor_payload(
    entry, interval, retries, retry_interval, notification_id_list=None
):
    """Fält som Uptime Kumas 'add'-handler förväntar sig.

    'tags' får inte skickas med: det finns ingen tags-kolumn i monitor-tabellen
    (taggarna bor i monitor_tag), och servern sparar raden rakt av.

    notification_id_list måste fyllas i av anroparen: servern ärver INTE
    is_default-notiser när en monitor skapas via socket.io (bara UI:t gör det),
    så en tom lista ger en monitor som aldrig larmar.
    """
    return {
        "type": "http",
        "name": entry["name"],
        "url": entry["url"],
        "method": "GET",
        "description": entry["description"],
        "accepted_statuscodes": ["200-399"],
        "interval": interval,
        "retryInterval": retry_interval,
        "resendInterval": 0,
        "maxretries": retries,
        "timeout": 48,
        "maxredirects": 10,
        "upsideDown": False,
        "active": True,
        "ignoreTls": False,
        "expiryNotification": False,
        "notificationIDList": notification_id_list or {},
        "conditions": [],
        "kafkaProducerBrokers": [],
        "kafkaProducerSaslOptions": {},
        "rabbitmqNodes": [],
    }


def default_notification_ids(kuma):
    """id -> True för alla notiser som är is_default, i den form 'add' vill ha."""
    items = kuma.notifications()
    entries = items.values() if isinstance(items, dict) else items
    return {str(n["id"]): True for n in entries or [] if n.get("isDefault")}


def retry_patch(monitor, retries, retry_interval):
    """Monitor-objektet med bara retry-fälten ändrade, eller None om det stämmer.

    Uptime Kuma har inget partiellt edit-anrop - 'editMonitor' tar hela
    monitor-objektet. Vi skickar tillbaka objektet från getMonitorList (samma
    form som UI:t skickar) och rör bara de två fälten, så namn, URL,
    statuskoder och notiskopplingar lämnas ifred.
    """
    if (
        monitor.get("maxretries") == retries
        and monitor.get("retryInterval") == retry_interval
    ):
        return None
    return {**monitor, "maxretries": retries, "retryInterval": retry_interval}


def op_item_ids(title):
    """ID:n för alla 1Password-poster med given titel."""
    raw = run_cmd(["op", "item", "list", "--format", "json"], "op item list")
    return [
        item["id"]
        for item in load_json(raw, "op item list")
        if (item.get("title") or "") == title
    ]


def notification_payload(args, token):
    """SMTP-notis mot Cloudflare Email Sending (eller annan relay)."""
    return {
        "name": args.notification_name,
        "type": "smtp",
        "isDefault": True,
        # applyExisting kopplar notisen till alla monitorer. Uptime Kuma
        # behandlar det som en upsert i monitor_notification, så det är säkert
        # att köra varje gång.
        "applyExisting": True,
        "smtpHost": args.smtp_host,
        "smtpPort": args.smtp_port,
        "smtpSecure": True,
        "smtpUsername": args.smtp_username,
        "smtpPassword": token,
        "smtpFrom": args.smtp_from,
        "smtpTo": args.smtp_to,
        "smtpCC": "",
        "smtpBCC": "",
        "smtpIgnoreTLSError": False,
        "smtpIgnoreSTARTTLS": False,
    }


def sync_notification(kuma, args):
    """Skapa eller uppdatera notisen och koppla den till alla monitorer."""
    token = (
        args.smtp_password
        or os.environ.get("UK_SMTP_PASSWORD")
        or field_from_1password(args.smtp_op_item, ["credential", "password"])
    )
    if not token:
        sys.exit(f"hittade inget SMTP-lösenord (1Password: {args.smtp_op_item!r})")

    payload = notification_payload(args, token)
    items = kuma.notifications()
    entries = items.values() if isinstance(items, dict) else items
    existing = {n.get("name"): n.get("id") for n in entries or []}
    notification_id = existing.get(args.notification_name)

    if args.test_notification:
        ack = kuma.test_notification(payload)
        if not ack or not ack.get("ok"):
            sys.exit(f"testnotisen misslyckades: {ack}")
        print(f"  ✓ testmejl skickat till {args.smtp_to}")

    ack = kuma.add_notification(payload, notification_id)
    if not ack or not ack.get("ok"):
        sys.exit(f"kunde inte spara notisen: {ack}")
    if notification_id:
        print(
            f"  ~ uppdaterade notis {args.notification_name!r} (id {notification_id})"
        )
    else:
        print(f"  + skapade notis {args.notification_name!r} (id {ack.get('id')})")
    print(
        f"    {args.smtp_from} -> {args.smtp_to} via {args.smtp_host}:{args.smtp_port}"
    )


def credentials_from_1password(title):
    for item_id in op_item_ids(title):
        cmd = [
            "op",
            "item",
            "get",
            item_id,
            "--fields",
            "username,password",
            "--format",
            "json",
        ]
        raw = run_cmd(cmd, f"op item get {item_id}")
        fields = {
            f["label"]: f.get("value") or "" for f in load_json(raw, "op item get")
        }
        if fields.get("username") and fields.get("password"):
            yield fields["username"], fields["password"]


def field_from_1password(title, labels):
    """Första icke-tomma värdet bland labels i alla poster med titeln.

    API Credential-poster har fältet 'credential' i stället för 'password'.
    """
    for item_id in op_item_ids(title):
        raw = run_cmd(["op", "item", "get", item_id, "--format", "json"], "op item get")
        fields = {
            f.get("label"): f.get("value") or ""
            for f in load_json(raw, "op item get").get("fields", [])
        }
        for label in labels:
            if fields.get(label):
                return fields[label]
    return None


class Kuma:
    """Tunn wrapper runt Uptime Kumas socket.io-API."""

    def __init__(self, url):
        self.sio = socketio.Client(reconnection=False)
        self.monitor_list = {}
        self.notification_list = {}
        self._list_ready = threading.Event()
        self._notifications_ready = threading.Event()
        self.sio.on("monitorList", self._on_monitor_list)
        self.sio.on("notificationList", self._on_notification_list)
        self.url = url

    def _on_monitor_list(self, monitors):
        self.monitor_list = monitors or {}
        self._list_ready.set()

    def _on_notification_list(self, notifications):
        self.notification_list = notifications or {}
        self._notifications_ready.set()

    def connect(self):
        self.sio.connect(self.url, transports=["websocket"], wait_timeout=20)

    def close(self):
        self.sio.disconnect()

    def login(self, username, password):
        ack = self.sio.call(
            "login",
            {"username": username, "password": password, "token": ""},
            timeout=30,
        )
        return bool(ack and ack.get("ok"))

    def monitors(self):
        # getMonitorList svarar bara {ok:true} i acken - själva listan kommer
        # som en separat 'monitorList'-händelse.
        self.sio.call("getMonitorList", timeout=30)
        if not self._list_ready.wait(20):
            raise RuntimeError("fick ingen monitorList från Uptime Kuma")
        return self.monitor_list

    def add(self, payload):
        return self.sio.call("add", payload, timeout=30)

    def edit(self, payload):
        # Serverns handler är editMonitor(monitor, callback) - id:t ligger i
        # monitor-objektet. Ack-callbacken skickas av socketio.call(), så
        # något monitorID-argument finns inte (verifierat mot server.js i
        # louislam/uptime-kuma 2.5.3).
        return self.sio.call("editMonitor", payload, timeout=30)

    def notifications(self):
        # Efter login skickar servern notificationList (via afterLogin) - vårt
        # eget anrop behövs inte, men vi kan be om en uppdatering om den dröjer.
        if not self._notifications_ready.wait(20):
            raise RuntimeError("fick ingen notificationList från Uptime Kuma")
        return self.notification_list

    def add_notification(self, payload, notification_id=None):
        # Serverns handler är addNotification(notification, notificationID, callback)
        # - skicka argumenten som en tuple, annars tolkar socketio nästa
        # positionella argument som timeout.
        return self.sio.call("addNotification", (payload, notification_id), timeout=60)

    def test_notification(self, payload):
        return self.sio.call("testNotification", payload, timeout=60)


def connect_and_login(args):
    """Logga in med första giltiga credentialparet."""
    pairs = []
    if args.username and args.password:
        pairs.append((args.username, args.password))
    elif os.environ.get("UK_USERNAME") and os.environ.get("UK_PASSWORD"):
        pairs.append((os.environ["UK_USERNAME"], os.environ["UK_PASSWORD"]))
    else:
        pairs.extend(credentials_from_1password(args.op_item))

    if not pairs:
        sys.exit(
            f"hittade inga credentials (1Password-posten {args.op_item!r} saknas?)"
        )

    kuma = Kuma(args.url)
    kuma.connect()
    for username, password in pairs:
        if kuma.login(username, password):
            print(f"inloggad som {username}")
            return kuma
    kuma.close()
    sys.exit("inloggning misslyckades för alla credentialpar")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--url", default="https://uptime.simonbrundin.com", help="Uptime Kuma-URL"
    )
    parser.add_argument(
        "--context",
        default="admin@cluster1",
        help="kubectl-kontext att läsa HTTPRoutes från",
    )
    parser.add_argument(
        "--in-cluster",
        action="store_true",
        help="läs HTTPRoutes via Kubernetes-API:t med poddens ServiceAccount (CronJob)",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=60,
        help="checkintervall i sekunder (default 60)",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=2,
        help="misslyckade kontroller i rad innan larm (default 2)",
    )
    parser.add_argument(
        "--retry-interval",
        type=int,
        default=60,
        help="sekunder mellan omförsök (default 60)",
    )
    parser.add_argument(
        "--op-item",
        default=DEFAULT_OP_ITEM,
        help="1Password-post med inloggningsuppgifter",
    )
    parser.add_argument("--username", help="Uptime Kuma-användare (annars 1Password)")
    parser.add_argument("--password", help="Uptime Kuma-lösenord (annars 1Password)")
    parser.add_argument(
        "--notification",
        action="store_true",
        help="säkerställ att SMTP-notisen finns och är kopplad till alla monitorer",
    )
    parser.add_argument(
        "--notification-name",
        default="Mejl till gmail (Cloudflare Email Sending)",
        help="namn på notisen (används som identitet vid uppdatering)",
    )
    parser.add_argument("--smtp-host", default="smtp.mx.cloudflare.net")
    parser.add_argument("--smtp-port", type=int, default=465)
    parser.add_argument("--smtp-from", default="uptime@simonbrundin.com")
    parser.add_argument("--smtp-to", default="simonbrundin@gmail.com")
    parser.add_argument("--smtp-username", default="api_token")
    parser.add_argument(
        "--smtp-op-item",
        default="Cloudflare Email Service (SMTP)",
        help="1Password-post med SMTP-lösenordet/token",
    )
    parser.add_argument("--smtp-password", help="SMTP-lösenord (annars 1Password)")
    parser.add_argument(
        "--test-notification",
        action="store_true",
        help="skicka ett testmejl innan notisen sparas",
    )
    parser.add_argument(
        "--only",
        nargs="+",
        metavar="HOST",
        help="bara dessa hostnames (t.ex. stk.simonbrundin.com)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="visa bara vad som skulle läggas till"
    )
    args = parser.parse_args()

    routes = (
        fetch_routes_in_cluster() if args.in_cluster else fetch_routes(args.context)
    )
    wanted = wanted_monitors(routes)
    if args.only:
        only = {host.strip().lower() for host in args.only}
        found = {e["url"][len("https://") :].lower() for e in wanted}
        missing = only - found
        if missing:
            sys.exit(f"hittade ingen HTTPRoute för: {', '.join(sorted(missing))}")
        wanted = [e for e in wanted if e["url"][len("https://") :].lower() in only]
    print(f"{len(wanted)} hostnames i klustret ({len(SKIP_HOSTS)} överhoppade)")

    if args.dry_run:
        for entry in wanted:
            print(f"  + {entry['name']:<28} {entry['url']:<45} {entry['description']}")
        if args.notification:
            print(
                f"  + notis {args.notification_name!r} -> {args.smtp_to} "
                f"via {args.smtp_host}:{args.smtp_port}"
            )
        return 0

    kuma = connect_and_login(args)
    try:
        existing = {normalize(m.get("url")) for m in kuma.monitors().values()}
        print(f"{len(existing)} monitorer finns redan")
        notification_ids = default_notification_ids(kuma)

        added = 0
        for entry in wanted:
            if normalize(entry["url"]) in existing:
                print(f"  = {entry['name']} (finns redan)")
                continue
            ack = kuma.add(
                monitor_payload(
                    entry,
                    args.interval,
                    args.retries,
                    args.retry_interval,
                    notification_ids,
                )
            )
            if ack and ack.get("ok"):
                print(
                    f"  + {entry['name']} -> {entry['url']} (id {ack.get('monitorID')})"
                )
                added += 1
            else:
                print(f"  ! {entry['name']}: {ack}", file=sys.stderr)
        print(f"monitorer klart: {added} tillagda, {len(existing)} fanns redan")

        # Retry-inställningarna på monitorer som redan finns. Idempotent: bara
        # de som avviker skickas till editMonitor.
        patched = 0
        for monitor in kuma.monitors().values():
            patch = retry_patch(monitor, args.retries, args.retry_interval)
            if not patch:
                continue
            ack = kuma.edit(patch)
            if ack and ack.get("ok"):
                print(
                    f"  ~ {monitor.get('name')}: maxretries "
                    f"{monitor.get('maxretries')} -> {args.retries}, "
                    f"retryInterval {monitor.get('retryInterval')} -> "
                    f"{args.retry_interval}"
                )
                patched += 1
            else:
                print(f"  ! {monitor.get('name')}: {ack}", file=sys.stderr)
        if patched:
            print(f"retry-inställningar uppdaterade på {patched} monitorer")

        if args.notification:
            sync_notification(kuma, args)
    finally:
        kuma.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
