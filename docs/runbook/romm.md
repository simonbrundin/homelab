# Runbook: RomM

ROM-hanterare (spelbibliotek, metadata, inbyggd EmulatorJS) med Postgres och
Zitadel-inloggning.

| | |
| --- | --- |
| URL | <https://romm.simonbrundin.com> |
| Namespace | `romm` |
| Flux-kustomization | `homelab` i `flux-system` (källa: `github.com/simonbrundin/homelab`) |
| Manifests | `environments/prod/romm` i homelab-repot |
| Synk | var 5:e minut, `prune: true`, `wait: true`, SOPS-dekrypt med `sops-age` |

## Vad tjänsten gör

Deployment `romm` (1 replika, strategi `Recreate`) kör
`rommapp/romm:5.5.2` på port 8080. Containerporten heter `http`. Service
`romm` bakom HTTPRoute `romm-route` via `simons-gateway` i namespace `envoy`
svarar på `romm.simonbrundin.com`. Routen har `timeouts.request: 0s` så att
stora ROM-uppladdningar och långa scanningar inte klipps av Envoys
standardtimeout.

Två saker i deploymenten är nödvändiga och lätta att råka ta bort:

- `enableServiceLinks: false` - annars injicerar Kubernetes
  `ROMM_PORT=tcp://...` från Service `romm`, vilket krockar med RomMs egen
  `ROMM_PORT` (portnummer) och nginx startar inte.
- `initContainers.fix-permissions` (busybox, `chown -R 1000:1000`) - RomMs
  tjänster kör som uid/gid 1000 och nya Longhorn-volymer är root-ägda.

Probes: RomM 5.5.2 har bara `/api/heartbeat` (inte `/api/heartbeat/live` som
finns i nyare versioner - den ger 404 och podden blir aldrig Ready).
Startup/liveness mäter därför TCP på porten och readiness frågar
`/api/heartbeat`.

## Lagring och databas

RomM använder PostgreSQL (`ROMM_DB_DRIVER=postgresql`) på CNPG-klustret
`romm-db` (3 instanser, 2 Gi `cnpg` per instans, databas/ägare `romm`).
Anslutningsuppgifterna kommer från CNPG-secreten `romm-db-app` (host, port,
dbname, user, password). Intern Valkey-cache ligger på `/redis-data`; ingen
extern Redis behövs.

| Volym | Plats | Klass | Innehåll |
| --- | --- | --- | --- |
| `romm-library` (50 Gi) | `/romm/library` | `longhorn-media` | ROM-bibliotek (`roms/{platform}/...`, `bios/...`) |
| `romm-assets` (5 Gi) | `/romm/assets` | `longhorn` | Saves, states, skärmbilder (3 replikor) |
| `romm-resources` (5 Gi) | `/romm/resources` | `longhorn-single-replica` | Omslag/artwork från metadata-källor |
| `romm-config` (1 Gi) | `/romm/config` | `longhorn-single-replica` | `config.yml` |
| `romm-redis` (1 Gi) | `/redis-data` | `longhorn-single-replica` | Intern Valkey |

Alla fem är RWO - podden kör en replika i taget.

**Utöka biblioteket senare:** `longhorn-media` och övriga klasser har
`allowVolumeExpansion: true`, så storleken kan höjas utan att skapa om PVC:n:

```bash
kubectl --context admin@cluster1 -n romm patch pvc romm-library \
  --type merge -p '{"spec":{"resources":{"requests":{"storage":"100Gi"}}}}'
```

Uppdatera sedan samma storlek i `environments/prod/romm/pvc.yaml` så att
Flux inte försöker krympa tillbaka den (PVC kan inte krympa).

## Metadata-källor

`HASHEOUS_API_ENABLED=true` (gratis, proxyar IGDB: titel, beskrivning, omslag)
och `PLAYMATCH_API_ENABLED=true` (gratis community-hashmatchning) är på utan
API-nyckel. Fler providers kräver konto/nyckel och kan läggas till senare i
`romm-secret` + env i `deployment.yaml`:

| Provider | Env |
| --- | --- |
| ScreenScraper | `SCREENSCRAPER_USER`, `SCREENSCRAPER_PASSWORD` |
| IGDB (Twitch) | `IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET` |
| SteamGridDB | `STEAMGRIDDB_API_KEY` |
| RetroAchievements | `RETROACHIEVEMENTS_API_KEY` |

