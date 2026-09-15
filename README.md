# 🌌 NovaGrid Compute

> **High-Throughput Decentralized Physical Infrastructure Network (DePIN) for Opportunistic Mobile Edge Computing.**

NovaGrid orchestrates micro-computation workloads—including distributed web scraping, lightweight ML vector inference, perceptual image processing, network topology mapping, and cryptographic proofs—across a resilient fleet of dormant consumer Android smartphones.

Workload execution is governed by an **explicit, user-consented opt-in model** in exchange for premium app tier access or complete ad elimination, operating strictly within non-degrading hardware boundaries.

---

## 📐 1. System Dimensioning & Mathematical Specifications

### Dynamic Timeout Formulation ($T_{\text{timeout}}$)
To account for wireless network jitter, device heterogeneity, payload serialization overhead, and hardware clock drift, task deadlines are dynamically computed upon ingestion:

$$T_{\text{timeout}} = \alpha \times T_{\text{est}} + \beta \times \frac{S_{\text{payload}}}{\text{BW}_{\text{min}}} + \Delta_{\text{clock}}$$

Where:
* $T_{\text{est}}$: Nominal execution duration estimated by the dispatcher.
* $\alpha$: Task complexity scaling factor:
  * $\alpha = 2.0$ for network-bound and predictable CPU workloads (`TYPE_PING`, `TYPE_MATH`, `TYPE_NETWORK_MAP`).
  * $\alpha = 4.0$ for memory-intensive or nondeterministic runtimes (`TYPE_SCRAPING`, `TYPE_ML_INFERENCE`, `TYPE_IMAGE_PROCESS`).
* $S_{\text{payload}}$: Encoded JSON payload transmission volume in bytes.
* $\text{BW}_{\text{min}}$: Conservative minimum bandwidth floor ($250\text{ KB/s} = 256,000\text{ bytes/sec}$).
* $\beta$: Transport safety coefficient ($\beta = 1.5$).
* $\Delta_{\text{clock}}$: System clock skew tolerance window ($\Delta_{\text{clock}} = 5.0\text{ s}$).

### Memory Budgeting & Out-Of-Memory (OOM) Guard
To prevent aggressive termination by Android's Low Memory Killer (LMK), each worker dynamically validates heap allocations prior to execution:

$$M_{\text{alloc}} \le \min\left(0.15 \times M_{\text{avail}},\, 96\text{ MB}\right)$$

Any task exceeding this boundary is aborted immediately with an explicit `TASK_MEMORY_OVERFLOW` status before memory exhaustion occurs.

### Thermal & Power Boundaries
* **Maximum Battery Discharge Rate:** $\le 0.5\%/\text{min}$ when operating on battery.
* **Process Priority:** All compute threads are relegated to `android.os.Process.THREAD_PRIORITY_BACKGROUND`, preventing thermal throttling and keeping UI frame rendering at a constant 60/120 FPS.

### Byzantine Fault Tolerance & Trust Scoring Engine
For mission-critical tasks dispatched with triple redundancy ($k=3$):
* **Unanimous Consensus:** $\text{Hash}(R_1) == \text{Hash}(R_2) == \text{Hash}(R_3) \implies$ Instant verification and payment release.
* **Majority Resolution:** If a split occurs ($R_1 = R_2 \ne R_3$), $R_1$ is committed, and the divergent worker ($W_3$) incurs a trust score penalty:
  $$\text{Score}_{n+1} = \max\left(0,\, \text{Score}_n - 0.25\right)$$
* **Revocation Threshold:** Any worker dropping below $\text{Score} < 0.50$ is permanently blacklisted from receiving task distributions.

---

## 🏛️ 2. Architectural Overview

