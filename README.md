# 🌌 NovaGrid Compute : Spécification Technique et Système Distribué

> **Infrastructure de calcul décentralisée (DePIN) orchestrée sur une flotte de smartphones Android dormants.**

NovaGrid distribue des micro-tâches (Scraping, Inférence ML, Image Processing, Diagnostics Réseau et Mathématiques) à des appareils Android grand public. L'exécution repose sur le **consentement explicite (Opt-in)** en échange de fonctionnalités Premium, sans publicité et sans dégradation matérielle.

---

## 📐 1. Modèles Mathématiques et Dimensionnement Système

### Formule dynamique de Timeout ($T_{\text{timeout}}$)
Afin d'absorber la gigue réseau (*jitter*) et la variance des capacités de calcul des smartphones, chaque tâche assignée dispose d'une durée limite de vie :

$$T_{\text{timeout}} = \alpha \times T_{\text{est}} + \beta \times \frac{S_{\text{payload}}}{\text{BW}_{\text{min}}} + \Delta_{\text{clock}}$$

Où :
* $T_{\text{est}}$ : Temps nominal de calcul estimé par le Dispatcher.
* $\alpha$ : Facteur multiplicateur de charge ($\alpha = 2,0$ pour `PING`, `MATH`, `NETWORK_MAP` ; $\alpha = 4,0$ pour `SCRAPING` et `ML_INFERENCE`).
* $S_{\text{payload}}$ : Taille du payload JSON transmis en octets.
* $\text{BW}_{\text{min}}$ : Bande passante montante/descendante minimale garantie, fixée à $250\text{ ko/s}$ ($256\,000\text{ octets/s}$).
* $\beta$ : Marge de transport réseau ($\beta = 1,5$).
* $\Delta_{\text{clock}}$ : Marge de dérive d'horloge matérielle ($\Delta_{\text{clock}} = 5\text{ s}$).

### Budget mémoire (OOM Guard)
Pour prémunir le système contre les arrêts brutaux du système Android (*Low Memory Killer*), chaque worker s'assure que :

$$M_{\text{alloc}} \le \min\left(0,15 \times M_{\text{avail}},\, 96\text{ Mo}\right)$$

Toute allocation dynamique excédant cette borne déclenche une levée d'exception immédiate avec le code de sortie `TASK_MEMORY_OVERFLOW`.

### Budget thermique et énergétique
* **Taux de décharge maximal :** $\le 0,5\%/\text{min}$ en mode non branché.
* **Priorité de scheduling :** Tous les threads de travail sont obligatoirement assignés à `Process.THREAD_PRIORITY_BACKGROUND`.

### Modèle de Consensus et Confiance (Trust Score)
Pour les calculs critiques redondants ($k=3$) :
* **Unanimité :** $\text{Hash}(R_1) == \text{Hash}(R_2) == \text{Hash}(R_3) \implies$ Validation immédiate.
* **Résolution majoritaire :** Si dissensus ($R_1 = R_2 \ne R_3$), validation de $R_1$ et application d'une pénalité au worker $W_3$ :
  $$\text{Score}_{n+1} = \max\left(0,\, \text{Score}_n - 0,25\right)$$
* **Seuil de révocation :** Si $\text{Score} < 0,50$, le nœud est révoqué et banni du réseau.

---

## 🏛️ 2. Architecture Globale du Protocole

