# 🌌 NovaGrid Compute

> **Decentralized compute network powered by everyday smartphones.**

NovaGrid is a decentralized physical infrastructure network (DePIN) designed to offload heavy computation workloads—such as web scraping, network telemetry, and mathematical processing—onto a distributed fleet of idle Android devices. 

By leveraging native Android scheduling APIs, NovaGrid executes workloads strictly under user-consented, battery-safe parameters, presenting an ethical alternative to traditional ad monetization or intrusive background trackers.

---

## 💡 The Concept

Standard mobile monetization relies on ads that disrupt user experience or hidden trackers that drain batteries. NovaGrid flips the script. Developers integrate a lightweight SDK. In return for suppressing ads or unlocking premium features, users opt-in to contribute their phone's idle processing power to the grid.

### Strict Hardware Guarding
To protect device health and user convenience, task execution is gated by strict boolean conditions:
* **Wi-Fi Connection:** Only executes over unmetered Wi-Fi networks (zero exceptions; never consumes cellular data).
* **Power Check:** Only runs when the device is actively charging **OR** the battery level is $\ge 70\%$.
* **Thermal Safety:** Threads run with `Process.THREAD_PRIORITY_BACKGROUND`, preventing CPU spikes or heating.

---

## 🏗️ Architecture

```
┌─────────────────┐       Slices & Enqueues        ┌──────────────┐
│   B2B Clients   │ ─────────────────────────────> │  PostgreSQL  │
└─────────────────┘                                └──────────────┘
         │                                                ▲
         │ Push Workloads                                 │ Log Results
         ▼                                                │
┌─────────────────────────────────────────────────────────┼────────┐
│ FastAPI Orchestrator (Backend)                          │        │
│                                                         │        │
│   ┌──────────────────┐  Pop/Watchdog   ┌─────────────┐  │        │
│   │  Task Dispatch   │ <─────────────> │ Redis Queue │  │        │
│   └──────────────────┘                 └─────────────┘  │        │
│             ▲                                           │        │
└─────────────┼───────────────────────────────────────────┼────────┘
              │ Request Task / Submit Result              │
              ▼                                           │
┌─────────────────────────────────────────────────────────┼────────┐
│ Kotlin Client (Android SDK)                             │        │
│                                                         │        │
│   ┌──────────────────┐  Enforce Gate   ┌─────────────┐  │        │
│   │  Hardware Guard  │ <─────────────> │ NovaWorker  │ ─┘        │
│   └──────────────────┘                 └─────────────┘           │
└──────────────────────────────────────────────────────────────────┘
```

1. **FastAPI Backend (Orchestrator):** The brain. Receives massive workloads from clients, chunks them into micro-tasks, and handles real-time assignments and resilient timeout-requeuing.
2. **Redis & PostgreSQL (Task Queue & Database):** Redis manages real-time task queues and watchdog keys with dynamic TTLs. PostgreSQL stores persistent records, historical statistics, and B2B billing details.
3. **Android Client SDK (Worker):** Integrates as a background process via Android `WorkManager`, periodically requesting, executing, and reporting task payloads when conditions are met.

---

## 🚀 Quickstart (Backend)

Start the entire stack (FastAPI web server, PostgreSQL database, and Redis cache) using Docker Compose:

```bash
# Clone the repository
git clone https://github.com/yourusername/novagrid-compute.git
cd novagrid-compute

# Launch the services
docker-compose up --build
```

The API docs will be interactive and available at `http://localhost:8000/docs`.

---

## 📱 SDK Integration

Integrating NovaGrid into an Android application is straightforward.

### 1. Add Dependency
Add the SDK repository and dependency to your Gradle configuration:

```groovy
// build.gradle (Project)
repositories {
    maven { url 'https://maven.novagrid.network/releases' }
}

// build.gradle (Module)
dependencies {
    implementation 'com.novagrid:sdk-android:1.0.0'
}
```

### 2. Initialize the Worker
Initialize the `NovaWorker` in your `Application` subclass or primary Activity. WorkManager takes care of persistent scheduling, even if the device restarts:

```kotlin
package com.example.myapp

import android.app.Application
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.WorkManager
import com.novagrid.sdk.NovaWorker

class MyApplication : Application() {

    override fun onCreate() {
        super.onCreate()

        // Configure and queue the periodic worker
        val workRequest = NovaWorker.buildPeriodicRequest(
            serverUrl = "https://api.novagrid.network"
        )

        WorkManager.getInstance(this).enqueueUniquePeriodicWork(
            "NovaGridWorker",
            ExistingPeriodicWorkPolicy.KEEP, // Retain existing schedule on startup
            workRequest
        )
    }
}
```

---

## ⚖️ License & Dual-Licensing

This project is licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)**. 

### Commercial Dual-License
Because of the AGPL-3.0 license restrictions, any modifications, integrations, or server SaaS usage of this project requires open-sourcing the parent system code. For companies wishing to incorporate NovaGrid code into closed-source commercial platforms, private licensing is available. Please reach out to `licensing@novagrid.network` for pricing and terms.