```text
 ┌──────────────────────┐         HTTP POST /api/v1/tasks/submit (X-API-Key)
 │     B2B Clients      │ ────────────────────────────────────────────────────────┐
 └──────────────────────┘                                                         │
                                                                                  ▼
┌──────────────────────────────────────────────────────────────────────────────────────────────┐
│ FastAPI Orchestrator (Backend)                                                               │
│                                                                                              │
│   ┌─────────────────────┐       Push UUIDs (FIFO)      ┌────────────────────────────────┐    │
│   │ TrustEngine & Auth  │ ───────────────────────────> │ Redis Engine                   │    │
│   └─────────────────────┘                              │ • Queue (novagrid:queue)       │    │
│              ▲                                         │ • Watchdog TTL Key Expirations │    │
│              │ GET  /workers/get-task                  │ • Node Telemetry & Trust State │    │
│              │ POST /workers/submit-result             └────────────────────────────────┘    │
└──────────────┼──────────────────────────────────────────────────────────┼────────────────────┘
               │                                                          │
               ▼                                                          ▼
┌───────────────────────────────────────────────────────┐       ┌──────────────────┐
│ Android Client SDK (:novagrid-sdk)                    │       │ PostgreSQL 16    │
│                                                       │       │ (Persistent      │
│   ┌─────────────────┐       ┌─────────────────────┐   │       │ Batches, Results │
│   │  HardwareGuard  │ <───> │     NovaWorker      │ ──┼─────> │ & Audit Logs)    │
│   │ (Wi-Fi & Power) │       │ (WorkManager Loop)  │   │       └──────────────────┘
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

## 📡 3. REST API Specification & Task Payloads

### B2B Workload Submission
`POST /api/v1/tasks/submit`  
Header: `X-API-Key: <YOUR_B2B_SECRET_KEY>`

```json
{
  "client_id": "client_enterprise_99",
  "workload_name": "Edge Telemetry & Processing Batch",
  "items": [
    {
      "task_type": "TYPE_PING",
      "payload": {
        "target_url": "https://api.novagrid.network/health",
        "repeat_count": 5
      },
      "estimated_seconds": 10,
      "priority": 1
    },
    {
      "task_type": "TYPE_SCRAPING",
      "payload": {
        "target_url": "https://news.ycombinator.com"
      },
      "estimated_seconds": 12,
      "priority": 3
    },
    {
      "task_type": "TYPE_MATH",
      "payload": {
        "algorithm": "SHA-256",
        "input_data": "seed_block_98234",
        "target_prefix": "00000",
        "iterations": 5000000
      },
      "estimated_seconds": 45,
      "priority": 5
    },
    {
      "task_type": "TYPE_ML_INFERENCE",
      "payload": {
        "vector_a": [0.12, -0.45, 0.88, 0.31],
        "vector_b": [0.08, -0.41, 0.92, 0.29]
      },
      "estimated_seconds": 15,
      "priority": 2
    },
    {
      "task_type": "TYPE_IMAGE_PROCESS",
      "payload": {
        "image_base64": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
      },
      "estimated_seconds": 20,
      "priority": 4
    },
    {
      "task_type": "TYPE_NETWORK_MAP",
      "payload": {
        "target_hosts": ["one.one.one.one", "dns.google", "8.8.8.8"]
      },
      "estimated_seconds": 10,
      "priority": 2
    }
  ]
}
```

### Worker Registration
`POST /api/v1/workers/register`

```json
{
  "hardware_uuid_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "android_version": 34,
  "total_ram_mb": 5890,
  "cpu_cores": 8
}
```

### Task Status Ingestion
`GET /api/v1/tasks/status/{task_id}`  
Header: `X-API-Key: <YOUR_B2B_SECRET_KEY>`

---

## 🚀 4. Quickstart (Backend Deployment)

Launch the complete orchestrator stack with Docker Compose:

```bash
# 1. Clone the repository
git clone https://github.com/IB2M-Official/NovaGrid.git
cd NovaGrid

# 2. Spin up FastAPI, PostgreSQL 16, and Redis 7
docker-compose up --build
```

Interactive OpenAPI documentation is exposed at: `http://localhost:8000/docs`

---

## 📱 5. Android SDK Integration Guide

Integrate NovaGrid into your Android app in three straightforward steps:

### Step 1: Add Repository & Dependency
In your module-level `build.gradle` / `build.gradle.kts`:

```groovy
repositories {
    maven { url 'https://jitpack.io' }
}

dependencies {
    implementation 'com.github.IB2M-Official:NovaGrid:1.5.0'
}
```

### Step 2: Initialize the SDK
In your `Application` subclass or root `Activity`:

```kotlin
import com.novagrid.sdk.NovaGrid

class MainApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        
        NovaGrid.initialize(
            context = applicationContext,
            serverUrl = "https://api.novagrid.network",
            apiKey = "YOUR_SDK_DEV_KEY"
        )
    }
}
```

### Step 3: Trigger Background Workload Loop
```kotlin
// Automatically executes ONLY when connected to Wi-Fi AND (charging OR battery >= 70%)
NovaGrid.startCompute(context = applicationContext)
```

---

## ⚖️ 6. Legal & Dual-Licensing Framework

This project is licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)**.

### Open-Source Obligations (Network Copyleft):
* You are free to inspect, modify, and host NovaGrid.
* Under Section 13 of the AGPL-3.0, if you run a modified version of NovaGrid as a network service (SaaS, cloud platform, or API), you **must make the complete corresponding source code available** to all network users under the same AGPL-3.0 license.

### Commercial Dual-License:
Enterprises wishing to incorporate NovaGrid components into proprietary, closed-source SaaS offerings without triggering AGPL-3.0 copyleft obligations may acquire a **Commercial License**. Inquire at: `licensing@novagrid.network`.
