## Why

Det finns ingen plats för 3D-modeller i homelabben. Thingport är en
självhostad modellbibliotekarie (liknande Manyfold) som importerar från 23
sajter, bygger 3D-förhandsvisningar och kan skicka filer direkt till slicern.
Den passar resten av stacken: allt annat körs redan i cluster1 via Flux.

## What Changes

- Lägg till Thingport under `environments/prod/thingport/` som vanliga
  Kubernetes-manifest (Deployment + Service + PVC + HTTPRoute), inte en
  Helm-chart, eftersom upstream bara publicerar Docker Compose och images.
- Kör Postgres som en CNPG-kluster (`thingport-db`, Postgres 16) i stället för
  en sidecar-container, så backup/uppgradering följer övriga appar.
- Kör FlareSolverr som egen Deployment i namespacet; Thingport behöver den för
  Cloudflare-skyddade sajter (Printables, MakerWorld, Thangs m.fl.).
- Publicera webbgränssnittet på `thingport.simonbrundin.com` via den befintliga
  `simons-gateway`.
- Håll `AUTH_SECRET` utanför Git med SOPS/age, som övriga hemligheter.
- Databaskonfigurationens lösenord genereras av CNPG och läses ur
  `thingport-db-app`; inget postgres-lösenord behöver hanteras manuellt.
- SMTP, providers-nycklar och AI-inställningar sätts i efterhand i
  administrationsgränssnittet, inte i Git.

## Impact

- Ny capability: självhostat 3D-modellbibliotek.
- Berörda filer: `environments/prod/thingport/` och
  `environments/prod/kustomization.yaml`.
- Nya resurser i cluster1: namespace `thingport`, CNPG-kluster, två
  Deployments + FlareSolverr, tre Services, två PVC (5 Gi databas, 20 Gi
  bibliotek) och en HTTPRoute.
- Trafiken går via Cloudflare-tunneln. Cloudflares 100 MB-gräns för
  förfrågningar gäller även Thingport, oavsett att appens egen nginx tillåter
  512 MB.
