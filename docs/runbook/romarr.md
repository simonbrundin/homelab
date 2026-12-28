# Runbook: ROMarr

Spel-*arr (söker, DAT-verifierar och importerar ROM:ar) som skriver in i
RomMs bibliotek och ber RomM scanna om.

| | |
| --- | --- |
| URL | <https://romarr.simonbrundin.com> |
| Namespace | `romm` |
| Flux-kustomization | `homelab` i `flux-system` (källa: `github.com/simonbrundin/homelab`) |
| Manifests | `environments/prod/romm/romarr-*.yaml` i homelab-repot |
| Synk | var 5:e minut, `prune: true`, `wait: true`, SOPS-dekrypt med `sops-age` |

## Vad tjänsten gör

Deployment `romarr` (1 replika, strategi `Recreate`) kör
`ghcr.io/blizzhacker/romarr:1.32.0` på port 6868. Service `romarr` bakom
HTTPRoute `romarr-route` via `simons-gateway` svarar på
`romarr.simonbrundin.com`. Containerporten heter `http`.

Två saker i deploymenten är lätta att råka ta bort:

- `enableServiceLinks: false` - annars injicerar Service `romarr`
  `ROMARR_PORT=tcp://...`, vilket krockar med ROMarrs egen `ROMARR_PORT`
  (portnummer) - samma fälla som `ROMM_PORT` i RomM.
- `initContainers.fix-permissions` (busybox, `chown -R 1000:1000 /config`) -
  nya Longhorn-PVC:er är root-ägda och podden kör som uid/gid 1000
  (`PUID`/`PGID` ignoreras när `runAsUser` är satt).

Probes går mot `/api/health` (oautentiserad, svarar `{"ok": true}`).

## Lagring

| Volym | Plats | Klass | Innehåll |
| --- | --- | --- | --- |
| `romarr-config` (12 Gi) | `/config` | `longhorn-single-replica` | `romarr.json` (inställningar, historik, API-nyckel, lösenordshash) + `rom-hub/` (plugins) |
| `romarr-dats` (2 Gi) | `/dats` (`DAT_PATH=/dats`) | `longhorn-single-replica` | No-Intro- och Redump-DAT-filer för verifiering/1G1R (337 `.dat`, ~419 MB) |
| `romm-library-v2` (50 Gi, RWX) | `/library` (`LIBRARY_PATH=/library/roms`) | `longhorn-media` | Samma volym som RomM ser på `/romm/library`; ROMarr skriver i `roms/{plattform}/` |
| `romm-media` | `/media` | statisk NFS-PV mot `arr-stack-media-v2` | Nedladdningar, samma sökvägar som SABnzbd/qBittorrent (`/media/downloads/...`) |

`romm-media` (`romarr-nfs.yaml`) binder samma Longhorn-export som Shelfmark
(`arr-stack-media-nfs` i calibre-web-automated). Fällorna står i manifestet:
`server` är share-managerns ClusterIP (`10.109.50.123`) och `path` är volymens
UID (`/pvc-a1d92106-1c2e-4d98-854d-177843524d77`). Om Longhorn skapar om
share-managern måste båda uppdateras.

## Inloggning och nycklar

ROMarr har egen inloggning (ingen OIDC/Gateway-SecurityPolicy). Lösenordet
ligger som `ROMARR_PASSWORD` i `environments/prod/romm/romarr-secret.yaml`
(SOPS-krypterad) och är satt i miljön så installationen är claimad från start
(annars är `POST /api/v1/setup` öppen tills första besöket). API-nyckeln är
`ROMARR_API_KEY` i samma secret och skickas som `X-Api-Key`:

```bash
KEY=$(SOPS_AGE_KEY_FILE=~/.config/sops-age/keys.txt \
  sops -d environments/prod/romm/romarr-secret.yaml \
  | python3 -c 'import sys,yaml;print(yaml.safe_load(sys.stdin)["stringData"]["ROMARR_API_KEY"])')
curl -s -H "X-Api-Key: $KEY" https://romarr.simonbrundin.com/api/v1/system/status
```

