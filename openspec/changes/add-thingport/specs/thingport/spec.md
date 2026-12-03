## ADDED Requirements

### Requirement: Persistent Thingport deployment

The homelab SHALL run Thingport as a GitOps manifest i `environments/prod/thingport/`, med API, webbfrontend, FlareSolverr och en CNPG-databas i namespacet `thingport`.

#### Scenario: Pod-omstart bevarar biblioteket

- **WHEN** backend-poden startas om
- **THEN** modeller, bilder och 3D-förhandsvisningar finns kvar på PVC:n `thingport-storage`

#### Scenario: Databasen överlever att podden byts ut

- **WHEN** databaspoden startas om
- **THEN** data finns kvar på Longhorn-volymen `thingport-db` och API:t ansluter via `thingport-db-rw`

### Requirement: Thingport web access

The homelab SHALL expose Thingport via den befintliga `simons-gateway` på `thingport.simonbrundin.com`.

#### Scenario: Användaren öppnar Thingport

- **WHEN** en användare begär `https://thingport.simonbrundin.com`
- **THEN** routas begäran till `frontend`-tjänsten på port 80, som proxar `/api/*` vidare till `backend:8000`

#### Scenario: Stor uppladdning eller långsamt svar

- **WHEN** en uppladdning eller ett AI-svar tar längre tid än Envoys standardtimeout
- **THEN** avbryts inte begäran, eftersom HTTPRoutens request-timeout är avstängd

### Requirement: Secrets stay out of Git

Secrets SHALL be stored SOPS-encrypted eller genereras i klustret, aldrig i klartext i repot.

#### Scenario: AUTH_SECRET

- **WHEN** repot granskas
- **THEN** är `AUTH_SECRET` endast läsbart som `ENC[AES256_GCM,...]` i `secret.yaml`

#### Scenario: Databaslösenord

- **WHEN** databasen bootstrappas
- **THEN** genererar CNPG lösenordet i `thingport-db-app` och backend läser det via `secretKeyRef`

#### Scenario: Tredjepartsuppgifter

- **WHEN** Thingiverse-token, MyMiniFactory-nyckel, SMTP eller AI-provider konfigureras
- **THEN** görs det i administrationsgränssnittet och hamnar inte i Git
