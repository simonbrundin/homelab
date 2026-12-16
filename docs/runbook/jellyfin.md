# Runbook: jellyfin

Jellyfin medieserver för filmer och serier, med mediekatalogen från
arr-stacken.

| | |
|---|---|
| URL | <https://tv.simonbrundin.com> |
| Namespace | `arr-stack` |
| Flux-kustomization | `jellyfin` i `flux-system` (källa: `github.com/simonbrundin/homelab`) |
| Manifests | `environments/prod/jellyfin` i homelab-repot |
| Synk | var 5:e minut, `prune: true`, `wait: true`, SOPS-dekrypt med `sops-age` |

## Vad tjänsten gör

Deployment `jellyfin` (1 replika, strategi `Recreate`) kör
`jellyfin/jellyfin:10.9.11` på port 8096 (även 8920 för HTTPS internt).
Containerporten heter `http`. Service `jellyfin` bakom HTTPRoute
`jellyfin-route` via `simons-gateway` i namespace `envoy` svarar på
`tv.simonbrundin.com`.

Jellyfin har inget eget servernamn i 10.9 - servernamnet sätts från poddens
hostname. Därför är `hostname: jellyfin` satt i deploymenten; utan det blir
namnet `jellyfin-<replicaset-hash>-<suffix>` och byts vid varje omdeploy.

## Lagring och databas

Jellyfin har ingen extern databas - sin egen databas (SQLite) har den under
`/config` på PVC:n `jellyfin-config` (1 Gi, `longhorn-single-replica`,
ReadWriteOnce).

| Volym | Plats | Innehåll |
|---|---|---|
| `jellyfin-config` | `/config` | Jellyfin-konfig och databas |
| `arr-stack-media-v2` | `/media` | Filmer/serier - samma 100 Gi `longhorn-media`-volym som Radarr, Sonarr, qBittorrent, Bazarr, Audiobookshelf och Shelfmark använder |
| `cache` | `/cache` | `emptyDir` - cache, inget att säkerhetskopiera |

Podden kör som uid/gid 1000 (`fsGroup: 1000`) för att kunna skriva i
medievolymen.

Medievolymen är en delad RWX-volym i namespace `arr-stack`; Shelfmark kommer
åt samma volym via en statisk NFS-PV i `calibre-web-automated`. Se
[`homelab.md`](homelab.md) om Longhorns share-manager behöver uppdateras.

## Deploy

Manifesterna ligger i `environments/prod/jellyfin/`:

```bash
cd ~/repos/homelab
kustomize build environments/prod/jellyfin > /dev/null

git add environments/prod/jellyfin
git commit -m "..." && git push

flux get kustomization jellyfin --context admin@cluster1
flux reconcile kustomization jellyfin --with-source --context admin@cluster1
kubectl --context admin@cluster1 -n arr-stack get deploy,pods
kubectl --context admin@cluster1 -n arr-stack logs deploy/jellyfin --tail=100
```

**Uppgradera Jellyfin:** ändra `image:` i
`environments/prod/jellyfin/deployment.yaml` till den nya taggen (t.ex.
`jellyfin/jellyfin:10.10.x`), merga till `main` och följ podden. Strategin är
`Recreate`, så podden startar om och är tillfälligt otillgänglig.

Notera att `environments/prod/jellyfin` även listas i
`environments/prod/kustomization.yaml` (homelab-kustomizationen). Samma filer
synkas av två kustomizationer - kontrollera att både `homelab` och `jellyfin`
är Ready efter en ändring.

## Rollback

Sätt tillbaka föregående image-tagg i `deployment.yaml` (eller `git revert`)
och merga till `main`; Flux deployar. Eftersom tjänsten är tillståndslös i
klustret utöver PVC:erna behöver databasen normalt inte rullas tillbaka vid en
image-rollback. Är `jellyfin-config` skadad kan volymen återställas från
Longhorns dagliga backup (se `infrastructure/docs/backup-och-aterstallning.md`);
en avbruten migrering mot en tom volym är däremot inte en rollback utan väntas
bli klar (se felsökning).

## Felsökning

- **Första starten på en tom volym tar minuter:** Jellyfin migrerar `jellyfin.db`
  vilket kan ta flera minuter. `startupProbe` tillåter 60 försök x 10 s (10 min)
  innan liveness-proben börjar döda processen - höj `failureThreshold` om
  migreringen ändå blir avbruten.
- **Podd startar inte / `/health` svarar inte:** `kubectl -n arr-stack describe
  pod -l app.kubernetes.io/name=jellyfin` och `logs deploy/jellyfin`; kontrollera
  att PVC:erna `jellyfin-config` och `arr-stack-media-v2` är Bound.
- **Servernamnet ändras i klienter efter deploy:** kontrollera att raden
  `hostname: jellyfin` finns kvar i deploymentens pod-template.
- **Filmer/serier syns inte:** kontrollera att `arr-stack-media-v2` är Bound
  (`kubectl -n arr-stack get pvc arr-stack-media-v2`) och att podden kan läsa
  `/media` (uid/gid 1000).
- **Två kustomizationer äger samma resurser:** se avsnittet Deploy - `homelab`
  och `jellyfin` synkar båda `environments/prod/jellyfin`.

## Eskalering

Ägare: `simonbrundin`. Tier: 2. Se tjänstens sida i katalogen för status och
beroenden.