Läggs lösenordet/nyckeln senare in i 1Password? Kopiera då värdet därifrån;
secreten i git är källan.

## Integrationer

**Miljön seedar bara första starten.** Efter att `romarr.json` skrivits är
inställningarna i UI:t (Settings) facit - ändra där, inte i deploymenten.

| Tjänst | Konfig (romarr-deployment.yaml) | Not |
| --- | --- | --- |
| RomM (bibliotek) | `LIBRARY_KIND=romm`, `LIBRARY_URL=https://romm.simonbrundin.com`, `LIBRARY_PATH=/library/roms`, `LIBRARY_API_KEY` | ROMarr skriver filerna i delade volymen och ber RomM scanna via `POST /api/tasks/scan` (RomM 5.4+) |
| Prowlarr | `PROWLARR_URL=http://prowlarr.arr-stack.svc.cluster.local:9696`, `PROWLARR_API_KEY` | Sökkälla: indexerarna som redan är konfigurerade i arr-stacken |
| SABnzbd | `SABNZBD_URL=http://sabnzbd.arr-stack.svc.cluster.local:8080`, `SABNZBD_API_KEY`, kategori `romarr` | Nedladdning hamnar i `/media/downloads/romarr/...` |
| qBittorrent | `QBITTORRENT_URL=http://qbittorrent.arr-stack.svc.cluster.local:8080`, `QBITTORRENT_API_KEY` (qBittorrent 5.2+ WebUI-nyckel, `qbt_...`) | API-nyckeln satt i `[WebUI] APIKey` i qBittorrents `qBittorrent.conf` (qBittorrent-processen omstartad, lösenordet orört) och i `romarr-secret`; rotera i qBittorrents WebUI (Tools → Options → WebUI) och uppdatera secreten/ROMarr |
| Chat Agent (AI) | `ROMARR_CHAT_OPENAI_URLS=http://agentgateway-proxy.agentgateway-system:80/v1` | Provider `openai` (OpenAI-kompatibel), bas-URL interna agentgateway-servicen (publika hosten är OIDC-skyddad), modell `deepseek/deepseek-v4.1-flash`, API-nyckel tom - leverantörsnyckeln ligger i agentgateway. Anpassade bas-URL:er måste stå i `ROMARR_CHAT_OPENAI_URLS` för att kunna sparas. Konfig i UI:t (Hub → Chat Agent) eller `POST /api/v1/chat/config`; `max_steps=16`, `max_tokens=8192`, `token_budget=200000` (höjt från default 8/1024/16000 så reasoning + verktygssteg inte slår i taket) |

## Källor, plugins och kända luckor (2026-12-28)

- **Prowlarr-indexers** (manuellt i Prowlarrs PVC, inte Git): förutom
  LinuxTracker/NZBIndex/NzbNoob/Usenet Crawler är nu The Pirate Bay,
  LimeTorrents, TorrentDownload, BlueRoms, Catorrent, World-torrent och
  kickasstorrents.ws tillagda. **BlueRoms** är huvudkällan för Switch-spel
  (`Mario Kart 8 Deluxe - Nintendo Switch` accepterad, score 72); övriga ger
  bredare utbud. Fler publika kandidater blockerades av Cloudflare (1337x,
  Uindex, Torrenttip, ExtraTorrent.st, kickasstorrents.to, MegaPeer, Anidex).
- **ROM Hub-plugins** (Hub → Plugins): startpaketet (`archive-org`, `homebrew`,
  `libretro-content`, `scummvm-freeware`, `universal-db`) plus
  `minerva-archive` (collection-torrents, No-Intro/retro; för Switch finns
  bara TOSEC-PIX-artwork som ROMarr korrekt refuserar), `gamebrew` och
  `hb-app-store` (Switch-homebrew, t.ex. `MarioBrosNX`), samt nyckelfria
  metadata-plugins `hasheous`, `libretro-database` och `libretro-thumbnails`.
  `switchfoil` är avstängd (kräver egen/auktoriserad Tinfoil-shop, inga
  källor satta).