```text
 ┌──────────────────────┐         HTTP POST /api/v1/tasks/submit (X-API-Key)
 │  Clients B2B Payants │ ────────────────────────────────────────────────────────┐
 └──────────────────────┘                                                         │
                                                                                  ▼
┌──────────────────────────────────────────────────────────────────────────────────────────────┐
│ FastAPI Orchestrator (Backend)                                                               │
│                                                                                              │
│   ┌─────────────────────┐      Push UUIDs (FIFO)       ┌────────────────────────────────┐    │
│   │ TrustEngine & Auth  │ ───────────────────────────> │ Redis Engine                   │    │
│   └─────────────────────┘                              │ • File d'attente novagrid:queue│    │
│              ▲                                         │ • Watchdog TTL de Timeout      │    │
│              │ GET /workers/get-task                   │ • Métadonnées des Workers      │    │
│              │ POST /workers/submit-result             └────────────────────────────────┘    │
└──────────────┼──────────────────────────────────────────────────────────┼────────────────────┘
               │                                                          │
               ▼                                                          ▼
┌───────────────────────────────────────────────────────┐       ┌──────────────────┐
│ SDK Android Client (:novagrid-sdk)                    │       │ PostgreSQL 16    │
│                                                       │       │ (Persistance     │
│   ┌─────────────────┐       ┌─────────────────────┐   │       │ long-terme des   │
│   │  HardwareGuard  │ <───> │     NovaWorker      │ ──┼─────> │ batches et logs) │
│   │  (Wi-Fi/Power)  │       │ (WorkManager Loop)  │   │       └──────────────────┘
│   └─────────────────┘       └─────────────────────┘   │
│                                        │              │
│                                        ▼              │
│                             ┌─────────────────────┐   │
│                             │    TaskExecutor     │   │
│                             │ (Background Thread) │   │
│                             └─────────────────────┘   │
└───────────────────────────────────────────────────────┘
```

---

## 📡 3. Spécification de l'API REST (Exemples de Payloads)

### Ingestion d'une charge de travail (B2B)
`POST /api/v1/tasks/submit`
```json
{
  "client_id": "client_enterprise_99",
  "workload_name": "Inférence & Analyse Distribuée",
  "items": [
    {
      "task_type": "TYPE_ML_INFERENCE",
      "payload": {
        "vector_a": [0.12, -0.45, 0.88, 0.31],
        "vector_b": [0.08, -0.41, 0.92, 0.29]
      },
      "estimated_seconds": 15,
      "priority": 1
    },
    {
      "task_type": "TYPE_IMAGE_PROCESS",
      "payload": {
        "image_base64": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
      },
      "estimated_seconds": 20,
      "priority": 5
    }
  ]
}
```

### Enregistrement d'un Worker
`POST /api/v1/workers/register`
```json
{
  "hardware_uuid_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "android_version": 34,
  "total_ram_mb": 5890,
  "cpu_cores": 8
}
```

---

## 📦 4. Guide d'Intégration du SDK (En 3 Lignes)

### Dans le `build.gradle` (Module) :
```groovy
dependencies {
    implementation 'com.github.novagrid:novagrid-sdk:1.5.0'
}
```

### Dans la classe `Application` ou `MainActivity` :
```kotlin
// 1. Initialiser le SDK
NovaGrid.initialize(context = applicationContext, serverUrl = "https://api.novagrid.network", apiKey = "VOTRE_CLE_API")

// 2. Démarrer la boucle de calcul (s'exécute uniquement si Wi-Fi + (Charge OU Batterie >= 70%))
NovaGrid.startCompute(context = applicationContext)
```

---

## ⚖️ 5. Licence AGPL-3.0 et Modèle Commercial

Ce projet est distribué sous licence **GNU Affero General Public License v3.0 (AGPL-3.0)**.

### Droits et Obligations :
* **Droit de copie et modification :** Vous pouvez librement tester, compiler et héberger le code NovaGrid.
* **Obligation de partage réciproque (Copyleft réseau) :** Toute entité qui modifie ou exploite ce logiciel en mode SaaS/Cloud à travers un réseau est **légalement tenue d'ouvrir l'intégralité du code source** de son service sous licence AGPL-3.0.
* **Double licence (Dual-Licensing) :** Si votre entreprise ne souhaite pas ouvrir le code de son écosystème propriétaire, une **Licence Commerciale Privée** payante est disponible auprès de `licensing@novagrid.network`.