## Inloggning (Zitadel OIDC)

RomM har egen OIDC-klient i Zitadel-projektet `romm` (projectRoleCheck,
projectRoleAssertion, hasProjectCheck):

| Sak | Värde |
| --- | --- |
| Zitadel-projekt | `romm` (`405874663428720087`) |
| Zitadel-app | `romm` (appId `405874869654259159`) |
| Client ID | `405874869721368023` |
| Redirect URI | `https://romm.simonbrundin.com/api/oauth/openid` |
| Post-logout URI | `https://romm.simonbrundin.com/` |
| Roller | `admin` -> RomM Admin, `viewer` -> RomM User |
| Grants | `simonbrundin` har `admin` |

Klient-ID/hemlighet, `ROMM_AUTH_SECRET_KEY` m.m. ligger i den SOPS-krypterade
`environments/prod/romm/secret.yaml` (`romm-secret`). Deploymenten sätter
`OIDC_CLAIM_ROLES=urn:zitadel:iam:org:project:roles`, `OIDC_ROLE_ADMIN=admin`
och `OIDC_ROLE_VIEWER=viewer`.

**Första inloggningen:** öppna <https://romm.simonbrundin.com> och kör
setup-wizarden - skapa ett lokalt admin-konto (brytglas) med en annan e-post
än din Zitadel-adress (eller tom e-post). Logga sedan in med Zitadel-knappen;
`simonbrundin` blir Admin via projektrollen `admin`. Fler användare får
`viewer`-rollen i Zitadel-projektet.

## Deploy

```bash
cd ~/repos/homelab
kustomize build environments/prod/romm > /dev/null

git add environments/prod/romm environments/prod/kustomization.yaml docs/runbook
git commit -m "..." && git push

flux get kustomization homelab --context admin@cluster1
flux reconcile kustomization homelab --with-source --context admin@cluster1
kubectl --context admin@cluster1 -n romm get pvc,pods,svc
kubectl --context admin@cluster1 -n romm get clusters.postgresql.cnpg.io,backups.postgresql.cnpg.io
kubectl --context admin@cluster1 -n romm logs deploy/romm --tail=100
```

**Uppgradera RomM:** ändra `image:` i `deployment.yaml` till ny tagg (t.ex.
`rommapp/romm:5.6.0`), merga till `main` och följ podden. Strategin är
`Recreate`, så podden startar om och är tillfälligt otillgänglig.

## Rollback

Sätt tillbaka föregående image-tagg i `deployment.yaml` (eller `git revert`)
och merga till `main`; Flux deployar. Databasen rullas normalt inte tillbaka
vid image-rollback. Är `romm-db` skadad: återställ från CNPG:s Barman-backup
till `s3://plan-backups/romm-db` enligt
`infrastructure/docs/backup-och-aterstallning.md`, och/eller Longhorns dagliga
blockbackup för PVC:erna.

## Felsökning

- **Nginx: `invalid host in "tcp://...:8080"`:** `enableServiceLinks` saknas
  eller är `true`; se ovan.
- **`permission denied` på `/romm/resources` eller `/romm/assets`:**
  init-containern `fix-permissions` kördes inte eller fel uid; kontrollera
  `securityContext.fsGroup: 1000`.
- **413 Request Entity Too Large:** Cloudflare Tunnel (free) begränsar
  uppladdningar till 100 MB oavsett klustrets inställningar. Större ROM-filer
  får läggas på `romm-library` direkt (t.ex. `kubectl cp` till podden) och
  sedan scannas.
- **OOMKilled vid stora scanningar:** höj `limits.memory` (3 Gi nu) eller
  stäng av hash-beräkning i scan-dialogen.
- **OIDC-fel:** kontrollera redirect-URI:n i Zitadel-appen exakt
  (`/api/oauth/openid`, ingen avslutande slash) och att användaren har roll i
  Zitadel-projektet `romm`. Felsök i `logs deploy/romm` efter rader om
  `OIDC callback rejected`.
- **Ingen inloggning möjlig:** lokala kontot från setup-wizarden är
  brytglas; OIDC-inställningarna sitter i `romm-secret`/deploymenten och kan
  ändras utan att röra databasen.