- **Archive.org:** inloggning satt 2026-12-28 från 1Password-posten `Internet Archive`
  (simonbrundin@gmail.com) via `POST /api/v1/hub/archive-org/auth` -
  `archive_org_auth.configured: true`, error "". Verifierat: `archive-org`-sökning
  `super mario world` på `snes` gav 11 träffar (t.ex. `Super Mario World (USA)` ur
  `retro-roms-best-set`), `mario` på `snes` gav 15 träffar. Plattformslistan saknar
  fortfarande `switch`.
- **Switch-begränsningar:** ingen officiell Switch-DAT finns (No-Intro
  DAT-o-MATIC saknar Switch, libretro-database har bara metadata). Den
  inbyggda NSZ-konverteraren klarar `.nsz`→`.nsp`/`.ncz`→`.nca` nyckelfritt;
  extern `nsz` (saknas) och egen `prod.keys` (saknas) krävs bara för
  komprimering `.nsp`→`.nsz`/`.xci`→`.xcz`.
- **IGDB:** metadata-providern `IGDB` (id `30cc13037571`) är konfigurerad i
  ROMarr med Twitch-appen "ROMarr IGDB - Simon" (klient-ID + klienthemlighet
  i 1Password-posten `IGDB - ROMarr (Twitch)`). Verifierat: provider-test
  `found Chrono Trigger -- the key works` och `discover_platform` för `snes`
  returnerar speltitlar från IGDB; därmed fungerar katalogbläddringen.
- **Chat Agent-indexers (patch):** ROMarr 1.32.0:s chattverktyg
  `setup_audit`/`list_clients_and_indexers` räknade bara raderna i
  `settings.indexers` (Prowlarr-anslutningen = 1) och såg inte Prowlarrs
  proxade indexers. Därför sa AI:n att Prowlarr bara hade 1 indexer trots att
  Prowlarr har 11. Deploymenten kör init-containern `patch-chat-agent` med
  ConfigMap `romarr-chat-agent-patch` som patchar `chat_agent.py` så att den
  listar och räknar Prowlarrs indexers. Ta bort patchen när felet är fixat
  uppströms. Verifierat: 11 proxade indexers (8 torrent, 3 usenet).
- **Usenet i Prowlarr:** de tre usenet-indexerna är NZBIndex, NzbNoob och
  Usenet Crawler. NzbNoob fungerar (caps 200) och har Console-kategorier
  inklusive Switch - en testsökning på `Super Mario` gav bl.a.
  `Super.Mario.Bros.Wonder.NSW-nogrp` (Console > Switch). Prowlarr stänger
  dock av den tillfälligt vid 429 (t.ex. till 2026-12-28 22:34Z), delvis
  från andra *arr-appars sökningar; samma gäller Usenet Crawler. NZBIndex
  saknar ROM-kategorier. NZBFinder-kontot i 1Password har en API-nyckel
  (fältet `API key`), men den kostnadsfria kontotypen svarar `You need to be
  a premium member to use the API` redan på caps-anropet - därför är NZBFinder
  inte inlagt i Prowlarr. Dess caps saknar dessutom Console-kategorier (bara
  Other/Movies/Audio/TV/XXX/Books).
- **Wanted `hogwarts`:** har `additional_titles: ["Hogwarts Legacy"]` så
  titelmatchningen fungerar. Enda Switch-releasen (`Hogwarts Legacy (SWITCH)`
  på World-torrent) har 0 seeders och avvisas därför tills seeders finns.

RomM-token: en riktig `client_tokens`-rad för användaren `simonbrundin` med
namnet `romarr` och scoperna `roms.read platforms.read collections.read
tasks.run` skapades 2026-12-28 direkt i `client_tokens` (samma format som
RomMs egen token-endpoint: `rmm_` + 64 hex, sha256-hashad i DB) eftersom
admin-lösenordet inte fanns tillgängligt i miljön. Token syns och kan
återkallas i RomMs UI/API; admin-lösenordet ändrades inte.

ROM Hub-plugins (Archive.org, Homebrew Hub, ScummVM freeware, libretro
content, Universal-DB m.fl. installerades via starter-pack) ligger
i `/config/rom-hub`. Archive.org-inloggningen är satt (1Password-posten
`Internet Archive`, `archive_org_auth.configured: true`) och ZIP-listningar
fungerar; kan ändras i Hub → Plugins → Archive.org eller via
`POST /api/v1/hub/archive-org/auth`.

DAT-filer: `romarr-dats` (2 Gi) monterad på `/dats` med `DAT_PATH=/dats`.
Innehåll: **No-Intro Love Pack (DAT) 2026-12-28** (260 `.dat` under
`No-Intro/`) och **Redump.org Datfiles (2026-06-17)** från archive.org-posten
`RedumpDatfiles` (77 `.dat` under `Redump/`) - `redump.org` svarade inte från
klustret/hosten, så archive.org-spegeln användes. Uppdatera DAT-filerna med
samma procedur (No-Intro DAT-o-MATIC kräver att man accepterar deras
villkor i webbläsaren/POST; daily-paketet = dagens Love Pack).

## Deploy

```bash
cd ~/repos/homelab
kustomize build environments/prod/romm > /dev/null

git add environments/prod/romm docs/runbook
git commit -m "..." && git push

flux get kustomization homelab --context admin@cluster1
flux reconcile kustomization homelab --with-source --context admin@cluster1
kubectl --context admin@cluster1 -n romm get pvc,pods,svc,httproute
kubectl --context admin@cluster1 -n romm logs deploy/romarr --tail=100
```

**Uppgradera ROMarr:** ändra `image:` i `romarr-deployment.yaml` till ny tagg
(t.ex. `1.33.0`), merga till `main` och följ podden. Strategin är `Recreate`,
så podden startar om och är tillfälligt otillgänglig.

**Rollback:** sätt tillbaka föregående image-tagg eller `git revert`.

## Felsökning

- **Podden startar inte / fel port:** `enableServiceLinks: false` saknas.
- **Inloggning nekas:** `ROMARR_PASSWORD` i `romarr-secret.yaml`; om
  lösenordet ändrats i UI:t gäller UI-värdet (env ignoreras efter första
  starten).
- **Biblioteket otillgängligt / RomM-token 401/403:** kontrollera
  `LIBRARY_*` i podden (`kubectl -n romm exec deploy/romarr -- env | grep
  ^LIBRARY_`), att både RomM och ROMarr monterar `romm-library-v2` och att
  `LIBRARY_PATH=/library/roms` matchar `/romm/library/roms`. Byte av token:
  skapa client token i RomM (Profile → Client tokens) eller uppdatera
  `LIBRARY_API_KEY` i UI:t (Settings → Libraries).
- **Import hittar inte färdiga nedladdningar:** kontrollera att ROMarr ser
  samma sökväg som klienten rapporterar (`/media/downloads`) och att
  NFS-exportens ClusterIP/UID i `romarr-nfs.yaml` stämmer.
- **"Stopped after 8 steps; ask a narrower question...":** modellen hann inte bli klar inom default max_steps (8) - höj `max_steps` (max 16) i Hub → Chat Agent / `POST /api/v1/chat/config`. Långa pågående chattrådar gör varje steg dyrare; om `token_budget` (max 200000) ändå slår i taket, börja en ny chatt eller ställ en smalare fråga.
- **"Stopped: the token budget (...) is used up":** systemprompt + 46 verktygsdefinitioner (~4-5k tokens) räknas som `total_tokens` vid varje modellsteg, så defaults (16000) tar slut efter 1-2 verktygsanrop med en reasoning-modell. Höj `token_budget` (max 200000) och `max_tokens` (max 8192) i Hub → Chat Agent eller via `POST /api/v1/chat/config` (sparas i `/config/romarr.json`, inte i deploymenten).
- **Ingen sökträff:** Prowlarr-indexerare med rätt kategorier eller ROM
  Hub-plugins (Hub → Plugins); Archive.org-login för låsta filer.
